from django.conf import settings
from django.db import models
from django.db.models import Q


class Conversation(models.Model):
    class Purpose(models.TextChoices):
        ONBOARDING = 'onboarding', 'Onboarding'
        CHECK_IN = 'check_in', 'Check-in'
        PLANNING = 'planning', 'Planning'
        GENERAL = 'general', 'General'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='conversations'
    )
    purpose = models.CharField(max_length=20, choices=Purpose.choices, default=Purpose.GENERAL)
    summary = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    last_message_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)
    # Client-generated idempotency key: repeating a "create conversation" request with the
    # same key returns the conversation it created instead of making another one.
    creation_key = models.CharField(max_length=64, null=True, blank=True)

    class Meta:
        db_table = 'conversations'
        ordering = ['-last_message_at']
        constraints = [
            # At most one live onboarding conversation per user, enforced by the database so
            # concurrent "start onboarding" requests cannot create parallel chats.
            models.UniqueConstraint(
                fields=['user'],
                condition=Q(purpose='onboarding', is_active=True),
                name='one_active_onboarding_conversation_per_user',
            ),
            models.UniqueConstraint(
                fields=['user', 'creation_key'],
                condition=Q(creation_key__isnull=False),
                name='unique_conversation_creation_key_per_user',
            ),
        ]

    def __str__(self):
        return f'{self.purpose} — {self.user.email} ({self.started_at:%Y-%m-%d})'


class MessageQuerySet(models.QuerySet):
    """Where a message sits in its conversation is ``(created_at, id)``: messages written in
    the same instant (a greeting and the prompt after it) are ordered by id. Everything that
    needs "the messages before this one" or "after the summary boundary" uses these, so the
    definition of the order exists once."""

    def before(self, created_at, pk):
        return self.filter(Q(created_at__lt=created_at) | Q(created_at=created_at, id__lt=pk))

    def after(self, created_at, pk):
        return self.filter(Q(created_at__gt=created_at) | Q(created_at=created_at, id__gt=pk))

    def through(self, created_at, pk):
        """This position and everything before it."""
        return self.filter(Q(created_at__lt=created_at) | Q(created_at=created_at, id__lte=pk))


class Message(models.Model):
    class Role(models.TextChoices):
        USER = 'user', 'User'
        ASSISTANT = 'assistant', 'Assistant'
        SYSTEM = 'system', 'System'

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name='messages'
    )
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField()
    tool_calls = models.JSONField(null=True, blank=True)
    tool_results = models.JSONField(null=True, blank=True)
    tokens_used = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = MessageQuerySet.as_manager()

    class Meta:
        db_table = 'messages'
        # Messages written in the same instant (a greeting and the prompt after it) share a
        # timestamp, so the id breaks the tie and keeps the order they were created in.
        ordering = ['created_at', 'id']

    def __str__(self):
        # No excerpt: a message is user content, and str() ends up in admin pages and logs.
        return f'[{self.role}] message {self.pk}'


class ChatTurn(models.Model):
    """One user message and the reply to it, as it moves through delivery.

    A turn is what makes sending safe to repeat. The client names each turn with a key it
    generated, so a retry, a double click or a reconnect finds the turn it already made
    instead of making another. The database enforces the two rules that matter:

    * one key is one turn per conversation (``chat_turn_unique_key_per_conversation``), and
    * a conversation has at most one turn in flight (``chat_turn_one_pending_per_conversation``),
      so overlapping sends are serialised rather than interleaved.

    ``status`` is explicit: *pending* while the provider is being asked, *completed* once
    the reply is saved, *failed* when it was not (the provider, or the request itself, gave
    out; ``error_code`` says which). A failed turn keeps the user's message and can be tried
    again with the same key; ``attempts`` counts the tries and fences stale ones. See
    ``mentor.turns`` and docs/chat-context.md.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        COMPLETED = 'completed', 'Completed'
        FAILED = 'failed', 'Failed'

    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name='turns'
    )
    client_key = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=1)
    error_code = models.CharField(max_length=40, blank=True)
    # The onboarding chat writes its messages together with the reply, so there the user's
    # message does not exist while the turn is pending.
    user_message = models.OneToOneField(
        Message, null=True, blank=True, on_delete=models.CASCADE, related_name='turn',
    )
    assistant_message = models.OneToOneField(
        Message, null=True, blank=True, on_delete=models.SET_NULL, related_name='replied_turn',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Set on every change of state, so for a pending turn it says when the attempt began.
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'chat_turns'
        ordering = ['created_at', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['conversation', 'client_key'],
                name='chat_turn_unique_key_per_conversation',
            ),
            models.UniqueConstraint(
                fields=['conversation'], condition=Q(status='pending'),
                name='chat_turn_one_pending_per_conversation',
            ),
        ]
        indexes = [models.Index(fields=['status', 'updated_at'], name='chat_turn_status_updated')]

    def __str__(self):
        return f'turn {self.client_key[:8]} ({self.status}, attempt {self.attempts})'


class Proposal(models.Model):
    class ProposalType(models.TextChoices):
        NEW_GOAL = 'new_goal', 'New Goal'
        PLAN_REVISION = 'plan_revision', 'Plan Revision'
        WEEKLY_PLAN = 'weekly_plan', 'Weekly Plan'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        EDITED = 'edited', 'Edited'
        EXPIRED = 'expired', 'Expired'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='proposals'
    )
    # Suggestions the mentor made in a conversation go with it (like its messages, summary and
    # what was remembered from it); what the user approved lives on as their own records.
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, null=True, blank=True
    )
    proposal_type = models.CharField(max_length=20, choices=ProposalType.choices)
    payload = models.JSONField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    user_edits = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'proposals'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.proposal_type} — {self.status} ({self.user.email})'
