"""
chat — the 4 intent-path handlers (Chatbot Spec §4), dispatched by
`generate_reply()`. Each returns a plain dict — {"content", "citations",
"needs_faculty_attention"} — so the SSE view (chat/views.py) doesn't need
to know anything about which path ran.

As of Week 6: structured_data (now including the solution-format lookup)
and escalation are fully real and need no LLM. `rag` is now real for
retrieval (chat.rag queries ingestion.Chunk via pgvector) but still needs
a real LLM key to word the actual answer — see `handle_rag` below for how
those two facts combine into three distinct, honest outcomes.
`homework_eval` still calls straight through to `llm.services`, which is
still the Week 2 stub: it correctly surfaces `LLMNotConfiguredError` as an
honest "not connected yet" message rather than fabricating an answer.
Nothing here needs to change once a real key lands; only
`llm/services.py`'s raises get replaced with real provider calls.
"""

from __future__ import annotations

from accounts.models import AuditLog
from llm.services import LLMNotConfiguredError, analyze_image, generate_text

from .intents import SOLUTION_FORMAT_KEYWORDS, Intent
from .rag import build_context, retrieve_relevant_chunks
from .signals import homework_evaluated

NOT_CONFIGURED_RAG_MESSAGE = (
    "I can't generate a real answer yet — no AI model is connected on this "
    "server. An instructor can still help directly, or you can escalate "
    "this question to {faculty} now."
)

FOUND_BUT_NOT_CONFIGURED_RAG_MESSAGE = (
    "I found material that looks relevant ({sources}), but I can't word an "
    "answer from it yet — no AI model is connected on this server. You can "
    "open those files yourself, or escalate this question to {faculty} now."
)

NO_RELEVANT_MATERIAL_MESSAGE = (
    "I don't have anything in {course}'s approved material that covers "
    "that, so I don't want to guess. You can escalate this question to "
    "{faculty} now, or rephrase it in case I'm missing the match."
)

NOT_CONFIGURED_VISION_MESSAGE = (
    "Homework evaluation needs an AI vision model, which isn't connected on "
    "this server yet. Your file has been saved — {faculty} can review it "
    "directly for now."
)

NO_SOLUTION_FORMAT_MESSAGE = (
    "{faculty} hasn't shared a solution/answer format example for this "
    "course yet. You can escalate this question to {faculty} now to ask "
    "directly."
)


def _faculty_label(course) -> str:
    name = course.owner.get_full_name() or course.owner.username
    return f"{name} ({course.code})"


def _handle_solution_format(course) -> dict:
    """
    Faculty-uploaded solved-example images (chat.models.SolutionFormat),
    returned exactly as faculty shared them — a DB lookup, not a RAG
    answer, same as the structured-data facts below.
    """
    formats = list(course.solution_formats.select_related("uploaded_by")[:5])
    if not formats:
        return {
            "content": NO_SOLUTION_FORMAT_MESSAGE.format(faculty=_faculty_label(course)),
            "citations": [],
            "needs_faculty_attention": False,
        }

    lines = [f"Here's what {_faculty_label(course)} has shared on answer format:"]
    for sf in formats:
        lines.append(f"- \"{sf.title}\": {sf.image.url}" + (f" — {sf.note}" if sf.note else ""))
    return {
        "content": "\n".join(lines),
        "citations": [{"solution_format_id": sf.pk, "title": sf.title} for sf in formats],
        "needs_faculty_attention": False,
    }


def handle_structured_data(course, message_text: str = "") -> dict:
    """
    Exam date/time/room/syllabus facts must come from a database table,
    never the model's memory (Custom Instruction.md, design rule 1). The
    Routine & Exam Conflict Resolver module that will actually hold that
    data doesn't exist until Week 8 — so correctly saying "I don't have
    that yet" is the compliant behavior for an empty data source, not a
    shortcut being taken here.

    A solution-format request (chat.intents.SOLUTION_FORMAT_KEYWORDS)
    shares this intent but is answered for real today — see
    `_handle_solution_format`.
    """
    lowered = message_text.lower()
    if any(keyword in lowered for keyword in SOLUTION_FORMAT_KEYWORDS):
        return _handle_solution_format(course)

    return {
        "content": (
            "I don't have the official schedule loaded yet — the Routine & "
            "Exam Conflict Resolver module isn't live yet. Please check with "
            f"{_faculty_label(course)} or your department notice board for now."
        ),
        "citations": [],
        "needs_faculty_attention": False,
    }


def handle_homework_eval(course, message) -> dict:
    """
    On a real vision result, fires `chat.signals.homework_evaluated`
    rather than creating an `evaluation.Evaluation` row directly — `chat`
    must not import `evaluation` (the app-dependency order runs the other
    way; see chat/signals.py's docstring). `evaluation/signals.py` is what
    actually turns this into a pending row faculty can review.
    """
    attachment = message.attachment
    if not attachment:
        return {
            "content": (
                "I didn't receive a file with that message — please attach "
                "an image or PDF of your work."
            ),
            "citations": [],
            "needs_faculty_attention": False,
        }
    try:
        result = analyze_image(
            attachment.path,
            instruction=(
                "Evaluate this homework/assignment submission. If possible, "
                "include a clear 'Score: N/100' line."
            ),
        )
        homework_evaluated.send(sender=None, message=message, feedback_text=result.text)
        return {"content": result.text, "citations": [], "needs_faculty_attention": False}
    except LLMNotConfiguredError:
        return {
            "content": NOT_CONFIGURED_VISION_MESSAGE.format(faculty=_faculty_label(course)),
            "citations": [],
            "needs_faculty_attention": True,
        }


def handle_escalation(course) -> dict:
    return {
        "content": (
            f"I've flagged this conversation for {_faculty_label(course)} "
            "to follow up with you directly."
        ),
        "citations": [],
        "needs_faculty_attention": True,
    }


def handle_rag(course, message_text: str) -> dict:
    """
    Real retrieval (chat.rag queries ingestion.Chunk via pgvector cosine
    distance), real refusal-over-guessing, real citations — only the final
    wording of the answer still needs a real LLM key. Three honest
    outcomes, in order:

    1. The question itself can't be embedded yet (no LLM key at all) —
       same "not connected" message Week 5 already gave, since retrieval
       can't even start.
    2. The question CAN be embedded, but nothing indexed for this course is
       actually close enough to be relevant — refuse rather than guess
       (Custom Instruction.md rule #3) and offer escalation.
    3. Relevant material WAS found — try to word an answer from it. If
       `generate_text` is still unconfigured, say so plainly while still
       naming which files looked relevant, instead of pretending nothing
       was found.
    """
    try:
        retrieved = retrieve_relevant_chunks(course=course, query_text=message_text)
    except LLMNotConfiguredError:
        return {
            "content": NOT_CONFIGURED_RAG_MESSAGE.format(faculty=_faculty_label(course)),
            "citations": [],
            "needs_faculty_attention": False,
        }

    if not retrieved:
        return {
            "content": NO_RELEVANT_MATERIAL_MESSAGE.format(
                course=course.code, faculty=_faculty_label(course)
            ),
            "citations": [],
            "needs_faculty_attention": True,
        }

    citations = [item.citation for item in retrieved]
    try:
        result = generate_text(
            message_text, context=build_context(retrieved), course_id=course.pk
        )
        return {
            "content": result.text,
            "citations": result.citations or citations,
            "needs_faculty_attention": False,
        }
    except LLMNotConfiguredError:
        sources = ", ".join(item.label for item in retrieved)
        return {
            "content": FOUND_BUT_NOT_CONFIGURED_RAG_MESSAGE.format(
                sources=sources, faculty=_faculty_label(course)
            ),
            "citations": citations,
            "needs_faculty_attention": False,
        }


_HANDLERS = {
    Intent.STRUCTURED_DATA: lambda course, msg: handle_structured_data(course, msg.content),
    Intent.HOMEWORK_EVAL: lambda course, msg: handle_homework_eval(course, msg),
    Intent.ESCALATION: lambda course, msg: handle_escalation(course),
    Intent.RAG: lambda course, msg: handle_rag(course, msg.content),
}


def generate_reply(*, student_message) -> dict:
    """Dispatch on `student_message.intent` (already classified at send time)."""
    course = student_message.conversation.course
    handler = _HANDLERS.get(student_message.intent, _HANDLERS[Intent.RAG])
    reply = handler(course, student_message)

    if student_message.intent == Intent.ESCALATION:
        AuditLog.objects.create(
            actor=student_message.conversation.student,
            action="chat_escalated",
            target_type="Conversation",
            target_id=str(student_message.conversation_id),
            detail={"message_id": student_message.pk, "course": course.code},
        )

    return reply
