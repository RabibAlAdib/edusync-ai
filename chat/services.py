"""
chat — the 4 intent-path handlers (Chatbot Spec §4), dispatched by
`generate_reply()`. Each returns a plain dict — {"content", "citations",
"needs_faculty_attention"} — so the SSE view (chat/views.py) doesn't need
to know anything about which path ran.

Two paths are fully real today (structured_data, escalation — neither one
needs an LLM). The other two (homework_eval, rag) call straight through to
`llm.services`, which is still the Week 2 stub: they correctly surface
`LLMNotConfiguredError` as an honest "not connected yet" message rather
than fabricating an answer — the same "real architecture, stub model call"
shape used throughout this project (ingestion's embedding step is the
closest precedent). Nothing here needs to change once a real key lands;
only `llm/services.py`'s two raises get replaced with real provider calls.
"""

from __future__ import annotations

from accounts.models import AuditLog
from llm.services import LLMNotConfiguredError, analyze_image, generate_text

from .intents import Intent

NOT_CONFIGURED_RAG_MESSAGE = (
    "I can't generate a real answer yet — no AI model is connected on this "
    "server. An instructor can still help directly, or you can escalate "
    "this question to {faculty} now."
)

NOT_CONFIGURED_VISION_MESSAGE = (
    "Homework evaluation needs an AI vision model, which isn't connected on "
    "this server yet. Your file has been saved — {faculty} can review it "
    "directly for now."
)


def _faculty_label(course) -> str:
    name = course.owner.get_full_name() or course.owner.username
    return f"{name} ({course.code})"


def handle_structured_data(course) -> dict:
    """
    Exam date/time/room and syllabus lookups must come from a database
    table, never the model's memory (Custom Instruction.md, design rule 1).
    The Routine & Exam Conflict Resolver module that will actually hold
    this data doesn't exist until Week 8 — so correctly saying "I don't
    have that yet" is the compliant behavior for an empty data source, not
    a shortcut being taken here.
    """
    return {
        "content": (
            "I don't have the official schedule loaded yet — the Routine & "
            "Exam Conflict Resolver module isn't live yet. Please check with "
            f"{_faculty_label(course)} or your department notice board for now."
        ),
        "citations": [],
        "needs_faculty_attention": False,
    }


def handle_homework_eval(course, attachment) -> dict:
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
            attachment.path, instruction="Evaluate this homework/assignment submission."
        )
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
    Real retrieval (query ingestion.Chunk, build cited context) is Week 6.
    Today this calls straight through to llm.generate_text() with no
    retrieved context, which the Week 2 stub correctly refuses until a real
    key exists.
    """
    try:
        result = generate_text(message_text, context=None, course_id=course.pk)
        return {
            "content": result.text,
            "citations": result.citations,
            "needs_faculty_attention": False,
        }
    except LLMNotConfiguredError:
        return {
            "content": NOT_CONFIGURED_RAG_MESSAGE.format(faculty=_faculty_label(course)),
            "citations": [],
            "needs_faculty_attention": False,
        }


_HANDLERS = {
    Intent.STRUCTURED_DATA: lambda course, msg: handle_structured_data(course),
    Intent.HOMEWORK_EVAL: lambda course, msg: handle_homework_eval(course, msg.attachment),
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
