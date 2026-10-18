"""
evaluation/signals.py — two directions, same file:

1. The listening half of chat/signals.py's `homework_evaluated`.
   `evaluation` is allowed to depend on `chat` (it comes after it in the
   app dependency order); this is how it finds out about a real homework
   evaluation without `chat` ever importing back.
2. `evaluation_reviewed` (Week 10) — the outgoing half of the same
   one-way-door pattern, now going the other direction: `notifications`
   comes after `evaluation` in LOCAL_APPS, so `evaluation` announces this
   and has no idea who, if anyone, is listening.
   notifications/receivers.py is what actually listens.

Connected in EvaluationConfig.ready() — see evaluation/apps.py.
"""

from __future__ import annotations

import django.dispatch
from django.dispatch import receiver

from chat.signals import homework_evaluated

from .services import create_pending_evaluation

# Sent by evaluation.views.FacultyEvaluationReviewView.post() right after
# an Evaluation is saved with its final status. Keyword arguments:
# `evaluation` (the evaluation.Evaluation that was just reviewed).
evaluation_reviewed = django.dispatch.Signal()


@receiver(homework_evaluated)
def _create_pending_evaluation(sender, *, message, feedback_text, **kwargs):
    create_pending_evaluation(message=message, feedback_text=feedback_text)
