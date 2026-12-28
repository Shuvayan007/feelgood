"""Creating conversations: the one place that decides how a conversation begins.

Every new conversation starts with the same persisted assistant greeting, written in the
same transaction as the conversation itself so a conversation can never exist without it
and a repeat request can never add a second one. Creation is idempotent per
``(user, creation_key)``: a client that retries (timeout, double click, refresh) with the
same key gets the conversation it already created.
"""
from __future__ import annotations

import re
from typing import Iterable

from django.db import IntegrityError, transaction

from .models import Conversation, Message

GREETING = (
    "You are speaking with Feel Good, your AI personal mentor. I'm here to help you define "
    "meaningful goals and guide you toward achieving them through personalized, actionable "
    "steps. How can I assist you today?"
)

CHECK_IN_PROMPT = (
    "Good to see you! Let's review your day. What did you accomplish since we last spoke?"
)

CREATION_KEY_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')


class CreationKeyReused(Exception):
    """The key was already used to create a conversation with a different purpose."""


def is_valid_creation_key(value) -> bool:
    return isinstance(value, str) and bool(CREATION_KEY_RE.match(value))


def create_conversation(
    user, purpose: str = Conversation.Purpose.GENERAL, *, creation_key: str | None = None,
    follow_ups: Iterable[str] = (),
) -> tuple[Conversation, bool]:
    """Return ``(conversation, created)``. ``follow_ups`` are assistant messages that come
    after the greeting (for example the check-in prompt)."""
    if creation_key is not None and not is_valid_creation_key(creation_key):
        raise ValueError('creation_key must be 8-64 characters of A-Z a-z 0-9 _ -')
    follow_ups = tuple(follow_ups)

    def existing():
        found = Conversation.objects.filter(user=user, creation_key=creation_key).first()
        if found is not None and found.purpose != purpose:
            raise CreationKeyReused()
        return found

    if creation_key:
        found = existing()
        if found is not None:
            return found, False
    try:
        with transaction.atomic():
            conversation = Conversation.objects.create(
                user=user, purpose=purpose, creation_key=creation_key or None,
            )
            for text in (GREETING, *follow_ups):
                Message.objects.create(
                    conversation=conversation, role=Message.Role.ASSISTANT, content=text,
                )
    except IntegrityError:
        # Lost a race with a concurrent request carrying the same key.
        found = existing() if creation_key else None
        if found is None:
            raise
        return found, False
    return conversation, True
