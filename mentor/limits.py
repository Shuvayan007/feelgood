"""Every budget and bound for the mentor's context, summaries and memory, in one place.

Defaults live here; a deployment can override any of them through ``settings.MENTOR_CONTEXT``
(a dict). Token figures use ``core.textutil.estimate_tokens``, which errs high, and all of
them sit far below the model's context window.
"""
from __future__ import annotations

from django.conf import settings

DEFAULTS = {
    # ── what goes into a reply's context ────────────────────────
    'max_messages': 20,            # most recent messages sent verbatim
    'history_tokens': 3000,        # token budget for those messages
    'message_max_chars': 4000,     # a single older message is cut to this length
    'profile_tokens': 500,         # confirmed, non-sensitive profile lines
    'goals_max': 5,                # active goals
    'memory_max': 8,               # remembered items
    'memory_tokens': 400,
    'summary_tokens': 600,         # the stored summary, when it is used
    # ── delivering a reply (see mentor/turns.py) ────────────────
    'reply_max_tokens': 800,
    'reply_temperature': 0.7,
    'reply_timeout': 30.0,         # seconds to wait for the provider
    # A turn still pending after this long is treated as interrupted and may be retried. It
    # must stay above the provider timeout times its attempts.
    'turn_stale_seconds': 120,
    # ── keeping a summary of older messages ─────────────────────
    'summary_min_uncovered': 10,   # refresh once this many older messages are not covered
    'summary_keep_recent': 8,      # newest messages that are never folded into a summary
    'summary_input_tokens': 6000,  # messages fed to one summarisation call
    'summary_max_chars': 2000,
    'summary_timeout': 20.0,
    # ── remembering things across conversations ─────────────────
    'memory_timeout': 10.0,
    'memory_per_turn': 3,          # most new items taken from one message
    'memory_per_user': 150,        # most items kept per user
    'memory_min_message_chars': 20,
    'memory_prompt_items': 12,     # current memories shown to the extractor
    'memory_content_max_chars': 200,
    # days until a remembered item expires, by kind
    'expiry_days_fact': 365,
    'expiry_days_preference': 180,
    'expiry_days_constraint': 90,
}


def limit(name: str):
    overrides = getattr(settings, 'MENTOR_CONTEXT', None) or {}
    return overrides.get(name, DEFAULTS[name])


def memory_enabled() -> bool:
    return bool(getattr(settings, 'MENTOR_MEMORY_ENABLED', True))


def summary_enabled() -> bool:
    return bool(getattr(settings, 'MENTOR_SUMMARY_ENABLED', True))
