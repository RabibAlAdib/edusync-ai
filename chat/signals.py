"""
chat/signals.py — the one-way door the `evaluation` app (Week 7) listens
through, instead of `chat` importing `evaluation` directly.

The Development Implementation Plan's app list is a dependency order:
"accounts -> courses -> llm -> ingestion -> chat -> evaluation -> ... " —
later apps may depend on earlier ones, never the reverse. `evaluation`
needs to know whenever a real homework-image evaluation happens in chat,
but `chat` must not import `evaluation` to tell it — that would be the
reverse dependency the app order rule forbids. A Django signal is the
standard way to keep that one-directional: `chat` just announces
`homework_evaluated` and has no idea (and does not need to know) who, if
anyone, is listening. `evaluation/signals.py` is what actually listens.
"""

from __future__ import annotations

import django.dispatch

# Sent by chat.services.handle_homework_eval() exactly when
# llm.analyze_image() succeeds for a homework-eval message — never on the
# honest "not configured yet" path, since there is nothing real to
# evaluate yet. Keyword arguments: `message` (the student's chat.Message,
# attachment included) and `feedback_text` (the AI's raw response text).
homework_evaluated = django.dispatch.Signal()
