"""
evaluation/services.py — turns a vision result's free text into a pending
Evaluation.

Score parsing is intentionally conservative: it looks for an explicit
"Score: N/M" (or "Grade: N/M") pattern in the AI's own text and extracts
it only when unambiguous. Anything else leaves `ai_suggested_score` as
None rather than guessing a number that was never actually stated — the
full feedback text is always kept either way, and per Custom
Instruction.md rule #5 a faculty member sets the real `final_score`
regardless of whether a suggested one was found.
"""

from __future__ import annotations

import re

from .models import Evaluation

_SCORE_PATTERN = re.compile(r"(?:score|grade)\s*[:=]?\s*(\d{1,3})\s*/\s*(\d{1,3})", re.IGNORECASE)


def parse_suggested_score(feedback_text: str, *, max_score: int = 100) -> int | None:
    """Extracts a 'Score: N/M' style figure and normalizes it onto `max_score`."""
    match = _SCORE_PATTERN.search(feedback_text)
    if not match:
        return None
    score, out_of = int(match.group(1)), int(match.group(2))
    if out_of <= 0 or score > out_of:
        return None
    return round(score * max_score / out_of)


def create_pending_evaluation(*, message, feedback_text: str, max_score: int = 100) -> Evaluation:
    conversation = message.conversation
    return Evaluation.objects.create(
        message=message,
        course=conversation.course,
        student=conversation.student,
        max_score=max_score,
        ai_suggested_score=parse_suggested_score(feedback_text, max_score=max_score),
        ai_feedback=feedback_text,
    )
