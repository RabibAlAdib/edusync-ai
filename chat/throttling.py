"""
chat/throttling.py — Week 11 security pass.

Before this, nothing stopped a signed-in Student from hammering
SendMessageView or StreamReplyView as fast as the browser could fire
requests — each one triggers real work (an intent classification, and
once an LLM key is configured, a real embedding + generation call), so an
unthrottled student account is a real cost/availability lever, not just a
theoretical one. A simple fixed-window counter in the shared Redis cache
(config/settings/base.py's CACHES["default"], Week 11) is enough for a
solo student project — no need for a sliding window or a dedicated
library.
"""

from __future__ import annotations

from django.core.cache import cache
from django.http import HttpResponse


class RateLimitMixin:
    """Mix in before View (or a View subclass) to cap how many requests
    one signed-in user can make to this view per time window. Anonymous
    requests are never throttled here — RoleRequiredMixin/LoginRequiredMixin
    already reject those before this ever runs."""

    rate_limit_count = 20
    rate_limit_window_seconds = 60

    def dispatch(self, request, *args, **kwargs):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            key = f"ratelimit:{self.__class__.__name__}:{user.pk}"
            # cache.add only succeeds (and starts the window) the first
            # time; every call after that just increments the same
            # counter until it expires — a standard fixed-window limiter.
            cache.add(key, 0, timeout=self.rate_limit_window_seconds)
            count = cache.incr(key)
            if count > self.rate_limit_count:
                return HttpResponse(
                    "Too many requests — please wait a moment and try again.",
                    status=429,
                    content_type="text/plain",
                )
        return super().dispatch(request, *args, **kwargs)
