"""Delivering one chat turn safely: serialised, idempotent, and visible while it is in flight.

A *turn* is a user message and the reply to it (``ChatTurn``). The client names every turn
with a key it generated, and the rules that make sending safe to repeat live here:

* **One key, one turn.** Sending the same key again finds the turn that already exists. If
  it finished, its stored reply is returned and nothing else happens (no second user message,
  no second reply, no second provider call). If it is still in flight the repeat is refused.
  If it failed, the same turn is tried again with the user's message it already has.
* **One turn in flight per conversation.** Overlapping sends (a double click, two tabs) are
  refused rather than interleaved. The database enforces it with a partial unique index, so
  it holds across processes and does not depend on the locking in this module.
* **No transaction around the provider.** ``begin`` and ``finish_reply`` are short
  transactions on either side of the model call; nothing is held open while it runs.
* **Failure is a state, not a lost request.** A turn that could not be answered is marked
  ``failed`` with a code, keeps the user's message, and nothing is invented in place of a
  reply. A turn whose request never finished (the process died, the connection dropped) is
  found *pending* long after it should have been done and is recovered as ``interrupted``.
* **Stale attempts cannot write.** Each try carries its attempt number; saving a reply
  only succeeds for the attempt that still owns the turn, so a slow request that was written
  off as interrupted cannot add a second reply after its retry has answered.

Nothing here logs message text: only the turn's id-free outcome and the error class.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .limits import limit
from .models import ChatTurn, Conversation, Message

logger = logging.getLogger(__name__)

KEY_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')

PENDING = ChatTurn.Status.PENDING
COMPLETED = ChatTurn.Status.COMPLETED
FAILED = ChatTurn.Status.FAILED

# Why a turn failed (``ChatTurn.error_code``).
INTERRUPTED = 'interrupted'
PROVIDER_UNAVAILABLE = 'provider_unavailable'
INTERNAL_ERROR = 'internal_error'


def is_valid_turn_key(value) -> bool:
    return isinstance(value, str) and bool(KEY_RE.match(value))


class TurnError(Exception):
    code = 'turn_error'
    default = 'This message could not be sent.'

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default)
        self.message = message or self.default


class TurnInProgress(TurnError):
    code = 'turn_in_progress'
    default = 'A reply to your last message is still being written. Wait for it, then try again.'


class TurnKeyReused(TurnError):
    code = 'turn_key_reused'
    default = 'This turn_key was already used for a different message.'


class TurnSuperseded(TurnError):
    code = 'turn_superseded'
    default = (
        'A newer message has been sent in this conversation, so this one can no longer be '
        'retried. Send it again as a new message.'
    )


@dataclass(frozen=True)
class Begun:
    turn: ChatTurn
    # The attempt that owns the turn. Only this attempt may finish or fail it.
    attempt: int
    # The turn had already finished: return its stored reply and do nothing else.
    replay: bool = False
    # A failed turn is being tried again (the user's message already exists).
    resumed: bool = False


# ── starting ─────────────────────────────────────────────────────────────────

def begin(conversation, key: str | None = None, *, content: str | None = None, now=None) -> Begun:
    """Start the turn named ``key`` in ``conversation``, or find the one that already exists.

    ``content`` is the user's message. When given it is saved together with the turn, in one
    transaction, so a turn never exists without its message. (The onboarding chat saves both
    messages with the reply instead and passes none.) Without a ``key`` the turn gets a
    random one: it is still serialised and tracked, but cannot be retried by name.

    Raises ``TurnInProgress`` (another turn, or this one, is still in flight),
    ``TurnKeyReused`` (the key belongs to a different message), ``TurnSuperseded`` (a newer
    turn exists) and ``Conversation.DoesNotExist`` (the conversation is gone).
    """
    if key is not None and not is_valid_turn_key(key):
        raise ValueError('turn_key must be 8-64 characters of A-Z a-z 0-9 _ -')
    key = key or uuid.uuid4().hex
    now = now or timezone.now()
    for _ in range(2):
        try:
            with transaction.atomic():
                return _begin(conversation, key, content, now)
        except IntegrityError:
            # Lost a race with a concurrent request on one of the two unique indexes. The
            # second pass sees the winner and answers accordingly.
            continue
    raise TurnInProgress()


def _begin(conversation, key, content, now) -> Begun:
    # Serialises concurrent starts for this conversation where the database has row locks;
    # the unique indexes are what guarantee the rules where it has not (SQLite).
    locked = Conversation.objects.select_for_update().get(pk=conversation.pk)
    recover_interrupted(locked, now)
    existing = (
        ChatTurn.objects.filter(conversation=locked, client_key=key)
        .select_related('user_message').first()
    )
    if existing is not None:
        return _again(existing, content)
    if ChatTurn.objects.filter(conversation=locked, status=PENDING).exists():
        raise TurnInProgress()
    user_message = None
    if content is not None:
        user_message = Message.objects.create(
            conversation=locked, role=Message.Role.USER, content=content,
        )
        # auto_now refreshes last_message_at only on save().
        locked.save(update_fields=['last_message_at'])
    turn = ChatTurn.objects.create(conversation=locked, client_key=key, user_message=user_message)
    return Begun(turn, attempt=turn.attempts)


def _again(existing: ChatTurn, content) -> Begun:
    """The key has been used: replay a finished turn, refuse one in flight, retry a failed one."""
    if content is not None:
        stored = existing.user_message
        if stored is not None and stored.content != content:
            raise TurnKeyReused()
    if existing.status == COMPLETED and existing.assistant_message_id is not None:
        return Begun(existing, attempt=existing.attempts, replay=True)
    if existing.status == PENDING:
        raise TurnInProgress()
    # Failed (or finished but its reply is gone): run it again.
    others = ChatTurn.objects.filter(conversation_id=existing.conversation_id)
    if others.filter(status=PENDING).exclude(pk=existing.pk).exists():
        raise TurnInProgress()
    if others.filter(pk__gt=existing.pk).exists():
        raise TurnSuperseded()
    existing.status = PENDING
    existing.attempts += 1
    existing.error_code = ''
    existing.assistant_message = None
    existing.save(update_fields=['status', 'attempts', 'error_code', 'assistant_message', 'updated_at'])
    logger.info('chat.turn.retried attempt=%d', existing.attempts)
    return Begun(existing, attempt=existing.attempts, resumed=True)


# ── finishing ────────────────────────────────────────────────────────────────

class _Lost(Exception):
    """The attempt no longer owns the turn."""


def complete(turn: ChatTurn, attempt: int, *, assistant_message, user_message=None, now=None) -> bool:
    """Mark the turn completed with its reply, if ``attempt`` still owns it. Call inside the
    transaction that saves the messages, so the turn and its messages change together."""
    fields = {
        'status': COMPLETED, 'error_code': '', 'assistant_message': assistant_message,
        'updated_at': now or timezone.now(),
    }
    if user_message is not None:
        fields['user_message'] = user_message
    return bool(
        ChatTurn.objects.filter(pk=turn.pk, status=PENDING, attempts=attempt).update(**fields)
    )


def finish_reply(turn: ChatTurn, attempt: int, content: str, *, now=None):
    """Save the assistant's reply and complete the turn, atomically.

    Returns the reply, or ``None`` if the attempt no longer owns the turn (another attempt
    took over, or the conversation was deleted meanwhile). Nothing is saved in that case.
    """
    now = now or timezone.now()
    try:
        with transaction.atomic():
            reply = Message.objects.create(
                conversation_id=turn.conversation_id, role=Message.Role.ASSISTANT, content=content,
            )
            if not complete(turn, attempt, assistant_message=reply, now=now):
                raise _Lost()
            Conversation.objects.filter(pk=turn.conversation_id).update(last_message_at=now)
    except _Lost:
        return None
    return reply


def fail(turn: ChatTurn, attempt: int, code: str, *, now=None) -> bool:
    """Mark the turn failed, if ``attempt`` still owns it. The user's message is kept."""
    failed = bool(
        ChatTurn.objects.filter(pk=turn.pk, status=PENDING, attempts=attempt).update(
            status=FAILED, error_code=code, updated_at=now or timezone.now(),
        )
    )
    if failed:
        logger.warning('chat.turn.failed code=%s attempt=%d', code, attempt)
    return failed


# ── recovering and reading ───────────────────────────────────────────────────

def recover_interrupted(conversation, now=None) -> int:
    """Turns still pending long after they should have finished lost their request (the
    process died, the connection dropped): mark them failed so they can be retried."""
    now = now or timezone.now()
    cutoff = now - timedelta(seconds=limit('turn_stale_seconds'))
    count = ChatTurn.objects.filter(
        conversation=conversation, status=PENDING, updated_at__lt=cutoff,
    ).update(status=FAILED, error_code=INTERRUPTED, updated_at=now)
    if count:
        logger.warning('chat.turn.interrupted count=%d', count)
    return count


def unfinished(conversation):
    """The conversation's newest turn if it has no reply yet (pending or failed), else None."""
    latest = (
        ChatTurn.objects.filter(conversation=conversation).select_related('user_message')
        .order_by('-created_at', '-id').first()
    )
    return latest if latest is not None and latest.status != COMPLETED else None


def describe(turn: ChatTurn) -> dict:
    return {
        'key': turn.client_key, 'status': turn.status, 'attempts': turn.attempts,
        'error_code': turn.error_code or None, 'retryable': turn.status == FAILED,
    }
