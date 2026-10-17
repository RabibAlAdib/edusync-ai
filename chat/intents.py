"""
4-path intent router (Chatbot Spec v1.2 §4 — Student interaction flow).

Rule-based today, on purpose: classifying "what kind of question is this"
doesn't need an LLM call, so this routes correctly before any API key
exists, exactly like ingestion/providers.py's MockDriveProvider lets the
rest of that pipeline be real before a Drive credential exists. Swapping
this for an LLM-based classifier later (if ever needed for nuance) is a
change inside this one function — no call site changes.
"""

from __future__ import annotations

ESCALATION_PHRASES = (
    "ask faculty",
    "ask my faculty",
    "talk to my professor",
    "talk to my teacher",
    "speak to faculty",
    "speak to my professor",
    "speak with my teacher",
    "contact faculty",
    "contact my professor",
    "talk to a human",
    "escalate",
)

STRUCTURED_DATA_KEYWORDS = (
    "exam date",
    "exam time",
    "exam room",
    "exam schedule",
    "room no",
    "room number",
    "what room",
    "what time is the exam",
    "when is the exam",
    "class schedule",
    "class time",
    "class routine",
    "syllabus",
    "routine",
)

# A solution-format request ("show me the answer format faculty uses") is
# a faculty-uploaded-image lookup (chat.models.SolutionFormat), not a
# generated answer — the same "DB fact, not model guess" shape as the
# exam/schedule keywords above, so it shares the STRUCTURED_DATA intent
# and chat.services.handle_structured_data branches on these keywords
# internally. Kept as its own tuple (rather than merged into the one
# above) because the two map to two different lookups once dispatched.
SOLUTION_FORMAT_KEYWORDS = (
    "solution format",
    "solution formate",
    "answer format",
    "answer formate",
    "example answer",
    "sample answer",
    "model answer",
    "solved example",
    "exam format",
)


class Intent:
    RAG = "rag"
    STRUCTURED_DATA = "structured_data"
    HOMEWORK_EVAL = "homework_eval"
    ESCALATION = "escalation"

    CHOICES = (
        (RAG, "Course question (RAG)"),
        (STRUCTURED_DATA, "Structured data lookup"),
        (HOMEWORK_EVAL, "Homework/exam image evaluation"),
        (ESCALATION, "Escalate to faculty"),
    )


def classify_intent(text: str, *, has_attachment: bool) -> str:
    """
    An attachment always means "evaluate my work" (FR per Chatbot Spec §5)
    regardless of any accompanying caption text. Otherwise: an explicit ask
    to reach a human wins over a structured-data-shaped question (so "ask
    faculty what room the exam is in" escalates, rather than getting the
    canned structured-data answer), then a structured-data keyword, and
    anything else defaults to the RAG (course-content) path.
    """
    if has_attachment:
        return Intent.HOMEWORK_EVAL

    lowered = text.lower()

    if any(phrase in lowered for phrase in ESCALATION_PHRASES):
        return Intent.ESCALATION

    if any(keyword in lowered for keyword in STRUCTURED_DATA_KEYWORDS + SOLUTION_FORMAT_KEYWORDS):
        return Intent.STRUCTURED_DATA

    return Intent.RAG
