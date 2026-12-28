"""Storing, ranking and removing what the mentor remembers.

``remember_from_message`` is the only way chat text becomes a memory, and it is best-effort:
a provider error, a refused candidate or a database hiccup is logged (by class and count, never
by content) and the chat carries on. Nothing here writes to the canonical profile or to goals.

Two rules keep deletion honest. An entry has exactly one source (a conversation and the user
message in it), so removing a conversation removes everything that came from it and nothing
else. And when a newer statement replaces an older one the older entry is *hidden*, not
merged into the newer: delete the newer one and the older one is used again.
"""
from __future__ import annotations

import hashlib
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core import llm
from core.textutil import estimate_tokens, normalise_text
from mentor.limits import limit, memory_enabled
from mentor.models import Conversation, Message

from . import extraction, guards
from .models import MemoryEntry

logger = logging.getLogger(__name__)

EXTRACTION_TEXT_MAX_CHARS = 2000
PREVIOUS_MESSAGE_MAX_CHARS = 500
CANDIDATE_POOL = 100
# Even when nothing is obviously on topic, this many of the most recent items are offered:
# a preference such as "likes short answers" matters whatever the subject.
MIN_ITEMS_IN_CONTEXT = 3


@dataclass
class RememberResult:
    stored: list[int] = field(default_factory=list)
    refreshed: list[int] = field(default_factory=list)
    replaced: int = 0
    rejected: Counter = field(default_factory=Counter)
    skipped: str | None = None


@dataclass(frozen=True)
class ContextMemory:
    text: str
    observed_on: date
    kind: str


# ── helpers ──────────────────────────────────────────────────────────────────

def content_key(text: str) -> str:
    return hashlib.sha256(guards.fold(text).encode()).hexdigest()


def expiry_for(kind: str, days: int | None, now):
    if days is None:
        name = f'expiry_days_{kind}'
        days = limit(name) if kind in ('fact', 'preference', 'constraint') else limit('expiry_days_fact')
    return now + timedelta(days=days)


def active_entries(user, now=None):
    """The entries that may be used for ``user``: checked by the server, not hidden by a newer
    statement, not expired. Always scoped to the user."""
    now = now or timezone.now()
    return MemoryEntry.objects.filter(
        user=user, evidence_checked_at__isnull=False, superseded_by__isnull=True,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))


def visible_entries(user, now=None):
    """What the user sees in their own list: everything that has not expired."""
    now = now or timezone.now()
    return MemoryEntry.objects.filter(user=user).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    )


# ── writing ──────────────────────────────────────────────────────────────────

def remember(user, conversation, message, candidates, *, now=None) -> RememberResult:
    """Store validated candidates taken from ``message``.

    A statement already remembered from the same conversation is refreshed instead of
    repeated; one from another conversation is a separate entry (source-specific
    provenance). A candidate that ``replaces`` an item hides or removes it (see ``_replace``).
    """
    if (
        conversation.user_id != user.pk or message.conversation_id != conversation.pk
        or message.role != Message.Role.USER
    ):
        raise ValueError('The message must be a user message in one of the user\'s own conversations.')
    result = RememberResult()
    if not candidates:
        return result
    now = now or timezone.now()
    with transaction.atomic():
        for candidate in candidates:
            key = content_key(candidate.content)
            expires = expiry_for(candidate.kind, candidate.expires_in_days, now)
            existing = _checked_from_source(user, conversation, key)
            if existing is None:
                try:
                    with transaction.atomic():
                        entry = MemoryEntry.objects.create(
                            user=user, memory_type=candidate.kind, content=candidate.content,
                            source_conversation=conversation, source_message=message,
                            evidence_checked_at=now, content_key=key, last_observed_at=now,
                            expires_at=expires,
                        )
                except IntegrityError:
                    existing = _checked_from_source(user, conversation, key)  # a concurrent turn won
                    if existing is None:
                        raise
                else:
                    result.stored.append(entry.pk)
                    if candidate.replaces:
                        _replace(user, conversation, entry, candidate.replaces, now, result)
                    continue
            _refresh(user, conversation, existing, candidate, expires, now, result)
        _enforce_cap(user)
    return result


def _checked_from_source(user, conversation, key):
    return MemoryEntry.objects.select_for_update().filter(
        user=user, source_conversation=conversation, content_key=key,
        evidence_checked_at__isnull=False,
    ).first()


def _refresh(user, conversation, entry, candidate, expires, now, result) -> None:
    """The user said an already remembered statement again.

    Saying it again extends its life. If a newer statement had hidden it, this one is the
    newest word on the matter again ("newest wins"): it is used again and whatever stood in
    for it is hidden behind it. A ``replaces`` from the model applies either way.
    """
    entry.last_observed_at = now
    if entry.expires_at is None or expires > entry.expires_at:
        entry.expires_at = expires
    fields = ['last_observed_at', 'expires_at']
    stood_in = None
    if entry.superseded_by_id is not None:
        stood_in = _current_statement_over(entry)
        entry.superseded_by = None
        fields.append('superseded_by')
    entry.save(update_fields=fields)
    if stood_in is not None:
        _replace(user, conversation, entry, stood_in.pk, now, result)
    if candidate.replaces:
        _replace(user, conversation, entry, candidate.replaces, now, result)
    result.refreshed.append(entry.pk)


def _current_statement_over(entry):
    """The entry that now speaks for ``entry``: the end of the chain of replacements."""
    seen = {entry.pk}
    current = entry.superseded_by
    while current is not None and current.pk not in seen:
        seen.add(current.pk)
        if current.superseded_by_id is None:
            return current
        current = current.superseded_by
    return None


def _replace(user, conversation, new, target_id, now, result) -> None:
    """``new`` updates or contradicts the active entry ``target_id``.

    From the same conversation, the old entry is simply removed (that conversation holds both
    statements, and keeping the outdated one would only keep more than needed); whatever it
    had itself replaced is now replaced by ``new``. From another conversation the old entry
    is kept but hidden behind ``new`` so that each conversation still owns exactly what came
    from it.
    """
    target = active_entries(user, now).filter(pk=target_id).exclude(pk=new.pk).first()
    if target is None:
        return
    if target.source_conversation_id == conversation.pk:
        MemoryEntry.objects.filter(superseded_by=target).update(superseded_by=new)
        target.delete()
    else:
        target.superseded_by = new
        target.save(update_fields=['superseded_by'])
    result.replaced += 1


def _enforce_cap(user) -> None:
    excess = MemoryEntry.objects.filter(user=user).count() - limit('memory_per_user')
    if excess <= 0:
        return
    # Least valuable first: not confirmed by the user, then the longest unrepeated.
    victims = list(
        MemoryEntry.objects.filter(user=user)
        .order_by('is_user_verified', 'last_observed_at', 'id')
        .values_list('pk', flat=True)[:excess]
    )
    MemoryEntry.objects.filter(pk__in=victims).delete()


def prune_expired(user=None, now=None) -> int:
    """Delete expired entries. What an expired entry had replaced goes with it: it is older
    still and was already contradicted, so it must not come back just because the statement
    that replaced it has aged out. Returns how many rows were removed."""
    now = now or timezone.now()
    removed = 0
    while True:
        expired = MemoryEntry.objects.filter(expires_at__lte=now)
        if user is not None:
            expired = expired.filter(user=user)
        ids = set(expired.values_list('pk', flat=True)[:500])
        if not ids:
            return removed
        frontier = set(ids)
        while frontier:
            frontier = set(
                MemoryEntry.objects.filter(superseded_by_id__in=frontier)
                .exclude(pk__in=ids).values_list('pk', flat=True)
            )
            ids |= frontier
        removed += MemoryEntry.objects.filter(pk__in=ids).delete()[0]


def delete_memories_from_conversation(conversation) -> int:
    """Everything remembered from ``conversation``. Called as part of deleting it."""
    return MemoryEntry.objects.filter(source_conversation=conversation).delete()[0]


# ── extracting from a message (best effort) ──────────────────────────────────

def remember_from_message(user, conversation, message) -> RememberResult:
    """Ask the model what is worth remembering from ``message``, validate it, store it.

    Never raises. Onboarding transcripts are never mined: their answers are the canonical
    profile's business (and often sensitive), not chat memory.
    """
    result = RememberResult()
    if not memory_enabled():
        result.skipped = 'disabled'
        return result
    if (
        conversation.user_id != user.pk or message.conversation_id != conversation.pk
        or message.role != Message.Role.USER
        or conversation.purpose == Conversation.Purpose.ONBOARDING
    ):
        result.skipped = 'not_applicable'
        return result
    text = normalise_text(message.content, EXTRACTION_TEXT_MAX_CHARS, single_line=False)
    if len(text) < limit('memory_min_message_chars'):
        result.skipped = 'too_short'
        return result
    try:
        existing = list(
            active_entries(user).order_by('-last_observed_at', '-id')
            .values_list('pk', 'content')[: limit('memory_prompt_items')]
        )
        previous = (
            Message.objects.filter(conversation=conversation, role=Message.Role.ASSISTANT)
            .before(message.created_at, message.pk).order_by('-created_at', '-id')
            .values_list('content', flat=True).first()
        )
        previous = normalise_text(previous, PREVIOUS_MESSAGE_MAX_CHARS) if previous else None
        max_items, max_chars = limit('memory_per_turn'), limit('memory_content_max_chars')
        completion = llm.complete(
            extraction.build_messages(text, previous, existing),
            tools=[extraction.build_tool(max_items, max_chars)], tool_choice='required',
            max_tokens=500, timeout=limit('memory_timeout'), max_retries=0,
        )
        parsed = extraction.parse(
            completion.tool_calls, user_text=text, existing_ids={pk for pk, _ in existing},
            max_items=max_items, max_chars=max_chars,
        )
        result = remember(user, conversation, message, parsed.candidates)
        result.rejected.update(parsed.rejected)
        prune_expired(user)
    except llm.ProviderError:
        result.skipped = 'provider'
    except Exception as error:  # never let remembering get in the way of the conversation
        logger.warning('memory.remember.failed error=%s', type(error).__name__)
        result.skipped = 'error'
    else:
        logger.info(
            'memory.remembered user=%s conversation=%s stored=%d refreshed=%d replaced=%d rejected=%s',
            user.pk, conversation.pk, len(result.stored), len(result.refreshed), result.replaced,
            dict(result.rejected),
        )
    return result


# ── reading for a prompt ─────────────────────────────────────────────────────

def select_for_context(user, query_text: str, *, max_items: int, token_budget: int, now=None):
    """The few remembered items worth showing the model for this message.

    Only active entries (see ``active_entries``) for this user, the same statement said in
    several conversations shown once (newest), re-screened for anything that must not be put
    in a prompt. On-topic items come first, then the most recent up to
    ``MIN_ITEMS_IN_CONTEXT``, all within the token budget.
    """
    entries = list(active_entries(user, now).order_by('-last_observed_at', '-id')[:CANDIDATE_POOL])
    seen: set[str] = set()
    unique = []
    for entry in entries:
        if entry.content_key in seen or not guards.is_safe_to_show(entry.content):
            continue
        seen.add(entry.content_key)
        unique.append(entry)
    wanted = guards.source_keywords(query_text)
    scored = [(len(guards.claim_keywords(e.content) & wanted), i, e) for i, e in enumerate(unique)]
    # i is the recency rank (the list is newest first), so it breaks ties towards newer.
    relevant = [e for score, i, e in sorted(scored, key=lambda t: (-t[0], t[1])) if score > 0]
    chosen = relevant[:max_items]
    if len(chosen) < min(MIN_ITEMS_IN_CONTEXT, max_items):
        for entry in unique:
            if len(chosen) >= min(MIN_ITEMS_IN_CONTEXT, max_items):
                break
            if entry not in chosen:
                chosen.append(entry)
    lines, used = [], 0
    for entry in chosen:
        text = normalise_text(entry.content, limit('memory_content_max_chars'))
        cost = estimate_tokens(text) + 6
        if used + cost > token_budget:
            break
        used += cost
        lines.append(ContextMemory(text, entry.last_observed_at.date(), entry.memory_type))
    return lines
