"""
evaluation/signals.py — the listening half of chat/signals.py's
`homework_evaluated`. `evaluation` is allowed to depend on `chat` (it
comes after it in the app dependency order); this is how it finds out
about a real homework evaluation without `chat` ever importing back.

Connected in EvaluationConfig.ready() — see evaluation/apps.py.
"""

from __future__ import annotations

from django.dispatch import receiver

from chat.signals import homework_evaluated

from .services import create_pending_evaluation


@receiver(homework_evaluated)
def _create_pending_evaluation(sender, *, message, feedback_text, **kwargs):
    create_pending_evaluation(message=message, feedback_text=feedback_text)
