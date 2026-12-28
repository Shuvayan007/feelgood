from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from mentor.models import Conversation, Message
from onboarding.catalog import get_catalog
from onboarding.errors import (
    CompletionBlocked, NotAllowed, ReviewMismatch, ReviewRequired, StateConflict, ValidationFailed,
)
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft
from onboarding.services import ProfileService, is_onboarded

from .helpers import (
    REQUIRED_ANSWERS, adult, answer_required, make_user, onboard, resolve_optional, switch_to_v2,
    v2_where_incompatible,
)


def onboarding_chat(user, *, active=True):
    # Only one onboarding chat per user may be live (is_active) at a time.
    return Conversation.objects.create(user=user, purpose='onboarding', is_active=active)


class DraftLifecycleTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)
        self.chat = onboarding_chat(self.user)

    def test_a_suggestion_is_not_an_answer(self):
        draft = self.service.propose_draft('communication.preferred_name', 'Asha', conversation=self.chat)
        self.assertEqual((draft.value, draft.source, draft.source_conversation_id),
                         ('Asha', 'conversation', self.chat.pk))
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.preferred_name').exists())
        self.assertEqual(UserProfile.objects.get(user=self.user).display_name, '')
        state = self.service.state()
        self.assertEqual(state['pending_drafts'], 1)
        unresolved = {i for b in state['blockers'] for i in b['field_ids']}
        self.assertIn('communication.preferred_name', unresolved)

    def test_proposing_what_is_already_confirmed_adds_nothing(self):
        self.service.propose_draft('communication.preferred_name', 'Asha', conversation=self.chat)
        self.service.answer('communication.preferred_name', 'Asha')
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        self.assertIsNone(
            self.service.propose_draft('communication.preferred_name', 'Asha', conversation=self.chat))

    def test_a_different_suggestion_is_a_pending_correction_that_leaves_the_answer_alone(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.service.propose_draft('communication.preferred_name', 'Asha R', conversation=self.chat)
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.preferred_name').value, 'Asha')
        self.assertEqual(ProfileAnswerDraft.objects.get().value, 'Asha R')

    def test_a_repeated_suggestion_keeps_its_first_source_and_a_changed_one_replaces_it(self):
        other_chat = onboarding_chat(self.user, active=False)
        first = self.service.propose_draft('food.budget', 'tight', conversation=self.chat)
        repeat = self.service.propose_draft('food.budget', 'tight', conversation=other_chat)
        self.assertEqual((repeat.pk, repeat.source_conversation_id), (first.pk, self.chat.pk))
        changed = self.service.propose_draft('food.budget', 'moderate', conversation=other_chat)
        self.assertEqual((changed.value, changed.source_conversation_id), ('moderate', other_chat.pk))
        self.assertEqual(ProfileAnswerDraft.objects.filter(field_id='food.budget').count(), 1)

    def test_confirming_promotes_a_suggestion_with_its_provenance_and_syncs_the_mirror(self):
        self.service.propose_draft('communication.preferred_name', 'Asha', conversation=self.chat)
        row = self.service.confirm_draft('communication.preferred_name')
        self.assertEqual((row.status, row.value, row.source), ('confirmed', 'Asha', 'chat'))
        self.assertIsNotNone(row.confirmed_at)
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        self.assertEqual(UserProfile.objects.get(user=self.user).display_name, 'Asha')

    def test_confirming_a_legacy_suggestion_keeps_the_legacy_provenance(self):
        self.service.propose_draft('body.age_range', '25-34', source='legacy_profile')
        row = self.service.confirm_draft('body.age_range')
        self.assertEqual((row.source, row.value), ('legacy_profile', '25-34'))
        self.assertEqual(UserProfile.objects.get(user=self.user).age_range, '25-34')

    def test_confirming_needs_something_to_confirm_and_discarding_is_idempotent(self):
        with self.assertRaises(StateConflict):
            self.service.confirm_draft('food.budget')
        self.service.propose_draft('food.budget', 'tight', conversation=self.chat)
        self.assertTrue(self.service.discard_draft('food.budget'))
        self.assertFalse(self.service.discard_draft('food.budget'))

    def test_any_direct_resolution_discards_the_suggestion(self):
        actions = {
            'answer': lambda: self.service.answer('food.budget', 'flexible'),
            'skip': lambda: self.service.skip('food.budget'),
            'decline': lambda: self.service.decline('food.budget'),
            'clear': lambda: self.service.clear('food.budget'),
        }
        for name, action in actions.items():
            with self.subTest(name):
                self.service.clear('food.budget')  # start each case from an unanswered question
                self.service.propose_draft('food.budget', 'tight', conversation=self.chat)
                self.assertTrue(ProfileAnswerDraft.objects.filter(field_id='food.budget').exists())
                action()
                self.assertFalse(ProfileAnswerDraft.objects.filter(field_id='food.budget').exists())

    def test_suggestions_are_validated_like_answers(self):
        with self.assertRaises(ValidationFailed):
            self.service.propose_draft('food.budget', 'lavish', conversation=self.chat)
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_suggestions_must_come_from_the_users_own_conversation(self):
        foreign = onboarding_chat(make_user())
        with self.assertRaises(NotAllowed):
            self.service.propose_draft('food.budget', 'tight', conversation=foreign)
        with self.assertRaises(NotAllowed):
            self.service.propose_draft('food.budget', 'tight')
        with self.assertRaises(NotAllowed):
            self.service.propose_draft('food.budget', 'tight', source='legacy_profile', conversation=self.chat)
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_pending_suggestions_take_part_in_cross_field_checks(self):
        self.service.propose_draft('activity.preferred_activities', ['yoga'], conversation=self.chat)
        with self.assertRaises(ValidationFailed) as caught:
            self.service.propose_draft('activity.disliked_activities', ['yoga'], conversation=self.chat)
        self.assertEqual(caught.exception.extra['reason'], 'conflict')

    def test_a_suggestion_that_became_invalid_cannot_be_confirmed(self):
        self.service.propose_draft('food.budget', 'tight', conversation=self.chat)
        ProfileAnswerDraft.objects.update(value='lavish')  # bypasses validation on purpose
        with self.assertRaises(ValidationFailed):
            self.service.confirm_draft('food.budget')
        self.assertTrue(ProfileAnswerDraft.objects.exists())
        self.assertFalse(ProfileAnswer.objects.filter(field_id='food.budget').exists())


class ConversationDeletionTests(TestCase):
    """Deleting the onboarding chat drops unconfirmed drafts sourced only from it."""

    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)
        self.chat = onboarding_chat(self.user)
        self.service.attach_conversation(self.chat)

    def test_only_drafts_sourced_from_the_deleted_chat_are_cleared(self):
        s = self.service
        s.answer('communication.preferred_name', 'Asha')
        s.propose_draft('food.budget', 'tight', conversation=self.chat)
        s.propose_draft('food.cooking_time', 'under_15_min', source='legacy_profile')
        other = Conversation.objects.create(user=self.user, purpose='general')
        s.propose_draft('food.access', ['supermarket'], conversation=other)

        self.chat.delete()

        self.assertEqual(
            sorted(ProfileAnswerDraft.objects.values_list('field_id', flat=True)),
            ['food.access', 'food.cooking_time'],
        )
        self.assertEqual(
            sorted(ProfileAnswer.objects.filter(user=self.user, status='confirmed')
                   .values_list('field_id', flat=True)),
            ['communication.preferred_name', 'eligibility.adult_confirmed'],
        )

    def test_progress_is_detached_not_completed(self):
        self.chat.delete()
        session = OnboardingSession.objects.get(user=self.user)
        self.assertIsNone(session.conversation_id)
        self.assertEqual(session.status, 'in_progress')
        self.assertIsNone(session.completed_at)
        self.assertFalse(is_onboarded(self.user))
        self.assertFalse(ProfileService(self.user).state()['complete'])

    def test_confirmed_values_survive_even_when_a_suggestion_disagreed(self):
        self.service.answer('food.budget', 'tight')
        self.service.propose_draft('food.budget', 'flexible', conversation=self.chat)
        self.chat.delete()
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').value, 'tight')
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_a_completed_users_answers_and_completion_survive_deleting_their_chat(self):
        user = make_user()
        service = onboard(user)
        chat = onboarding_chat(user)
        service.attach_conversation(chat)
        before = ProfileAnswer.objects.filter(user=user).count()
        chat.delete()
        self.assertTrue(is_onboarded(user))
        self.assertEqual(ProfileAnswer.objects.filter(user=user).count(), before)

    def test_the_next_entry_attaches_a_new_chat_and_resumes_at_unresolved_questions(self):
        self.chat.delete()
        new_chat = onboarding_chat(self.user)
        session = self.service.attach_conversation(new_chat)
        self.assertEqual(session.conversation_id, new_chat.pk)
        resume = self.service.state()['resume']
        self.assertEqual((resume['next_action'], resume['field_id']), ('answer', 'communication.preferred_name'))

    def test_the_onboarding_endpoint_deletes_the_live_chat_and_its_suggestions_and_keeps_progress(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.service.propose_draft('food.budget', 'tight', conversation=self.chat)
        Message.objects.create(conversation=self.chat, role='user', content='hi')
        url = reverse('api_onboarding_conversation')

        self.client.force_login(self.user)
        self.assertEqual(self.client.delete(url).status_code, 204)

        self.assertFalse(Conversation.objects.filter(pk=self.chat.pk).exists())
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        self.assertFalse(Message.objects.exists())
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.preferred_name').value, 'Asha')
        self.assertEqual(ProfileAnswer.objects.get(field_id='eligibility.adult_confirmed').value, True)
        self.assertEqual(self.client.delete(url).status_code, 204, 'deleting again is harmless')

    def test_the_general_delete_endpoint_is_owner_only_once_onboarded(self):
        owner = make_user()
        onboard(owner)
        chat = onboarding_chat(owner, active=False)
        url = reverse('api_conversation_delete', args=[chat.pk])

        stranger = make_user()
        onboard(stranger)
        self.client.force_login(stranger)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertTrue(Conversation.objects.filter(pk=chat.pk).exists())

        self.client.force_login(owner)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(Conversation.objects.filter(pk=chat.pk).exists())


class AttachConversationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = ProfileService(self.user)

    def test_attaching_an_own_onboarding_chat_works_before_age_is_confirmed_and_is_idempotent(self):
        chat = onboarding_chat(self.user)
        self.assertEqual(self.service.attach_conversation(chat).conversation_id, chat.pk)
        self.assertEqual(self.service.attach_conversation(chat).conversation_id, chat.pk)
        self.assertEqual(OnboardingSession.objects.filter(user=self.user).count(), 1)

    def test_only_the_owners_onboarding_chats_can_be_attached(self):
        with self.assertRaises(NotAllowed):
            self.service.attach_conversation(onboarding_chat(make_user()))
        with self.assertRaises(NotAllowed):
            self.service.attach_conversation(Conversation.objects.create(user=self.user, purpose='general'))
        self.assertFalse(OnboardingSession.objects.filter(conversation__isnull=False).exists())

    def test_a_second_live_chat_cannot_replace_the_first_but_a_closed_one_can_be_replaced(self):
        first = onboarding_chat(self.user)
        self.service.attach_conversation(first)
        with self.assertRaises(StateConflict):
            self.service.attach_conversation(onboarding_chat(self.user, active=False))
        # Once the first chat is closed (finished), the next one takes its place.
        Conversation.objects.filter(pk=first.pk).update(is_active=False)
        second = onboarding_chat(self.user)
        self.assertEqual(self.service.attach_conversation(second).conversation_id, second.pk)

    def test_start_is_idempotent(self):
        first, second = self.service.start(), self.service.start()
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(OnboardingSession.objects.count(), 1)

    def test_a_live_chat_carries_over_when_the_questionnaire_is_upgraded(self):
        adult(self.user)
        chat = onboarding_chat(self.user)
        self.service.attach_conversation(chat)            # in progress on version 1
        switch_to_v2(self)
        upgraded = ProfileService(self.user)
        self.assertEqual(upgraded.attach_conversation(chat).conversation_id, chat.pk)
        held = dict(OnboardingSession.objects.filter(user=self.user)
                    .values_list('questionnaire_version', 'conversation_id'))
        self.assertEqual(held, {1: None, 2: chat.pk}, 'the one live chat now belongs to the current version')

    def test_finishing_the_new_version_closes_whichever_onboarding_chat_is_still_live(self):
        adult(self.user)
        chat = onboarding_chat(self.user)
        self.service.attach_conversation(chat)            # still attached to version 1's session
        switch_to_v2(self)
        upgraded = ProfileService(self.user)
        answer_required(upgraded)
        resolve_optional(upgraded)
        upgraded.complete(upgraded.review()['review_digest'])
        self.assertTrue(is_onboarded(self.user))
        self.assertFalse(Conversation.objects.get(pk=chat.pk).is_active)


class ReviewAndCompletionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)
        self.catalog = get_catalog()

    def items(self, review):
        return {i['field_id']: i for i in review['items']}

    def test_the_review_lists_every_question_in_order_with_status_value_and_suggestion(self):
        answer_required(self.service)
        self.service.propose_draft('food.budget', 'tight', source='legacy_profile')
        review = self.service.review()
        self.assertEqual([i['field_id'] for i in review['items']], [f.id for f in self.catalog.fields])
        items = self.items(review)
        self.assertEqual((items['food.dietary_pattern']['status'], items['food.dietary_pattern']['value']),
                         ('confirmed', 'vegetarian'))
        self.assertEqual(items['food.budget']['status'], 'unknown')
        self.assertEqual(items['food.budget']['draft'],
                         {'value': 'tight', 'unit': None, 'source': 'legacy_profile'})
        self.assertEqual(items['body.height_cm']['unit'], 'cm')

    def test_the_digest_is_stable_and_tracks_content(self):
        first = self.service.review()['review_digest']
        self.assertEqual(first, self.service.review()['review_digest'])
        self.service.answer('food.budget', 'tight')
        changed = self.service.review()['review_digest']
        self.assertNotEqual(first, changed)
        self.service.answer('food.budget', 'tight')  # same content again, new timestamp
        self.assertEqual(changed, self.service.review()['review_digest'])
        self.service.propose_draft('food.cooking_time', 'under_15_min', source='legacy_profile')
        self.assertNotEqual(changed, self.service.review()['review_digest'])

    def test_identical_answers_from_different_users_have_different_digests(self):
        a, b = adult(make_user()), adult(make_user())
        self.assertNotEqual(a.review()['review_digest'], b.review()['review_digest'])

    def test_confirmation_needs_a_digest_and_the_digest_must_be_current(self):
        answer_required(self.service)
        resolve_optional(self.service)
        for missing in (None, ''):
            with self.assertRaises(ReviewRequired):
                self.service.complete(missing)
        with self.assertRaises(ReviewMismatch) as caught:
            self.service.complete('0' * 64)
        self.assertEqual(caught.exception.http_status, 409)
        stale = self.service.review()['review_digest']
        self.service.answer('habits.sleep_quality', 'good')  # the user changed their mind
        with self.assertRaises(ReviewMismatch):
            self.service.complete(stale)
        self.assertEqual(OnboardingSession.objects.get().status, 'in_progress')
        self.service.complete(self.service.review()['review_digest'])

    def test_a_digest_cannot_be_borrowed_from_another_user(self):
        other_user = make_user()
        other = adult(other_user)
        for service in (self.service, other):
            answer_required(service)
            resolve_optional(service)
        with self.assertRaises(ReviewMismatch):
            other.complete(self.service.review()['review_digest'])
        self.assertFalse(is_onboarded(other_user))

    def test_unresolved_questions_block_confirmation_even_with_the_right_digest(self):
        answer_required(self.service)
        review = self.service.review()
        self.assertFalse(review['ready_to_confirm'])
        with self.assertRaises(CompletionBlocked) as caught:
            self.service.complete(review['review_digest'])
        blockers = {b['code']: b['field_ids'] for b in caught.exception.extra['blockers']}
        self.assertEqual(list(blockers), ['optional_unresolved'])
        self.assertEqual(caught.exception.http_status, 409)
        session = OnboardingSession.objects.get(user=self.user)
        self.assertEqual((session.status, session.completed_at), ('in_progress', None))

    def test_blockers_name_required_and_optional_questions_but_never_volunteered_ones(self):
        blockers = {b['code']: b['field_ids'] for b in self.service.state()['blockers']}
        self.assertEqual(set(blockers['required_unanswered']), set(REQUIRED_ANSWERS))
        every = set(blockers['optional_unresolved']) | set(blockers['required_unanswered'])
        self.assertNotIn('activity.mobility_limitations', every)
        self.assertNotIn('health.pregnancy_considerations', every)
        self.assertNotIn('eligibility.adult_confirmed', every)

    def test_confirming_the_review_promotes_suggestions_atomically_and_completes(self):
        for field_id, value in REQUIRED_ANSWERS.items():
            if field_id != 'food.dietary_pattern':
                self.service.answer(field_id, value)
        self.service.propose_draft('food.dietary_pattern', 'vegan', source='legacy_profile')
        resolve_optional(self.service)
        review = self.service.review()
        self.assertTrue(review['ready_to_confirm'], 'a pending suggestion counts once it is confirmed')

        session = self.service.complete(review['review_digest'])

        row = ProfileAnswer.objects.get(field_id='food.dietary_pattern')
        self.assertEqual((row.status, row.value, row.source), ('confirmed', 'vegan', 'legacy_profile'))
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        self.assertEqual(session.status, 'completed')
        self.assertEqual(session.review_digest, review['review_digest'])
        self.assertIsNotNone(session.completed_at)
        self.assertEqual((session.current_section, session.current_field_id), ('', ''))
        self.assertTrue(is_onboarded(self.user))
        state = self.service.state()
        self.assertEqual((state['status'], state['resume']['next_action']), ('completed', 'completed'))

    def test_an_invalid_suggestion_blocks_completion_and_rolls_everything_back(self):
        for field_id, value in REQUIRED_ANSWERS.items():
            if field_id != 'food.dietary_pattern':
                self.service.answer(field_id, value)
        resolve_optional(self.service)
        # Suggestions arrive after the sections were resolved. They only get through here
        # because replace_resolved says the user is knowingly answering those questions again.
        self.service.propose_draft(
            'food.budget', 'tight', source='legacy_profile', replace_resolved=True)        # valid
        self.service.propose_draft(
            'food.dietary_pattern', 'vegan', source='legacy_profile', replace_resolved=True)
        ProfileAnswerDraft.objects.filter(field_id='food.dietary_pattern').update(value='lavish')
        digest = self.service.review()['review_digest']

        with self.assertRaises(CompletionBlocked) as caught:
            self.service.complete(digest)

        self.assertEqual(caught.exception.extra['blockers'][0]['code'], 'invalid_suggestion')
        self.assertEqual(caught.exception.extra['blockers'][0]['field_ids'], ['food.dietary_pattern'])
        self.assertEqual(ProfileAnswerDraft.objects.count(), 2, 'nothing was promoted')
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').status, 'skipped')
        self.assertFalse(is_onboarded(self.user))

    def test_completing_twice_changes_nothing(self):
        answer_required(self.service)
        resolve_optional(self.service)
        digest = self.service.review()['review_digest']
        first = self.service.complete(digest)
        second = self.service.complete(digest)
        self.assertEqual((first.pk, first.completed_at), (second.pk, second.completed_at))

    def test_unknown_is_never_silently_turned_into_no(self):
        user = make_user()
        service = onboard(user)
        allergies = ProfileAnswer.objects.get(user=user, field_id='food.allergies')
        self.assertEqual((allergies.status, allergies.value), ('skipped', None))
        self.assertEqual(
            set(ProfileAnswer.objects.filter(user=user, field_id__startswith='health.')
                .values_list('status', flat=True)),
            {'declined'},
        )
        self.assertTrue(service.is_onboarded())

    def test_later_edits_keep_a_completed_user_onboarded_but_required_answers_stay_required(self):
        user = make_user()
        service = onboard(user)
        service.answer('habits.sleep_quality', 'good')
        service.clear('habits.sleep_quality')
        service.answer('activity.current_level', 'very_active')
        self.assertTrue(is_onboarded(user))
        with self.assertRaises(NotAllowed):
            service.clear('activity.current_level')
        self.assertTrue(is_onboarded(user))


class CompletionTamperingTests(TestCase):
    def test_a_stored_completed_session_alone_unlocks_nothing(self):
        user = make_user()
        adult(user)  # creates the in-progress session
        OnboardingSession.objects.filter(user=user).update(
            status='completed', completed_at=timezone.now(), review_digest='f' * 64,
        )
        self.assertEqual(OnboardingSession.objects.get(user=user).status, 'completed')
        self.assertFalse(is_onboarded(user), 'the required answers are missing')

    def test_removing_eligibility_revokes_access_whatever_the_session_says(self):
        user = make_user()
        onboard(user)
        ProfileAnswer.objects.filter(user=user, field_id='eligibility.adult_confirmed').delete()
        self.assertFalse(is_onboarded(user))

    def test_a_missing_required_answer_revokes_access(self):
        user = make_user()
        onboard(user)
        ProfileAnswer.objects.filter(user=user, field_id='food.dietary_pattern').delete()
        self.assertFalse(is_onboarded(user))

    def test_the_legacy_completion_flag_never_grants_access(self):
        user = make_user()
        UserProfile.objects.update_or_create(user=user, defaults={'legacy_onboarding_completed': True})
        self.assertFalse(is_onboarded(user))
        self.assertEqual(ProfileService(user).state()['status'], 'not_started')
        adult(user)
        self.assertFalse(is_onboarded(user))

    def test_the_legacy_flag_is_not_an_editable_field(self):
        self.assertFalse(UserProfile._meta.get_field('legacy_onboarding_completed').editable)


class VersionUpgradeTests(TestCase):
    """A new questionnaire version keeps confirmed answers but must be completed again."""

    def switch_to_v2(self):
        switch_to_v2(self)

    def test_confirmed_values_survive_but_access_has_to_be_earned_again(self):
        user = make_user()
        onboard(user)
        before = {
            a.field_id: (a.status, a.value, a.question_version)
            for a in ProfileAnswer.objects.filter(user=user)
        }
        self.switch_to_v2()

        service = ProfileService(user)
        self.assertEqual(service.catalog.version, 2)
        self.assertFalse(service.is_onboarded(), 'every account must complete the current questionnaire')
        after = {
            a.field_id: (a.status, a.value, a.question_version)
            for a in ProfileAnswer.objects.filter(user=user)
        }
        self.assertEqual(after, before, 'nothing was discarded or rewritten')

        blockers = {b['code']: b['field_ids'] for b in service.state()['blockers']}
        self.assertEqual(blockers['needs_reconfirmation'], ['activity.current_level'])
        self.assertEqual(blockers['optional_unresolved'], ['habits.hydration'])
        self.assertNotIn('required_unanswered', blockers)

        item = {i['field_id']: i for i in service.review()['items']}['activity.current_level']
        self.assertEqual((item['status'], item['value'], item['previous_value']),
                         ('needs_review', None, 'lightly_active'))

        service.answer('activity.current_level', 'lightly_active')
        service.skip('habits.hydration')
        service.complete(service.review()['review_digest'])

        self.assertTrue(service.is_onboarded())
        versions = dict(ProfileAnswer.objects.filter(user=user, field_id__in=(
            'activity.current_level', 'communication.timezone')).values_list('field_id', 'question_version'))
        self.assertEqual(versions, {'activity.current_level': 2, 'communication.timezone': 1})
        self.assertEqual(
            list(OnboardingSession.objects.filter(user=user).values_list('questionnaire_version', 'status')),
            [(2, 'completed'), (1, 'completed')],
        )

    def test_an_outdated_answer_is_unresolved_for_section_actions_too(self):
        user = make_user()
        onboard(user)
        self.switch_to_v2()
        service = ProfileService(user)
        self.assertEqual(service.skip_section('habits_barriers'), ['habits.hydration'])


class ProgressAndResumeTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = ProfileService(self.user)
        self.catalog = get_catalog()

    def test_progress_counts_resolved_questions_and_required_answers(self):
        blocking = sum(1 for f in self.catalog.fields if f.blocks_completion)
        self.assertEqual(self.service.state()['progress'],
                         {'resolved': 0, 'total': blocking, 'percent': 0,
                          'required_confirmed': 0, 'required_total': 6})
        self.service.answer('eligibility.adult_confirmed', True)
        progress = self.service.state()['progress']
        self.assertEqual((progress['resolved'], progress['required_confirmed']), (1, 1))

    def test_resume_follows_catalog_order_and_skips_what_is_resolved(self):
        adult(self.user)
        self.assertEqual(self.service.state()['resume']['field_id'], 'communication.preferred_name')
        self.service.skip('communication.preferred_name')
        self.assertEqual(self.service.state()['resume']['field_id'], 'communication.timezone')
        self.service.answer('food.dietary_pattern', 'vegan')  # answering out of order is fine
        self.assertEqual(self.service.state()['resume']['field_id'], 'communication.timezone')

    def test_the_resume_point_can_be_moved_and_is_persisted(self):
        adult(self.user)
        self.service.set_position('food.budget')
        session = OnboardingSession.objects.get(user=self.user)
        self.assertEqual((session.current_section, session.current_field_id), ('food', 'food.budget'))
        self.assertEqual(self.service.state()['resume']['field_id'], 'food.budget')
        self.service.skip('food.budget')
        self.assertEqual(self.service.state()['resume']['field_id'], 'communication.preferred_name')
        self.assertEqual(OnboardingSession.objects.get(user=self.user).current_field_id,
                         'communication.preferred_name')

    def test_section_status_moves_from_not_started_to_resolved(self):
        adult(self.user)
        sections = {s['id']: s for s in self.service.state()['sections']}
        self.assertEqual(sections['about_you']['status'], 'in_progress')
        self.assertEqual(sections['goals']['status'], 'not_started')
        self.service.answer('goals.focus_areas', ['get_stronger'])
        self.service.skip_section('goals')
        sections = {s['id']: s for s in self.service.state()['sections']}
        self.assertEqual(sections['goals']['status'], 'resolved')
        self.assertEqual(sections['goals']['required_confirmed'], 1)
        self.assertTrue(sections['health_safety']['has_sensitive_questions'])
        self.assertTrue(sections['health_safety']['can_skip_rest'])

    def test_when_everything_is_resolved_the_next_step_is_the_review(self):
        adult(self.user)
        answer_required(self.service)
        resolve_optional(self.service)
        resume = self.service.state()['resume']
        self.assertEqual((resume['next_action'], resume['field_id']), ('review', None))


class CompletionCannotBeReplayedTests(TestCase):
    """Completion rests on the answers that were reviewed; when they go, so does completion."""

    def test_confirming_adulthood_again_after_the_under_18_purge_means_a_fresh_review(self):
        user = make_user()
        service = onboard(user)
        service.answer('eligibility.adult_confirmed', False)
        session = OnboardingSession.objects.get(user=user)
        self.assertEqual((session.status, session.completed_at, session.review_digest), ('in_progress', None, ''))

        service.answer('eligibility.adult_confirmed', True)
        answer_required(service)
        self.assertFalse(is_onboarded(user), 'five required answers are not a reviewed questionnaire')
        self.assertEqual({b['code'] for b in service.state()['blockers']}, {'optional_unresolved'})

        resolve_optional(service)
        service.complete(service.review()['review_digest'])
        self.assertTrue(is_onboarded(user))

    def test_deleting_a_required_answer_in_the_admin_reopens_onboarding(self):
        user = make_user()
        service = onboard(user)
        ProfileAnswer.objects.get(user=user, field_id='communication.timezone').delete()
        self.assertEqual(OnboardingSession.objects.get(user=user).status, 'in_progress')
        service.answer('communication.timezone', 'Asia/Kolkata')
        self.assertFalse(is_onboarded(user), 'completion has to be earned again through the review')
        service.complete(service.review()['review_digest'])
        self.assertTrue(is_onboarded(user))

    def test_deleting_an_optional_answer_does_not_throw_the_user_back(self):
        user = make_user()
        onboard(user)
        ProfileAnswer.objects.get(user=user, field_id='food.budget').delete()
        self.assertTrue(is_onboarded(user))

    def test_a_queryset_delete_does_the_same(self):
        user = make_user()
        onboard(user)
        ProfileAnswer.objects.filter(user=user, field_id__startswith='goals.').delete()
        self.assertFalse(is_onboarded(user))


class ErasureAlsoClearsTheLegacyColumnTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)

    def profile(self):
        return UserProfile.objects.get(user=self.user)

    def test_deleting_an_answer_resets_the_column_the_mentor_reads(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.service.answer('body.age_range', '25-34')
        self.service.answer('schedule.weekly_hours_budget', 12)
        ProfileAnswer.objects.get(user=self.user, field_id='communication.preferred_name').delete()
        ProfileAnswer.objects.filter(user=self.user, field_id__in=['body.age_range', 'schedule.weekly_hours_budget']).delete()
        profile = self.profile()
        self.assertEqual((profile.display_name, profile.age_range, profile.available_hours_per_week), ('', '', None))

    def test_answers_that_are_not_mirrored_leave_the_columns_alone(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.service.answer('food.budget', 'tight')
        ProfileAnswer.objects.get(user=self.user, field_id='food.budget').delete()
        self.assertEqual(self.profile().display_name, 'Asha')

    def test_deleting_the_account_still_works(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.user.delete()
        self.assertFalse(ProfileAnswer.objects.exists())

    def test_clearing_a_value_that_exists_only_in_the_legacy_column_removes_it(self):
        UserProfile.objects.filter(user=self.user).update(display_name='Sam', age_range='25-34')
        ProfileService.propose_draft(self.service, 'communication.preferred_name', 'Sam', source='legacy_profile')
        self.assertIsNone(self.service.clear('communication.preferred_name'))
        self.assertEqual(self.profile().display_name, '')
        self.assertFalse(ProfileAnswerDraft.objects.filter(field_id='communication.preferred_name').exists())

        results = self.service.apply_profile_edit({'age_range': ''})
        self.assertEqual(results, {'age_range': 'cleared'})
        self.assertEqual(self.profile().age_range, '')


class SectionActionsKeepValuesTests(TestCase):
    def test_skipping_a_section_never_replaces_a_value_that_needs_reconfirming(self):
        user = make_user()
        service = onboard(user)
        service.answer('food.allergies', ['peanuts'])
        switch_to_v2(self, v2_where_incompatible('food.allergies'))
        service = ProfileService(user)
        self.assertEqual(service.resolution(service.catalog.field('food.allergies'),
                                            ProfileAnswer.objects.get(field_id='food.allergies')), 'needs_review')

        affected = service.skip_section('food')
        self.assertNotIn('food.allergies', affected)
        kept = ProfileAnswer.objects.get(user=user, field_id='food.allergies')
        self.assertEqual((kept.status, kept.value), ('confirmed', ['peanuts']))

        with self.assertRaises(StateConflict):
            service.skip('food.allergies')
        service.decline('food.allergies')           # the explicit way to remove it
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.allergies').status, 'declined')

    def test_an_outdated_skip_can_be_skipped_again(self):
        user = make_user()
        service = onboard(user)                      # food.allergies was skipped under v1
        switch_to_v2(self, v2_where_incompatible('food.allergies'))
        service = ProfileService(user)
        self.assertIn('food.allergies', service.skip_section('food'))


class ExplicitChoicesOutrankSuggestionsTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)
        self.chat = onboarding_chat(self.user)

    def test_a_suggestion_cannot_override_a_decline_or_a_skip(self):
        self.service.decline('food.allergies')
        self.service.skip('food.budget')
        for field_id, value in (('food.allergies', ['peanuts']), ('food.budget', 'tight')):
            with self.subTest(field=field_id), self.assertRaises(StateConflict):
                self.service.propose_draft(field_id, value, conversation=self.chat)
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        for field_id, expected in (('food.allergies', 'declined'), ('food.budget', 'skipped')):
            self.assertEqual(ProfileAnswer.objects.get(field_id=field_id).status, expected)

    def test_the_user_can_knowingly_answer_again(self):
        self.service.decline('food.allergies')
        draft = self.service.propose_draft(
            'food.allergies', ['peanuts'], conversation=self.chat, replace_resolved=True,
        )
        self.assertEqual(draft.value, ['peanuts'])


class MalformedCallsNeverCrashTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)

    def test_a_unit_that_is_not_text_is_a_validation_error(self):
        for unit in (['cm'], {'cm': 1}, 5):
            with self.subTest(unit=unit), self.assertRaises(ValidationFailed) as caught:
                self.service.answer('body.height_cm', 170, unit=unit)
            self.assertEqual(caught.exception.extra['reason'], 'unit')

    def test_a_review_digest_that_is_not_ascii_is_a_mismatch_not_a_crash(self):
        service = ProfileService(self.user)
        answer_required(service)
        resolve_optional(service)
        for digest in ('é' * 64, '\u202e' * 3, 'ä'):
            with self.subTest(digest=digest), self.assertRaises(ReviewMismatch):
                service.complete(digest)
        self.assertFalse(is_onboarded(self.user))

    def test_huge_goal_ids_are_a_validation_error(self):
        with self.assertRaises(ValidationFailed) as caught:
            self.service.answer('goals.linked_goal_ids', [2 ** 63])
        self.assertEqual(caught.exception.extra['reason'], 'goal_not_found')
