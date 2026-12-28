from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from mentor.models import Conversation
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft

from .helpers import make_user


def answer(user, **overrides):
    values = dict(
        user=user, field_id='food.budget', status='confirmed', value='moderate',
        source='form', question_version=1, confirmed_at=timezone.now(),
    )
    values.update(overrides)
    return ProfileAnswer(**values)


class AnswerConstraintTests(TestCase):
    """The database itself refuses states the service would never create."""

    def setUp(self):
        self.user = make_user()

    def bulk(self, *rows):
        with transaction.atomic():
            ProfileAnswer.objects.bulk_create(rows)  # bypasses save(), so only the DB can object

    def test_a_confirmed_answer_must_have_a_value(self):
        with self.assertRaises(IntegrityError):
            self.bulk(answer(self.user, value=None))

    def test_only_confirmed_answers_may_carry_a_value(self):
        for status in ('unknown', 'skipped', 'declined'):
            with self.subTest(status), self.assertRaises(IntegrityError):
                self.bulk(answer(self.user, status=status, confirmed_at=None))

    def test_confirmed_at_is_set_exactly_when_confirmed(self):
        with self.assertRaises(IntegrityError):
            self.bulk(answer(self.user, confirmed_at=None))
        with self.assertRaises(IntegrityError):
            self.bulk(answer(self.user, status='skipped', value=None))

    def test_an_empty_list_is_a_value_distinct_from_no_value(self):
        ProfileAnswer.objects.create(
            user=self.user, field_id='food.allergies', status='confirmed', value=[],
            unit='', source='form', question_version=1, confirmed_at=timezone.now(),
        )
        row = ProfileAnswer.objects.get(field_id='food.allergies')
        self.assertEqual(row.value, [])
        self.assertIsNotNone(row.value)

    def test_one_answer_per_user_and_question(self):
        answer(self.user).save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            answer(self.user, value='tight').save()
        answer(make_user()).save()  # a different user may answer the same question

    def test_false_and_zero_are_real_values(self):
        ProfileAnswer.objects.create(
            user=self.user, field_id='eligibility.adult_confirmed', status='confirmed', value=False,
            source='form', question_version=1, confirmed_at=timezone.now(),
        )
        ProfileAnswer.objects.create(
            user=self.user, field_id='activity.rest_days_per_week', status='confirmed', value=0,
            unit='days_per_week', source='form', question_version=1, confirmed_at=timezone.now(),
        )
        self.assertEqual(ProfileAnswer.objects.filter(status='confirmed').count(), 2)


class AnswerValidationTests(TestCase):
    """save() validates against the catalog so admin/shell writes cannot store junk either."""

    def setUp(self):
        self.user = make_user()

    def test_rejects_values_the_question_does_not_allow(self):
        with self.assertRaises(ValidationError):
            answer(self.user, value='lavish').save()

    def test_rejects_values_that_are_not_in_canonical_form(self):
        with self.assertRaises(ValidationError):
            answer(self.user, field_id='food.allergies', value=['Peanuts'], unit='').save()

    def test_rejects_the_wrong_unit(self):
        with self.assertRaises(ValidationError):
            answer(self.user, field_id='body.height_cm', value=170.0, unit='in').save()

    def test_rejects_unknown_questions_and_versions(self):
        with self.assertRaises(ValidationError):
            answer(self.user, field_id='nope.nope').save()
        with self.assertRaises(ValidationError):
            answer(self.user, question_version=99).save()
        with self.assertRaises(ValidationError):
            answer(self.user, status='skipped', value=None, confirmed_at=None, field_id='nope.nope').save()

    def test_a_confirmed_answer_without_value_and_a_valueless_status_with_value_are_rejected(self):
        with self.assertRaises(ValidationError):
            answer(self.user, value=None).save()
        with self.assertRaises(ValidationError):
            answer(self.user, status='skipped', confirmed_at=None).save()

    def test_a_valid_answer_saves(self):
        answer(self.user).save()
        self.assertEqual(ProfileAnswer.objects.get().value, 'moderate')


class DraftTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.other = make_user()

    def draft(self, **overrides):
        values = dict(
            user=self.user, field_id='food.budget', value='tight', question_version=1,
            source='legacy_profile',
        )
        values.update(overrides)
        return ProfileAnswerDraft(**values)

    def test_a_conversation_draft_needs_a_conversation_and_others_must_not_have_one(self):
        conversation = Conversation.objects.create(user=self.user, purpose='onboarding')
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProfileAnswerDraft.objects.bulk_create([self.draft(source='conversation')])
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProfileAnswerDraft.objects.bulk_create([self.draft(source_conversation=conversation)])
        self.draft(source='conversation', source_conversation=conversation).save()

    def test_a_draft_cannot_cite_someone_elses_conversation(self):
        foreign = Conversation.objects.create(user=self.other, purpose='onboarding')
        with self.assertRaises(ValidationError):
            self.draft(source='conversation', source_conversation=foreign).save()

    def test_adult_eligibility_can_never_be_a_draft(self):
        with self.assertRaises(ValidationError):
            self.draft(field_id='eligibility.adult_confirmed', value=True).save()

    def test_draft_values_are_validated_like_answers(self):
        with self.assertRaises(ValidationError):
            self.draft(value='lavish').save()

    def test_one_draft_per_user_and_question(self):
        self.draft().save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.draft(value='flexible').save()

    def test_deleting_the_conversation_deletes_only_its_drafts(self):
        conversation = Conversation.objects.create(user=self.user, purpose='onboarding')
        self.draft(source='conversation', source_conversation=conversation).save()
        self.draft(field_id='food.cooking_time', value='under_15_min').save()
        conversation.delete()
        self.assertEqual(
            list(ProfileAnswerDraft.objects.values_list('field_id', flat=True)), ['food.cooking_time'],
        )


class SessionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.other = make_user()

    def test_one_session_per_user_and_version(self):
        OnboardingSession.objects.create(user=self.user, questionnaire_version=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OnboardingSession.objects.create(user=self.user, questionnaire_version=1)
        OnboardingSession.objects.create(user=self.user, questionnaire_version=2)
        OnboardingSession.objects.create(user=self.other, questionnaire_version=1)

    def test_completion_fields_must_agree_with_status(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            OnboardingSession.objects.bulk_create([
                OnboardingSession(user=self.user, questionnaire_version=1, status='completed'),
            ])
        with self.assertRaises(IntegrityError), transaction.atomic():
            OnboardingSession.objects.bulk_create([
                OnboardingSession(
                    user=self.user, questionnaire_version=1, status='completed',
                    completed_at=timezone.now(),  # but no review digest
                ),
            ])
        with self.assertRaises(IntegrityError), transaction.atomic():
            OnboardingSession.objects.bulk_create([
                OnboardingSession(
                    user=self.user, questionnaire_version=1, completed_at=timezone.now(),
                ),
            ])

    def test_the_conversation_must_belong_to_the_user_and_be_an_onboarding_chat(self):
        foreign = Conversation.objects.create(user=self.other, purpose='onboarding')
        general = Conversation.objects.create(user=self.user, purpose='general')
        for conversation in (foreign, general):
            with self.subTest(conversation=conversation.pk), self.assertRaises(ValidationError):
                OnboardingSession.objects.create(
                    user=self.user, questionnaire_version=1, conversation=conversation,
                )

    def test_a_conversation_can_back_only_one_session(self):
        conversation = Conversation.objects.create(user=self.user, purpose='onboarding')
        OnboardingSession.objects.create(
            user=self.user, questionnaire_version=1, conversation=conversation,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            OnboardingSession.objects.create(
                user=self.user, questionnaire_version=2, conversation=conversation,
            )

    def test_deleting_the_conversation_detaches_it_without_completing_anything(self):
        conversation = Conversation.objects.create(user=self.user, purpose='onboarding')
        session = OnboardingSession.objects.create(
            user=self.user, questionnaire_version=1, conversation=conversation,
        )
        conversation.delete()
        session.refresh_from_db()
        self.assertIsNone(session.conversation_id)
        self.assertEqual(session.status, 'in_progress')
        self.assertIsNone(session.completed_at)
