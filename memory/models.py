"""What the mentor remembers across conversations, and summaries of long conversations.

Both are *derived* data: context for the mentor, never a source of truth. The canonical
profile lives in ``onboarding.ProfileAnswer`` and actual goals in ``goals.Goal``; nothing here
is ever promoted into either. See docs/chat-context.md.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

UNCHECKED = 'unchecked'
CHECKED = 'checked'
CONFIRMED = 'confirmed'


class MemoryEntry(models.Model):
    """One thing the mentor remembers about a user, from one place in one conversation.

    * **Provenance.** Chat-derived entries name the conversation *and* the user message they
      came from (``source_message``). An entry never merges several sources: the same fact
      said in two conversations is two entries, so deleting either conversation removes
      exactly what came from it. Deleting the conversation (or just the message) deletes
      the entry; see ``memory.signals``.
    * **Verification.** ``evidence_checked_at`` is set only by the server, after it found
      the user's own words supporting the entry. An entry without it (an older row, or one
      added by hand) is *unchecked* and is never sent to the model. ``is_user_verified`` is
      the user's own explicit confirmation, which nothing in the app sets yet.
    * **Supersession.** When a newer statement contradicts an entry, the older one points at
      it through ``superseded_by`` and stops being used. If the newer entry is deleted the
      link clears and the older entry is used again.
    * **Expiry.** ``expires_at`` is honoured everywhere an entry is read; expired rows are
      removed by ``memory.services.prune_expired``.
    """

    class MemoryType(models.TextChoices):
        FACT = 'fact', 'Fact'
        PREFERENCE = 'preference', 'Preference'
        CONSTRAINT = 'constraint', 'Constraint'
        REFLECTION = 'reflection', 'Reflection'
        DECISION = 'decision', 'Decision'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='memory_entries'
    )
    memory_type = models.CharField(max_length=15, choices=MemoryType.choices)
    content = models.TextField()
    structured_data = models.JSONField(null=True, blank=True)
    source_conversation = models.ForeignKey(
        'mentor.Conversation', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='extracted_memories'
    )
    # The user message this was taken from. Deleting that message deletes the entry.
    source_message = models.ForeignKey(
        'mentor.Message', on_delete=models.CASCADE, null=True, blank=True,
        related_name='derived_memories'
    )
    is_user_verified = models.BooleanField(default=False)
    evidence_checked_at = models.DateTimeField(null=True, blank=True)
    # Normalised-content hash: the same statement from the same source is one entry.
    content_key = models.CharField(max_length=64, blank=True, default='')
    # When the user last said (or repeated) it. Newest wins when entries are ranked.
    last_observed_at = models.DateTimeField(default=timezone.now)
    superseded_by = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='replaces'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name_plural = 'memory entries'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'memory_type']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'source_conversation', 'content_key'],
                condition=Q(evidence_checked_at__isnull=False, source_conversation__isnull=False),
                name='memory_one_checked_entry_per_source_and_content',
            ),
            models.CheckConstraint(
                condition=Q(evidence_checked_at__isnull=True) | ~Q(content_key=''),
                name='memory_checked_entries_have_a_content_key',
            ),
        ]

    def __str__(self):
        return f'{self.memory_type}: {self.content[:60]}'

    @property
    def verification(self) -> str:
        if self.is_user_verified:
            return CONFIRMED
        return CHECKED if self.evidence_checked_at is not None else UNCHECKED

    def clean(self):
        super().clean()
        conversation = self.source_conversation if self.source_conversation_id else None
        if conversation is not None and conversation.user_id != self.user_id:
            raise ValidationError({'source_conversation': 'The conversation belongs to a different user.'})
        message = self.source_message if self.source_message_id else None
        if message is not None and conversation is not None and message.conversation_id != conversation.pk:
            raise ValidationError({'source_message': 'The message is not part of the source conversation.'})
        if self.superseded_by_id and self.superseded_by.user_id != self.user_id:
            raise ValidationError({'superseded_by': "An entry can only be replaced by the same user's entry."})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class ConversationSummary(models.Model):
    """A summary of the *older* part of one conversation, so a long chat keeps its thread.

    Coverage is stated in message ids and is a prefix of the conversation: every message up
    to and including ``messages_covered_to`` (ordered by ``(created_at, id)``) is summarised
    and none after it is. ``messages_covered_from`` is the first message id covered and
    ``message_count`` how many messages that is; a summary whose boundary message is gone,
    or whose count no longer matches, is not used (``memory.summaries``). One row per
    conversation; it is replaced, never accumulated.
    """

    conversation = models.ForeignKey(
        'mentor.Conversation', on_delete=models.CASCADE,
        related_name='summaries'
    )
    summary_text = models.TextField()
    key_decisions = models.JSONField(default=list)
    facts_extracted = models.JSONField(default=list)
    messages_covered_from = models.IntegerField()
    messages_covered_to = models.IntegerField()
    message_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'conversation summaries'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['conversation'], name='memory_one_summary_per_conversation'),
        ]

    def __str__(self):
        return f'Summary for conversation {self.conversation_id}'
