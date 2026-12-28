"""The user's onboarding conversation: finding it and, when asked, starting it.

At most one live (``is_active``) onboarding conversation exists per user, guaranteed by a
database constraint. Starting is an explicit operation (never a side effect of loading a
page) that returns the existing conversation if there is one, so a refresh, a repeat
request or two concurrent requests all end up in the same conversation with a single
greeting.
"""
from __future__ import annotations

from django.db import IntegrityError

from mentor import services as mentor_services
from mentor.models import Conversation

from .errors import Ineligible
from .messages import ELIGIBILITY_MESSAGES
from .services import UNDERAGE, ProfileService


def active_conversation(user):
    """The user's live onboarding conversation, or ``None``. Read-only."""
    return Conversation.objects.filter(
        user=user, purpose=Conversation.Purpose.ONBOARDING, is_active=True,
    ).first()


def start_or_resume(user, opening_text: str) -> tuple[Conversation, bool]:
    """Return ``(conversation, created)`` for the user's single live onboarding conversation.

    A new conversation begins with the standard greeting followed by ``opening_text`` (the
    first unanswered question), both written in the same transaction as the conversation.
    Someone who declared they are under 18 does not get one.
    """
    service = ProfileService(user)
    with service.locked():
        if service.eligibility() == UNDERAGE:
            raise Ineligible(ELIGIBILITY_MESSAGES['underage'], eligibility=UNDERAGE)
        conversation = active_conversation(user)
        created = False
        if conversation is None:
            try:
                conversation, created = mentor_services.create_conversation(
                    user, Conversation.Purpose.ONBOARDING, follow_ups=[opening_text],
                )
            except IntegrityError:
                # A concurrent request created it first; use that one.
                conversation = active_conversation(user)
                if conversation is None:
                    raise
        service.attach_conversation(conversation)
    return conversation, created
