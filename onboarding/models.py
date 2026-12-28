from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from . import catalog as catalog_registry
from .catalog.schema import ELIGIBILITY_FIELD
from .catalog.types import ValueInvalid
from .lookups import clean_context


def _validate_typed_value(instance, *, require_canonical=True):
    """Check ``instance.value`` against the catalog definition it was recorded under."""
    try:
        catalog = catalog_registry.get_catalog(instance.question_version)
    except KeyError:
        raise ValidationError({'question_version': 'Unknown questionnaire version.'}) from None
    field = catalog.get(instance.field_id)
    if field is None:
        raise ValidationError({'field_id': 'Unknown question for this questionnaire version.'})
    if (instance.unit or '') != (field.unit or ''):
        raise ValidationError({'unit': 'Unit does not match the question.'})
    try:
        cleaned = field.type.clean(instance.value, ctx=clean_context(instance.user_id))
    except ValueInvalid as error:
        raise ValidationError({'value': error.message}) from None
    if require_canonical and cleaned != instance.value:
        raise ValidationError({'value': 'Value must be stored in canonical form.'})
    return field


class OnboardingSession(models.Model):
    """Progress through one questionnaire version for one user.

    Completion is only ever set by ``ProfileService.complete`` and is re-checked against
    the live answers whenever access is evaluated; this row alone never unlocks anything.
    """

    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'In progress'
        COMPLETED = 'completed', 'Completed'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='onboarding_sessions'
    )
    questionnaire_version = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.IN_PROGRESS)
    # Where to resume. Only a hint: the service recomputes it from unresolved questions.
    current_section = models.CharField(max_length=40, blank=True)
    current_field_id = models.CharField(max_length=64, blank=True)
    # Deleting the chat detaches it here (SET_NULL); progress and confirmed answers survive.
    conversation = models.OneToOneField(
        'mentor.Conversation', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='onboarding_session',
    )
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Completion is the explicit review confirmation: both are set together, atomically.
    completed_at = models.DateTimeField(null=True, blank=True)
    review_digest = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ['-questionnaire_version']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'questionnaire_version'], name='onboarding_one_session_per_version',
            ),
            models.CheckConstraint(
                condition=(
                    Q(status='in_progress', completed_at__isnull=True)
                    | (Q(status='completed', completed_at__isnull=False) & ~Q(review_digest=''))
                ),
                name='onboarding_session_completion_is_consistent',
            ),
        ]

    def __str__(self):
        return f'v{self.questionnaire_version} {self.status} (user {self.user_id})'

    def clean(self):
        super().clean()
        if self.conversation_id:
            conversation = self.conversation
            if conversation.user_id != self.user_id:
                raise ValidationError({'conversation': 'The conversation belongs to a different user.'})
            if conversation.purpose != conversation.Purpose.ONBOARDING:
                raise ValidationError({'conversation': 'Only an onboarding conversation can be attached.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class ProfileAnswer(models.Model):
    """The canonical record for one question: the confirmed value, or why there is none.

    ``value`` is present exactly when ``status`` is ``confirmed``. "None" is a confirmed
    empty value (``[]``), which is deliberately different from ``unknown``, ``skipped``
    and ``declined`` (no value). Conversation text is never copied here.
    """

    class Status(models.TextChoices):
        UNKNOWN = 'unknown', 'Unknown'
        SKIPPED = 'skipped', 'Skipped'
        DECLINED = 'declined', 'Declined'
        CONFIRMED = 'confirmed', 'Confirmed'

    class Source(models.TextChoices):
        CHAT = 'chat', 'Onboarding chat'
        FORM = 'form', 'Onboarding form'
        PROFILE_EDIT = 'profile_edit', 'Profile edit'
        LEGACY_PROFILE = 'legacy_profile', 'Earlier profile data'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile_answers'
    )
    field_id = models.CharField(max_length=64)
    status = models.CharField(max_length=12, choices=Status.choices)
    value = models.JSONField(null=True, blank=True)
    unit = models.CharField(max_length=24, blank=True)
    source = models.CharField(max_length=20, choices=Source.choices)
    question_version = models.PositiveSmallIntegerField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['field_id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'field_id'], name='onboarding_one_answer_per_field'),
            models.CheckConstraint(
                condition=(
                    Q(status='confirmed', value__isnull=False)
                    | (~Q(status='confirmed') & Q(value__isnull=True))
                ),
                name='onboarding_answer_value_matches_status',
            ),
            models.CheckConstraint(
                condition=(
                    Q(status='confirmed', confirmed_at__isnull=False)
                    | (~Q(status='confirmed') & Q(confirmed_at__isnull=True))
                ),
                name='onboarding_answer_confirmed_at_matches_status',
            ),
        ]

    def __str__(self):
        return f'{self.field_id}: {self.status}'

    def clean(self):
        super().clean()
        if self.status == self.Status.CONFIRMED:
            if self.value is None:
                raise ValidationError({'value': 'A confirmed answer needs a value.'})
            _validate_typed_value(self)
        else:
            if self.value is not None:
                raise ValidationError({'value': 'Only a confirmed answer carries a value.'})
            catalog = catalog_registry.get_catalog(self.question_version)
            if catalog.get(self.field_id) is None:
                raise ValidationError({'field_id': 'Unknown question for this questionnaire version.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class ProfileAnswerDraft(models.Model):
    """A proposed value that the user has not confirmed yet.

    A draft has exactly one source. Drafts from a conversation are deleted with it
    (CASCADE), while confirmed answers are untouched. Drafts are never exposed through
    the profile contract and never drive access decisions.
    """

    class Source(models.TextChoices):
        CONVERSATION = 'conversation', 'Onboarding conversation'
        LEGACY_PROFILE = 'legacy_profile', 'Earlier profile data'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile_answer_drafts'
    )
    field_id = models.CharField(max_length=64)
    value = models.JSONField()
    unit = models.CharField(max_length=24, blank=True)
    question_version = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=20, choices=Source.choices)
    source_conversation = models.ForeignKey(
        'mentor.Conversation', null=True, blank=True, on_delete=models.CASCADE,
        related_name='profile_drafts',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['field_id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'field_id'], name='onboarding_one_draft_per_field'),
            models.CheckConstraint(
                condition=(
                    Q(source='conversation', source_conversation__isnull=False)
                    | (~Q(source='conversation') & Q(source_conversation__isnull=True))
                ),
                name='onboarding_draft_source_matches_conversation',
            ),
        ]

    def __str__(self):
        return f'draft {self.field_id} ({self.source})'

    def clean(self):
        super().clean()
        if self.field_id == ELIGIBILITY_FIELD:
            raise ValidationError({'field_id': 'Adult eligibility must be confirmed explicitly, never drafted.'})
        _validate_typed_value(self)
        if self.source_conversation_id and self.source_conversation.user_id != self.user_id:
            raise ValidationError({'source_conversation': 'The conversation belongs to a different user.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
