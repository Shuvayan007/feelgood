"""The canonical profile service: the only code that writes questionnaire answers.

Invariants it maintains
-----------------------
* ``ProfileAnswer`` is the single canonical record per (user, question). A value exists
  only when its status is ``confirmed``; ``unknown`` / ``skipped`` / ``declined`` carry none.
* Drafts are proposals. They never count as confirmed, never appear in the profile
  contract and only become canonical through an explicit confirmation or review.
* Nothing but the adult-eligibility answer can be recorded until the user has explicitly
  confirmed they are 18+. Declaring "under 18" erases every other answer.
* Completion is never set by a caller. ``complete`` checks the live answers against the
  current questionnaire version and requires the digest of the review the user confirmed,
  and ``is_onboarded`` re-derives access from the answers every time.
* The legacy ``UserProfile`` columns are mirrors written here, in the same transaction.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import catalog as catalog_registry
from .catalog.schema import ELIGIBILITY_FIELD, PROJECTION_ATTRS, Catalog, Field
from .catalog.types import ValueInvalid
from .errors import (
    CompletionBlocked, EligibilityRequired, Ineligible, NotAllowed, OnboardingError,
    ProfileEditRejected, ReviewMismatch, ReviewRequired, StateConflict, ValidationFailed,
)
from .lookups import clean_context, linkable_goals
from .messages import ELIGIBILITY_MESSAGES
from .models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft

logger = logging.getLogger(__name__)

Source = ProfileAnswer.Source
DraftSource = ProfileAnswerDraft.Source

UNKNOWN = ProfileAnswer.Status.UNKNOWN.value
SKIPPED = ProfileAnswer.Status.SKIPPED.value
DECLINED = ProfileAnswer.Status.DECLINED.value
CONFIRMED = ProfileAnswer.Status.CONFIRMED.value
# An answer recorded under an earlier, incompatible version of the question. It is kept
# for the user to review but is not treated as confirmed.
NEEDS_REVIEW = 'needs_review'

ADULT = 'adult_confirmed'
UNDERAGE = 'underage'
ELIGIBILITY_UNKNOWN = 'unknown'

MIRROR_DEFAULTS = {
    'display_name': '', 'age_range': '', 'timezone': 'UTC', 'schedule_type': '',
    'available_hours_per_week': None,
}
_DRAFT_TO_ANSWER_SOURCE = {
    DraftSource.CONVERSATION.value: Source.CHAT,
    DraftSource.LEGACY_PROFILE.value: Source.LEGACY_PROFILE,
}


def _now():
    return timezone.now()


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _is_resolved(field: Field, status: str) -> bool:
    if field.is_required:
        return status == CONFIRMED
    return status in (CONFIRMED, SKIPPED, DECLINED)


@dataclass(frozen=True)
class Snapshot:
    """One consistent read of everything the service needs to describe a user."""

    catalog: Catalog
    answers: dict
    drafts: dict
    session: OnboardingSession | None
    eligibility: str
    onboarded: bool


class ProfileService:
    def __init__(self, user):
        self.user = user
        self.catalog = catalog_registry.get_catalog()

    # ── reading ─────────────────────────────────────────────────

    def resolution(self, field: Field, answer: ProfileAnswer | None) -> str:
        """Effective status of an answer under the current questionnaire version."""
        if answer is None:
            return UNKNOWN
        if answer.question_version < field.compatible_since:
            return NEEDS_REVIEW
        return answer.status

    def snapshot(self) -> Snapshot:
        answers = {a.field_id: a for a in ProfileAnswer.objects.filter(user=self.user)}
        drafts = {d.field_id: d for d in ProfileAnswerDraft.objects.filter(user=self.user)}
        session = OnboardingSession.objects.filter(
            user=self.user, questionnaire_version=self.catalog.version
        ).first()
        eligibility = self._eligibility(answers)
        onboarded = bool(
            session is not None
            and session.status == OnboardingSession.Status.COMPLETED
            and eligibility == ADULT
            and all(
                self.resolution(f, answers.get(f.id)) == CONFIRMED
                for f in self.catalog.required_fields
            )
        )
        return Snapshot(self.catalog, answers, drafts, session, eligibility, onboarded)

    def is_onboarded(self) -> bool:
        """Access check, re-derived from the answers: a stored flag alone never unlocks.

        Runs on every request, so it reads only what the decision needs: whether a session
        for the current version was completed, and the required answers.
        """
        completed = OnboardingSession.objects.filter(
            user=self.user, questionnaire_version=self.catalog.version,
            status=OnboardingSession.Status.COMPLETED,
        ).exists()
        if not completed:
            return False
        required = [f.id for f in self.catalog.required_fields]
        answers = {
            a.field_id: a
            for a in ProfileAnswer.objects.filter(user=self.user, field_id__in=required)
        }
        return self._onboarded(answers)

    def eligibility(self) -> str:
        return self._eligibility(self._answers())

    def state(self) -> dict[str, Any]:
        snap = self.snapshot()
        sections = self._section_progress(snap)
        blocking = [f for f in self.catalog.fields if f.blocks_completion]
        resolved = sum(1 for f in blocking if self._field_resolved(f, snap.answers))
        required = self.catalog.required_fields
        required_confirmed = sum(
            1 for f in required if self.resolution(f, snap.answers.get(f.id)) == CONFIRMED
        )
        return {
            'questionnaire_version': self.catalog.version,
            'status': snapshot_status(snap),
            'complete': snap.onboarded,
            'eligibility': self._eligibility_payload(snap.eligibility),
            'progress': {
                'resolved': resolved,
                'total': len(blocking),
                'percent': int(100 * resolved / len(blocking)) if blocking else 100,
                'required_confirmed': required_confirmed,
                'required_total': len(required),
            },
            'sections': sections,
            'resume': self._resume(snap),
            'pending_drafts': len(snap.drafts),
            'blockers': self._blockers(snap.answers, snap.drafts, assume_drafts_confirmed=False),
            'session': None if snap.session is None else {
                'id': snap.session.pk,
                'conversation_id': snap.session.conversation_id,
                'started_at': snap.session.started_at,
                'completed_at': snap.session.completed_at,
            },
        }

    def review(self) -> dict[str, Any]:
        """Everything the user is asked to confirm, plus the digest that binds the confirmation."""
        snap = self.snapshot()
        self._require_adult_state(snap.eligibility)
        items = self._review_items(snap.answers, snap.drafts)
        blockers = self._blockers(snap.answers, snap.drafts, assume_drafts_confirmed=True)
        return {
            'questionnaire_version': self.catalog.version,
            'eligibility': self._eligibility_payload(snap.eligibility),
            'sections': [
                {'id': s.id, 'title': s.title, 'order': i + 1}
                for i, s in enumerate(self.catalog.sections)
            ],
            'items': items,
            'blockers': blockers,
            'ready_to_confirm': not blockers,
            'review_digest': self._digest(items),
        }

    def existing_goal_candidates(self) -> list[dict[str, Any]]:
        """Goals the profile could link to instead of creating duplicates."""
        return [
            {
                'id': goal.pk, 'title': goal.title, 'category': goal.category,
                'status': goal.status, 'target_date': goal.target_date,
            }
            for goal in linkable_goals(self.user.pk).order_by('-updated_at')
        ]

    # ── writing answers ─────────────────────────────────────────

    def start(self) -> OnboardingSession:
        with self._write():
            return self._session()

    def answer(self, field_id: str, value: Any, *, unit: str | None = None,
               source: str = Source.FORM) -> ProfileAnswer:
        """Record a confirmed value. The value is validated and stored in the canonical unit."""
        field = self.catalog.field(field_id)
        source = Source(source)
        with self._write() as profile:
            answers = self._answers()
            self._require_adult(field, answers)
            cleaned, canonical_unit = self._clean(
                field, value, unit, values=self._confirmed_values(answers)
            )
            if field.id == ELIGIBILITY_FIELD and cleaned is False:
                return self._record_underage(profile, answers, source)
            row = self._store(field, CONFIRMED, cleaned, canonical_unit, source)
            self._drop_draft(field.id)
            self._mirror(profile, field, cleaned)
            self._after_change()
        return row

    def skip(self, field_id: str, *, source: str = Source.FORM) -> ProfileAnswer:
        """"Not now". Refused for an answered question: clear it first if that is the intent."""
        return self._resolve_without_value(field_id, SKIPPED, Source(source))

    def decline(self, field_id: str, *, source: str = Source.FORM) -> ProfileAnswer:
        """"I would rather not say". Removes any value and any suggestion for the question."""
        return self._resolve_without_value(field_id, DECLINED, Source(source))

    def clear(self, field_id: str, *, source: str = Source.FORM) -> ProfileAnswer | None:
        """Delete the user's value so the question is unanswered (``unknown``) again."""
        field = self.catalog.field(field_id)
        self._require_optional(field)
        source = Source(source)
        with self._write() as profile:
            answers = self._answers()
            self._require_adult(field, answers)
            existing = answers.get(field.id)
            had_draft = self._drop_draft(field.id)
            if existing is None:
                # An account that predates the questionnaire can hold a value only in the
                # legacy profile column, with no answer row. Clearing removes that too.
                self._mirror(profile, field, None)
                if had_draft:
                    self._after_change()
                return None
            row = self._store(field, UNKNOWN, None, '', source)
            self._mirror(profile, field, None)
            self._after_change()
        return row

    def skip_section(self, section_id: str, *, source: str = Source.FORM) -> list[str]:
        return self._resolve_section(section_id, SKIPPED, Source(source))

    def decline_section(self, section_id: str, *, source: str = Source.FORM) -> list[str]:
        return self._resolve_section(section_id, DECLINED, Source(source))

    def set_position(self, field_id: str | None) -> OnboardingSession:
        """Choose which question the conversation is on (resume / go back). ``None`` clears
        it, which means "the next unanswered question, or the review if there is none"."""
        field = self.catalog.field(field_id) if field_id else None
        with self._write():
            answers = self._answers()
            if field is not None:
                self._require_adult(field, answers)
            session = self._session()
            session.current_field_id = field.id if field else ''
            session.current_section = field.section if field else ''
            session.save(update_fields=['current_field_id', 'current_section', 'updated_at'])
        return session

    def default_source(self) -> str:
        """Provenance for a structured edit: ``form`` while onboarding, ``profile_edit``
        once the user has finished and is changing something later."""
        return Source.PROFILE_EDIT if self.is_onboarded() else Source.FORM

    # ── drafts ──────────────────────────────────────────────────

    def propose_draft(self, field_id: str, value: Any, *, unit: str | None = None,
                      source: str = DraftSource.CONVERSATION,
                      conversation=None, replace_resolved: bool = False,
                      ) -> ProfileAnswerDraft | None:
        """Hold a proposed value until the user confirms it. Returns None if it adds nothing.

        A question the user skipped or declined is left alone (``StateConflict``): a passive
        suggestion never overrides an explicit choice. ``replace_resolved`` is for the one
        case where the user is knowingly answering that very question again.
        """
        field = self.catalog.field(field_id)
        if field.id == ELIGIBILITY_FIELD:
            raise NotAllowed(
                'Adult eligibility has to be confirmed explicitly by the user.', field_id=field.id
            )
        source = DraftSource(source)
        self._check_draft_source(source, conversation)
        with self._write():
            answers = self._answers()
            self._require_adult(field, answers)
            current = answers.get(field.id)
            if (
                not replace_resolved and current is not None
                and self.resolution(field, current) in (SKIPPED, DECLINED)
            ):
                raise StateConflict(
                    'You chose not to answer this question, so it was left as it is.',
                    field_id=field.id,
                )
            drafts = self._drafts()
            values = {
                **self._confirmed_values(answers),
                **{fid: d.value for fid, d in drafts.items() if fid != field.id},
            }
            cleaned, canonical_unit = self._clean(field, value, unit, values=values)
            if (
                current is not None
                and self.resolution(field, current) == CONFIRMED
                and current.value == cleaned
            ):
                self._drop_draft(field.id)
                return None
            existing = drafts.get(field.id)
            if existing is not None and existing.value == cleaned:
                return existing  # a repeat proposal keeps its original source
            draft, _ = ProfileAnswerDraft.objects.update_or_create(
                user=self.user, field_id=field.id,
                defaults={
                    'value': cleaned, 'unit': canonical_unit,
                    'question_version': self.catalog.version, 'source': source,
                    'source_conversation': conversation,
                },
            )
            self._after_change()
        return draft

    def confirm_draft(self, field_id: str) -> ProfileAnswer:
        field = self.catalog.field(field_id)
        with self._write() as profile:
            answers = self._answers()
            self._require_adult(field, answers)
            draft = ProfileAnswerDraft.objects.filter(user=self.user, field_id=field.id).first()
            if draft is None:
                raise StateConflict(
                    'There is no pending suggestion for this question.', field_id=field.id
                )
            row = self._promote(profile, field, draft, answers)
            self._after_change()
        return row

    def discard_draft(self, field_id: str) -> bool:
        field = self.catalog.field(field_id)
        with self._write():
            removed = self._drop_draft(field.id)
            if removed:
                self._after_change()
        return removed

    # ── completion ──────────────────────────────────────────────

    def complete(self, review_digest: str | None) -> OnboardingSession:
        """Finish onboarding. The digest proves the user confirmed exactly what is stored."""
        if not review_digest:
            raise ReviewRequired('Review your answers and confirm them to finish.')
        with self._write() as profile:
            session = self._session()
            answers = self._answers()
            drafts = self._drafts()
            self._require_adult_state(self._eligibility(answers))
            if (
                session.status == OnboardingSession.Status.COMPLETED
                and self._onboarded(answers)
            ):
                return session  # already finished; nothing to redo
            expected = self._digest(self._review_items(answers, drafts))
            if not hmac.compare_digest(expected.encode(), str(review_digest).encode()):
                raise ReviewMismatch(
                    'Your answers changed since you reviewed them. Please review them again.'
                )
            invalid = []
            for field_id, draft in drafts.items():
                field = self.catalog.get(field_id)
                try:
                    if field is None:
                        raise ValidationFailed('Unknown question.', field_id=field_id)
                    self._promote(profile, field, draft, self._answers())
                except ValidationFailed:
                    invalid.append(field_id)
            if invalid:
                raise CompletionBlocked(
                    'Some suggested answers are no longer valid.',
                    blockers=[{
                        'code': 'invalid_suggestion', 'field_ids': invalid,
                        'message': 'Review these suggestions and correct them.',
                    }],
                )
            blockers = self._blockers(self._answers(), {}, assume_drafts_confirmed=False)
            if blockers:
                raise CompletionBlocked('Some questions still need attention.', blockers=blockers)
            session.status = OnboardingSession.Status.COMPLETED
            session.completed_at = _now()
            session.review_digest = expected
            session.current_section = ''
            session.current_field_id = ''
            session.save()
            # The onboarding chat is finished. Closing every live one (the database allows a
            # single live onboarding chat per user, and after a questionnaire upgrade it may
            # still be attached to an earlier version's session) frees that slot for the next
            # questionnaire version. update() leaves its place in the conversation history
            # untouched.
            from mentor.models import Conversation

            Conversation.objects.filter(
                user=self.user, purpose=Conversation.Purpose.ONBOARDING, is_active=True,
            ).update(is_active=False)
        logger.info(
            'onboarding.completed user=%s version=%s', self.user.pk, self.catalog.version
        )
        return session

    def attach_conversation(self, conversation) -> OnboardingSession:
        """Link the user's onboarding chat to their progress (owner- and purpose-checked)."""
        if conversation.user_id != self.user.pk:
            raise NotAllowed('This conversation cannot be used for onboarding.')
        if conversation.purpose != conversation.Purpose.ONBOARDING:
            raise NotAllowed('Only an onboarding conversation can be attached.')
        with self._write():
            session = self._session()
            if session.conversation_id == conversation.pk:
                return session
            # A closed conversation (is_active=False) no longer counts as "attached".
            if session.conversation_id is not None and session.conversation.is_active:
                raise StateConflict('An onboarding conversation is already attached.')
            # A person has one live onboarding chat. After a questionnaire upgrade it can
            # still belong to the previous version's session: it carries over to this one.
            OnboardingSession.objects.filter(user=self.user, conversation=conversation).exclude(
                pk=session.pk
            ).update(conversation=None)
            try:
                with transaction.atomic():
                    session.conversation = conversation
                    session.save(update_fields=['conversation', 'updated_at'])
            except IntegrityError:
                raise StateConflict('This conversation is already attached to onboarding.') from None
        return session

    # ── profile page / legacy API edits ─────────────────────────

    def apply_profile_edit(self, changes: dict[str, Any], *,
                           source: str = Source.PROFILE_EDIT) -> dict[str, str]:
        """Apply edits expressed as legacy profile attributes through the normal rules.

        A value equal to what the user is currently shown is a no-op, so saving a form
        never silently confirms values the user did not touch. Returns, per attribute,
        ``unchanged`` / ``updated`` / ``cleared``. All-or-nothing.
        """
        source = Source(source)
        by_attr = {f.projection: f for f in self.catalog.fields if f.projection}
        unmanaged = set(changes) - set(by_attr)
        if unmanaged:
            raise ValueError(f'Not questionnaire-managed attributes: {sorted(unmanaged)}')
        results = {attr: 'unchanged' for attr in changes}
        with transaction.atomic():
            profile = self._lock()
            answers = self._answers()
            plan = []
            for attr, raw in changes.items():
                field = by_attr[attr]
                answer = answers.get(field.id)
                current = (
                    answer.value if self.resolution(field, answer) == CONFIRMED
                    else getattr(profile, attr)
                )
                if not self._same_as_shown(field, raw, current):
                    plan.append((attr, field, raw))
            if plan:
                self._require_adult_state(self._eligibility(answers))
            errors = {}
            for attr, field, raw in plan:
                try:
                    if _is_blank(raw):
                        self.clear(field.id, source=source)
                        results[attr] = 'cleared'
                    else:
                        self.answer(field.id, raw, source=source)
                        results[attr] = 'updated'
                except OnboardingError as error:
                    errors[attr] = error.as_payload()
            if errors:
                raise ProfileEditRejected('Some profile fields could not be saved.', errors=errors)
        return results

    # ── internals: loading ──────────────────────────────────────

    def _answers(self) -> dict[str, ProfileAnswer]:
        return {a.field_id: a for a in ProfileAnswer.objects.filter(user=self.user)}

    def _drafts(self) -> dict[str, ProfileAnswerDraft]:
        return {d.field_id: d for d in ProfileAnswerDraft.objects.filter(user=self.user)}

    def _session(self) -> OnboardingSession:
        session, _ = OnboardingSession.objects.get_or_create(
            user=self.user, questionnaire_version=self.catalog.version
        )
        return session

    def _confirmed_values(self, answers) -> dict[str, Any]:
        values = {}
        for field_id, answer in answers.items():
            field = self.catalog.get(field_id)
            if field is not None and self.resolution(field, answer) == CONFIRMED:
                values[field_id] = answer.value
        return values

    def _onboarded(self, answers) -> bool:
        return self._eligibility(answers) == ADULT and all(
            self.resolution(f, answers.get(f.id)) == CONFIRMED for f in self.catalog.required_fields
        )

    @contextmanager
    def locked(self):
        """Hold this user's profile lock for the duration of the block (and run it in one
        transaction), so that concurrent onboarding requests are serialised."""
        with self._write() as profile:
            yield profile

    @contextmanager
    def _write(self):
        """Transaction with a per-user lock so concurrent writers cannot interleave."""
        from core.models import UserProfile

        with transaction.atomic():
            profile, _ = UserProfile.objects.get_or_create(user=self.user)
            yield UserProfile.objects.select_for_update().get(pk=profile.pk)

    def _lock(self):
        from core.models import UserProfile

        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        return UserProfile.objects.select_for_update().get(pk=profile.pk)

    # ── internals: eligibility ──────────────────────────────────

    def _eligibility(self, answers) -> str:
        field = self.catalog.eligibility_field
        answer = answers.get(field.id)
        if self.resolution(field, answer) != CONFIRMED:
            return ELIGIBILITY_UNKNOWN
        return ADULT if answer.value is True else UNDERAGE

    @staticmethod
    def _eligibility_payload(status: str) -> dict[str, Any]:
        return {'status': status, 'message': ELIGIBILITY_MESSAGES.get(status)}

    def _require_adult_state(self, status: str) -> None:
        if status == UNDERAGE:
            raise Ineligible(ELIGIBILITY_MESSAGES['underage'], eligibility=UNDERAGE)
        if status != ADULT:
            raise EligibilityRequired(ELIGIBILITY_MESSAGES['unknown'], eligibility=ELIGIBILITY_UNKNOWN)

    def _require_adult(self, field: Field, answers) -> None:
        if field.id != ELIGIBILITY_FIELD:
            self._require_adult_state(self._eligibility(answers))

    def _record_underage(self, profile, answers, source) -> ProfileAnswer:
        """Data minimisation: keep the declaration and nothing else the user told us."""
        from mentor.models import Conversation
        from wellness.services import forget_body_data

        ProfileAnswer.objects.filter(user=self.user).exclude(field_id=ELIGIBILITY_FIELD).delete()
        ProfileAnswerDraft.objects.filter(user=self.user).delete()
        # Suggested weeks were made from those answers, and what they logged is body data.
        forget_body_data(self.user)
        # The onboarding chat holds those same answers word for word, so it goes too. Other
        # conversations are not part of onboarding and are left alone.
        Conversation.objects.filter(
            user=self.user, purpose=Conversation.Purpose.ONBOARDING,
        ).delete()
        for attr in PROJECTION_ATTRS:
            setattr(profile, attr, MIRROR_DEFAULTS[attr])
        profile.profile_data = {}
        profile.save(update_fields=[*PROJECTION_ATTRS, 'profile_data', 'updated_at'])
        # Everything they told us is gone, so an earlier completion no longer stands: if
        # they later confirm they are an adult they go through the questionnaire again.
        reopen_sessions(self.user.pk)
        row = self._store(self.catalog.eligibility_field, CONFIRMED, False, '', source)
        self._after_change()
        return row

    # ── internals: validation ───────────────────────────────────

    def _clean(self, field: Field, raw: Any, unit: str | None, *, values: dict[str, Any]):
        if unit is not None and not isinstance(unit, str):
            raise ValidationFailed('The unit must be text.', field_id=field.id, reason='unit')
        try:
            cleaned = field.type.clean(raw, unit=unit or None, ctx=clean_context(self.user.pk))
        except ValueInvalid as error:
            raise ValidationFailed(error.message, field_id=field.id, reason=error.reason) from None
        self._check_relations(field, cleaned, values)
        return cleaned, field.unit or ''

    def _check_relations(self, field: Field, value: Any, values: dict[str, Any]) -> None:
        for other_id in field.disjoint_with:
            other = values.get(other_id)
            if other and set(value) & set(other):
                raise ValidationFailed(
                    f'This overlaps with your answer to "{self.catalog.field(other_id).question}". '
                    'Update that answer first.',
                    field_id=field.id, reason='conflict', conflicts_with=other_id,
                )
        for other_id in field.differs_from:
            if other_id in values and values[other_id] == value:
                raise ValidationFailed(
                    f'This cannot be the same as your answer to "{self.catalog.field(other_id).question}".',
                    field_id=field.id, reason='conflict', conflicts_with=other_id,
                )

    def _require_optional(self, field: Field) -> None:
        if not field.can_skip:
            raise NotAllowed(
                'This question is required, so it cannot be skipped, declined or cleared.',
                field_id=field.id,
            )

    def _check_draft_source(self, source, conversation) -> None:
        if source == DraftSource.CONVERSATION:
            if conversation is None or conversation.user_id != self.user.pk:
                raise NotAllowed('A suggestion must come from one of your own conversations.')
        elif conversation is not None:
            raise NotAllowed('Only conversation suggestions can reference a conversation.')

    def _same_as_shown(self, field: Field, raw: Any, current: Any) -> bool:
        """Whether a submitted value is what the user is already shown, compared in
        canonical form so an untouched legacy value ('asia/kolkata') is not "changed"."""
        if _is_blank(raw):
            return _is_blank(current)
        try:
            cleaned = field.type.clean(raw)
        except ValueInvalid:
            return False  # let answer() report what is wrong
        if isinstance(current, Decimal):
            current = float(current)
        if cleaned == current:
            return True
        try:
            return cleaned == field.type.clean(current)
        except (ValueInvalid, TypeError):
            return False

    # ── internals: persistence ──────────────────────────────────

    def _store(self, field: Field, status: str, value: Any, unit: str, source) -> ProfileAnswer:
        row, _ = ProfileAnswer.objects.update_or_create(
            user=self.user, field_id=field.id,
            defaults={
                'status': status, 'value': value, 'unit': unit, 'source': source,
                'question_version': self.catalog.version,
                'confirmed_at': _now() if status == CONFIRMED else None,
            },
        )
        return row

    def _drop_draft(self, field_id: str) -> bool:
        deleted, _ = ProfileAnswerDraft.objects.filter(user=self.user, field_id=field_id).delete()
        return bool(deleted)

    def _mirror(self, profile, field: Field, value: Any) -> None:
        attr = field.projection
        if attr is None:
            return
        if value is None:
            new = MIRROR_DEFAULTS[attr]
        elif attr == 'available_hours_per_week':
            new = Decimal(str(value))
        else:
            new = value
        setattr(profile, attr, new)
        profile.save(update_fields=[attr, 'updated_at'])

    def _promote(self, profile, field: Field, draft: ProfileAnswerDraft, answers) -> ProfileAnswer:
        values = self._confirmed_values(answers)
        cleaned, canonical_unit = self._clean(field, draft.value, draft.unit, values=values)
        row = self._store(
            field, CONFIRMED, cleaned, canonical_unit, _DRAFT_TO_ANSWER_SOURCE[draft.source]
        )
        draft.delete()
        self._mirror(profile, field, cleaned)
        return row

    def _resolve_without_value(self, field_id: str, status: str, source) -> ProfileAnswer:
        field = self.catalog.field(field_id)
        self._require_optional(field)
        with self._write() as profile:
            answers = self._answers()
            self._require_adult(field, answers)
            existing = answers.get(field.id)
            # A value the user gave (even under an earlier version of the question) is
            # never replaced by "not now"; declining is the explicit way to remove it.
            if status == SKIPPED and existing is not None and existing.status == CONFIRMED:
                raise StateConflict(
                    'This question already has an answer. Clear it first if you want to skip it.',
                    field_id=field.id,
                )
            row = self._store(field, status, None, '', source)
            self._drop_draft(field.id)
            if status == DECLINED:
                self._mirror(profile, field, None)
            self._after_change()
        return row

    def _resolve_section(self, section_id: str, status: str, source) -> list[str]:
        section = self.catalog.section(section_id)
        with self._write() as profile:
            answers = self._answers()
            self._require_adult_state(self._eligibility(answers))
            affected = []
            for field in self.catalog.fields_in(section.id):
                if not field.can_skip or not field.blocks_completion:
                    continue
                answer = answers.get(field.id)
                resolution = self.resolution(field, answer)
                # Never touch a value the user gave, even one that needs reconfirming after
                # a questionnaire upgrade: that is kept for them to review.
                holds_value = answer is not None and answer.status == CONFIRMED
                if resolution != UNKNOWN and not (resolution == NEEDS_REVIEW and not holds_value):
                    continue
                self._store(field, status, None, '', source)
                self._drop_draft(field.id)
                if status == DECLINED:
                    self._mirror(profile, field, None)
                affected.append(field.id)
            self._after_change()
        return affected

    def _after_change(self) -> None:
        """Keep the persisted resume pointer in step with the answers."""
        session = self._session()
        nxt = self._next_unresolved(
            self._answers(), drafts=self._drafts(), preferred=session.current_field_id,
        )
        session.current_field_id = nxt.id if nxt else ''
        session.current_section = nxt.section if nxt else ''
        session.save(update_fields=['current_field_id', 'current_section', 'updated_at'])

    # ── internals: progress, blockers, review ───────────────────

    def _field_resolved(self, field: Field, answers) -> bool:
        return _is_resolved(field, self.resolution(field, answers.get(field.id)))

    def _next_unresolved(self, answers, *, drafts=None, preferred: str = '') -> Field | None:
        """The next question that still needs an answer. A pending suggestion counts as
        addressed here (it only needs confirming, which happens at review)."""
        eligibility = self._eligibility(answers)
        if eligibility == UNDERAGE:
            return None
        if eligibility != ADULT:
            return self.catalog.eligibility_field
        drafts = drafts or {}

        def unresolved(field: Field) -> bool:
            return (
                field.blocks_completion and field.id not in drafts
                and not self._field_resolved(field, answers)
            )

        if preferred:
            field = self.catalog.get(preferred)
            if field is not None and unresolved(field):
                return field
        return next((f for f in self.catalog.fields if unresolved(f)), None)

    def _resume(self, snap: Snapshot) -> dict[str, Any]:
        if snap.eligibility == UNDERAGE:
            return {'next_action': 'ineligible', 'section': None, 'field_id': None, 'question': None}
        if snap.onboarded:
            return {'next_action': 'completed', 'section': None, 'field_id': None, 'question': None}
        preferred = snap.session.current_field_id if snap.session else ''
        field = self._next_unresolved(snap.answers, drafts=snap.drafts, preferred=preferred)
        if field is None:
            return {'next_action': 'review', 'section': None, 'field_id': None, 'question': None}
        action = 'confirm_eligibility' if field.id == ELIGIBILITY_FIELD else 'answer'
        return {
            'next_action': action, 'section': field.section, 'field_id': field.id,
            'question': field.question,
        }

    def _section_progress(self, snap: Snapshot) -> list[dict[str, Any]]:
        sections = []
        for index, section in enumerate(self.catalog.sections):
            fields = self.catalog.fields_in(section.id)
            blocking = [f for f in fields if f.blocks_completion]
            required = [f for f in fields if f.is_required]
            resolved = sum(1 for f in blocking if self._field_resolved(f, snap.answers))
            if snap.eligibility != ADULT or resolved == 0:
                status = 'not_started'
            elif resolved == len(blocking):
                status = 'resolved'
            else:
                status = 'in_progress'
            sections.append({
                'id': section.id, 'title': section.title, 'summary': section.summary,
                'order': index + 1, 'status': status, 'resolved': resolved,
                'total': len(blocking),
                'required_confirmed': sum(
                    1 for f in required
                    if self.resolution(f, snap.answers.get(f.id)) == CONFIRMED
                ),
                'required_total': len(required),
                'has_sensitive_questions': any(f.is_sensitive for f in fields),
                'can_skip_rest': any(f.can_skip and f.blocks_completion for f in fields),
            })
        return sections

    def _blockers(self, answers, drafts, *, assume_drafts_confirmed: bool) -> list[dict[str, Any]]:
        eligibility = self._eligibility(answers)
        if eligibility != ADULT:
            code = 'underage' if eligibility == UNDERAGE else 'eligibility_unknown'
            return [{
                'code': code, 'message': ELIGIBILITY_MESSAGES[eligibility],
                'field_ids': [ELIGIBILITY_FIELD],
            }]
        required, optional, outdated = [], [], []
        for field in self.catalog.fields:
            if not field.blocks_completion:
                continue
            status = self.resolution(field, answers.get(field.id))
            if assume_drafts_confirmed and field.id in drafts:
                status = CONFIRMED
            if _is_resolved(field, status):
                continue
            if status == NEEDS_REVIEW:
                outdated.append(field.id)
            elif field.is_required:
                required.append(field.id)
            else:
                optional.append(field.id)
        blockers = []
        if required:
            blockers.append({
                'code': 'required_unanswered', 'field_ids': required,
                'message': 'These required questions still need an answer.',
            })
        if optional:
            blockers.append({
                'code': 'optional_unresolved', 'field_ids': optional,
                'message': 'Answer, skip or decline these questions to finish.',
            })
        if outdated:
            blockers.append({
                'code': 'needs_reconfirmation', 'field_ids': outdated,
                'message': 'These were answered for an earlier version of the question. '
                           'Please confirm them again.',
            })
        return blockers

    def _review_items(self, answers, drafts) -> list[dict[str, Any]]:
        items = []
        for field in self.catalog.fields:
            answer = answers.get(field.id)
            draft = drafts.get(field.id)
            status = self.resolution(field, answer)
            items.append({
                'field_id': field.id,
                'section': field.section,
                'question': field.question,
                'requirement': field.requirement.value,
                'sensitivity': field.sensitivity.value,
                'unit': field.unit,
                'status': status,
                'value': answer.value if status == CONFIRMED else None,
                'previous_value': (
                    answer.value if status == NEEDS_REVIEW and answer.status == CONFIRMED else None
                ),
                'draft': None if draft is None else {
                    'value': draft.value, 'unit': draft.unit or None, 'source': draft.source,
                },
                'can_skip': field.can_skip,
                'can_decline': field.can_decline,
                'can_clear': field.can_clear,
            })
        return items

    def _digest(self, items) -> str:
        payload = [
            self.user.pk, self.catalog.version,
            [
                [i['field_id'], i['status'], i['value'], i['draft']['value'] if i['draft'] else None]
                for i in items
            ],
        ]
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(canonical.encode()).hexdigest()


# ── module-level helpers for gates, admin and views ─────────────


def snapshot_status(snap: Snapshot) -> str:
    """completed / in_progress / not_started. Drafts alone do not count as having started."""
    if snap.onboarded:
        return 'completed'
    if snap.session is not None or snap.answers:
        return 'in_progress'
    return 'not_started'


def is_onboarded(user) -> bool:
    return ProfileService(user).is_onboarded()


def onboarding_status(user) -> str:
    return snapshot_status(ProfileService(user).snapshot())


def reopen_sessions(user_id) -> int:
    """Make a user's completed sessions in-progress again. Used when what completion rested
    on is gone (the under-18 purge, or a required answer erased by staff)."""
    return OnboardingSession.objects.filter(
        user_id=user_id, status=OnboardingSession.Status.COMPLETED,
    ).update(
        status=OnboardingSession.Status.IN_PROGRESS, completed_at=None, review_digest='',
        updated_at=_now(),
    )
