"""
scheduler/signals.py — the one-way door `notifications` (Week 10) listens
through, same pattern as `chat.signals.homework_evaluated` -> `evaluation`.
`scheduler` must not import `notifications` (it comes before it in
`LOCAL_APPS`' dependency order); these signals are how `notifications`
finds out about a published schedule or a returned constraint without a
reverse import.
"""

from __future__ import annotations

import django.dispatch

# Sent by scheduler.solver.publish_exam_period() once its DB transaction
# actually commits (see that function's transaction.on_commit() call) —
# never earlier, so a notification can never point at a PublishedSchedule
# row that then failed to persist. Keyword arguments: `course` (the local
# or catalog course just published), `constraint`, and `time_slot`.
schedule_published = django.dispatch.Signal()

# Sent by scheduler.views.SchedulingAgentReturnView.post() right after an
# ExamConstraint is set to RETURNED_FOR_CORRECTION. Keyword arguments:
# `constraint` (the scheduler.ExamConstraint that was returned).
constraint_returned = django.dispatch.Signal()

# Sent by scheduler.exam_requests when a scheduling agent approves an exam room
# request (`approved=True`) or returns it (`approved=False`). Keyword
# arguments: `exam_request` and `approved`. `notifications` listens.
exam_request_decided = django.dispatch.Signal()
