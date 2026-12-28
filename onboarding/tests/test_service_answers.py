from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from core.models import UserProfile
from goals.models import Goal
from mentor.models import Conversation, Message
from onboarding.catalog import get_catalog
from onboarding.errors import (
    EligibilityRequired, Ineligible, NotAllowed, ProfileEditRejected, StateConflict, UnknownField,
    UnknownSection, ValidationFailed,
)
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft
from onboarding.services import ProfileService, is_onboarded

from .helpers import adult, answer_required, make_user, onboard, resolve_optional


def mirror(user):
    return UserProfile.objects.get(user=user)


class EligibilityGateTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = ProfileService(self.user)

    def test_nothing_else_can_be_recorded_before_adult_confirmation(self):
        s = self.service
        attempts = {
            'answer': lambda: s.answer('communication.timezone', 'Asia/Kolkata'),
            'skip': lambda: s.skip('communication.preferred_name'),
            'decline': lambda: s.decline('communication.preferred_name'),
            'clear': lambda: s.clear('communication.preferred_name'),
            'skip_section': lambda: s.skip_section('goals'),
            'decline_section': lambda: s.decline_section('goals'),
            'set_position': lambda: s.set_position('goals.focus_areas'),
            'propose_draft': lambda: s.propose_draft(
                'communication.preferred_name', 'Asha', source='legacy_profile'),
            'confirm_draft': lambda: s.confirm_draft('communication.preferred_name'),
            'review': lambda: s.review(),
            'complete': lambda: s.complete('0' * 64),
        }
        for name, attempt in attempts.items():
            with self.subTest(name), self.assertRaises(EligibilityRequired) as caught:
                attempt()
            self.assertEqual(caught.exception.http_status, 403)
            self.assertEqual(caught.exception.extra['eligibility'], 'unknown')
        self.assertFalse(ProfileAnswer.objects.exists())
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_the_state_points_at_the_eligibility_question_with_a_respectful_message(self):
        state = self.service.state()
        self.assertEqual(state['eligibility']['status'], 'unknown')
        self.assertIn('18', state['eligibility']['message'])
        self.assertEqual(state['resume']['next_action'], 'confirm_eligibility')
        self.assertEqual(state['resume']['field_id'], 'eligibility.adult_confirmed')
        self.assertEqual(state['blockers'][0]['code'], 'eligibility_unknown')
        self.assertTrue(all(s['status'] == 'not_started' for s in state['sections']))

    def test_eligibility_has_to_be_answered_explicitly(self):
        for call in (self.service.skip, self.service.decline, self.service.clear):
            with self.subTest(call.__name__), self.assertRaises(NotAllowed):
                call('eligibility.adult_confirmed')
        with self.assertRaises(NotAllowed):
            self.service.propose_draft('eligibility.adult_confirmed', True, source='legacy_profile')
        for not_a_boolean in ('yes', 1, None):
            with self.assertRaises(ValidationFailed):
                self.service.answer('eligibility.adult_confirmed', not_a_boolean)

    def test_confirming_adulthood_unlocks_the_questionnaire_and_is_recorded_with_provenance(self):
        row = self.service.answer('eligibility.adult_confirmed', True)
        self.assertEqual((row.status, row.value, row.source, row.question_version),
                         ('confirmed', True, 'form', 1))
        self.assertIsNotNone(row.confirmed_at)
        self.assertEqual(self.service.eligibility(), 'adult_confirmed')
        self.service.answer('communication.timezone', 'Asia/Kolkata')

    def test_an_age_range_never_stands_in_for_confirmation(self):
        UserProfile.objects.update_or_create(user=self.user, defaults={'age_range': '25-34'})
        self.assertEqual(ProfileService(self.user).eligibility(), 'unknown')


class UnderageTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)

    def test_declaring_under_18_erases_everything_else_and_blocks_further_writes(self):
        s = self.service
        s.answer('communication.preferred_name', 'Asha')
        s.answer('communication.timezone', 'Asia/Kolkata')
        s.answer('body.weight_kg', 70)
        s.propose_draft('food.budget', 'tight', source='legacy_profile')
        UserProfile.objects.filter(user=self.user).update(profile_data={'free': 'text'})

        s.answer('eligibility.adult_confirmed', False)

        self.assertEqual(
            list(ProfileAnswer.objects.filter(user=self.user).values_list('field_id', 'value')),
            [('eligibility.adult_confirmed', False)],
        )
        self.assertFalse(ProfileAnswerDraft.objects.filter(user=self.user).exists())
        profile = mirror(self.user)
        self.assertEqual(
            (profile.display_name, profile.timezone, profile.age_range, profile.profile_data),
            ('', 'UTC', '', {}),
        )
        with self.assertRaises(Ineligible) as caught:
            s.answer('communication.preferred_name', 'Asha')
        self.assertEqual(caught.exception.extra['eligibility'], 'underage')
        self.assertEqual(caught.exception.http_status, 403)
        state = s.state()
        self.assertEqual(state['eligibility']['status'], 'underage')
        self.assertEqual(state['resume']['next_action'], 'ineligible')
        self.assertEqual(state['blockers'][0]['code'], 'underage')
        self.assertIn('18', state['eligibility']['message'])

    def test_a_mistaken_answer_can_be_corrected_but_nothing_is_restored(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.service.answer('eligibility.adult_confirmed', False)
        self.service.answer('eligibility.adult_confirmed', True)
        self.assertEqual(self.service.eligibility(), 'adult_confirmed')
        self.assertEqual(ProfileAnswer.objects.filter(user=self.user).count(), 1)
        self.service.answer('communication.preferred_name', 'Asha')  # may start again

    def test_declaring_under_18_after_completion_revokes_access(self):
        user = make_user()
        service = onboard(user)
        self.assertTrue(is_onboarded(user))
        service.answer('eligibility.adult_confirmed', False)
        self.assertFalse(is_onboarded(user))
        service.answer('eligibility.adult_confirmed', True)
        self.assertFalse(is_onboarded(user), 'the required answers were erased and must be given again')

    def test_the_onboarding_chat_holds_the_same_answers_so_it_is_deleted_too(self):
        mine = [
            Conversation.objects.create(user=self.user, purpose='onboarding', is_active=active)
            for active in (True, False)
        ]
        for chat in mine:
            Message.objects.create(conversation=chat, role='user', content='Asha, allergic to peanuts')
        elsewhere = [
            Conversation.objects.create(user=self.user, purpose=purpose)
            for purpose in ('general', 'check_in', 'planning')
        ]
        other_user = make_user()
        theirs = Conversation.objects.create(user=other_user, purpose='onboarding')
        Message.objects.create(conversation=theirs, role='user', content='someone else')
        self.service.attach_conversation(mine[0])

        self.service.answer('eligibility.adult_confirmed', False)

        self.assertFalse(Conversation.objects.filter(pk__in=[c.pk for c in mine]).exists())
        self.assertFalse(Message.objects.filter(content__contains='peanuts').exists())
        self.assertEqual(
            set(Conversation.objects.filter(user=self.user).values_list('pk', flat=True)),
            {c.pk for c in elsewhere}, 'conversations that are not part of onboarding are left alone',
        )
        self.assertTrue(Conversation.objects.filter(pk=theirs.pk).exists(), 'and so is anyone else’s')
        self.assertTrue(Message.objects.filter(conversation=theirs).exists())
        session = OnboardingSession.objects.get(user=self.user)
        self.assertIsNone(session.conversation_id)

    def test_declaring_adulthood_again_does_not_touch_conversations(self):
        chat = Conversation.objects.create(user=self.user, purpose='onboarding')
        self.service.attach_conversation(chat)
        self.service.answer('eligibility.adult_confirmed', True)
        self.assertTrue(Conversation.objects.filter(pk=chat.pk).exists())


class AnswerSemanticsTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)

    def test_a_confirmed_answer_keeps_typed_value_unit_source_version_and_time(self):
        row = self.service.answer('body.height_cm', 70, unit='in', source='profile_edit')
        self.assertEqual((row.status, row.value, row.unit), ('confirmed', 177.8, 'cm'))
        self.assertEqual((row.source, row.question_version), ('profile_edit', 1))
        self.assertIsNotNone(row.confirmed_at)

    def test_values_are_normalised_before_they_are_stored(self):
        self.assertEqual(self.service.answer('communication.timezone', ' asia/kolkata ').value, 'Asia/Kolkata')
        self.assertEqual(
            self.service.answer('food.allergies', ['  Peanuts', 'peanuts', 'TREE nuts']).value,
            ['peanuts', 'tree nuts'],
        )
        self.assertEqual(self.service.answer('body.weight_kg', 180, unit='lb').value, 81.6)

    def test_none_is_a_confirmed_empty_value_and_differs_from_every_other_status(self):
        field = get_catalog().field('food.allergies')
        self.assertEqual(self.service.resolution(field, None), 'unknown')
        none = self.service.answer('food.allergies', [])
        skipped = self.service.skip('food.intolerances')
        declined = self.service.decline('food.cultural_preferences')
        self.assertEqual((none.status, none.value), ('confirmed', []))
        for row in (skipped, declined):
            self.assertIsNone(row.value)
            self.assertIsNone(row.confirmed_at)
        self.assertEqual({r.status for r in (none, skipped, declined)}, {'confirmed', 'skipped', 'declined'})

    def test_skipped_declined_and_cleared_answers_carry_no_value(self):
        self.service.answer('habits.sleep_quality', 'good')
        cleared = self.service.clear('habits.sleep_quality')
        self.assertEqual((cleared.status, cleared.value, cleared.confirmed_at), ('unknown', None, None))
        self.assertEqual(self.service.skip('habits.stress_level').value, None)
        self.assertEqual(self.service.decline('habits.readiness').value, None)

    def test_declining_removes_an_existing_value_and_its_mirror(self):
        self.service.answer('communication.preferred_name', 'Asha')
        self.assertEqual(mirror(self.user).display_name, 'Asha')
        row = self.service.decline('communication.preferred_name')
        self.assertEqual((row.status, row.value), ('declined', None))
        self.assertEqual(mirror(self.user).display_name, '')

    def test_skipping_never_touches_data_the_user_gave_before(self):
        UserProfile.objects.filter(user=self.user).update(display_name='Old name')
        self.service.skip('communication.preferred_name')
        self.assertEqual(mirror(self.user).display_name, 'Old name')

    def test_skipping_an_answered_question_is_refused_so_values_are_not_lost_by_accident(self):
        self.service.answer('habits.sleep_quality', 'good')
        with self.assertRaises(StateConflict) as caught:
            self.service.skip('habits.sleep_quality')
        self.assertEqual(caught.exception.http_status, 409)
        self.service.clear('habits.sleep_quality')
        self.service.skip('habits.sleep_quality')

    def test_clear_is_a_noop_when_there_is_nothing_to_clear(self):
        self.assertIsNone(self.service.clear('habits.sleep_quality'))
        self.assertFalse(ProfileAnswer.objects.filter(field_id='habits.sleep_quality').exists())

    def test_reconfirming_refreshes_the_confirmation_time(self):
        first, second = timezone.now(), timezone.now() + timezone.timedelta(days=30)
        with mock.patch('onboarding.services._now', return_value=first):
            self.service.answer('habits.sleep_quality', 'good')
        with mock.patch('onboarding.services._now', return_value=second):
            row = self.service.answer('habits.sleep_quality', 'good')
        self.assertEqual(row.confirmed_at, second)
        self.assertEqual(ProfileAnswer.objects.filter(field_id='habits.sleep_quality').count(), 1)

    def test_invalid_values_are_refused_and_never_echoed(self):
        with self.assertRaises(ValidationFailed) as caught:
            self.service.answer('food.allergies', ['<script>SECRET-marker'])
        payload = caught.exception.as_payload()
        self.assertNotIn('SECRET-marker', str(payload))
        self.assertEqual((payload['code'], payload['field_id'], payload['reason']),
                         ('invalid_value', 'food.allergies', 'characters'))
        self.assertFalse(ProfileAnswer.objects.filter(field_id='food.allergies').exists())

    def test_bounds_and_units_are_enforced_on_optional_measurements(self):
        with self.assertRaises(ValidationFailed) as caught:
            self.service.answer('body.weight_kg', 20)
        self.assertEqual(caught.exception.extra['reason'], 'range')
        with self.assertRaises(ValidationFailed):
            self.service.answer('body.height_cm', 170, unit='furlong')
        self.assertEqual(self.service.skip('body.weight_kg').status, 'skipped')  # never mandatory

    def test_unknown_questions_and_sections_are_not_found(self):
        with self.assertRaises(UnknownField):
            self.service.answer('nope.nope', 1)
        with self.assertRaises(UnknownSection):
            self.service.skip_section('nope')

    def test_the_source_must_be_a_known_one(self):
        with self.assertRaises(ValueError):
            self.service.answer('habits.sleep_quality', 'good', source='someone-else')

    def test_answers_are_isolated_per_user(self):
        other = adult(make_user())
        self.service.answer('habits.sleep_quality', 'good')
        other.answer('habits.sleep_quality', 'poor')
        self.assertEqual(ProfileAnswer.objects.get(user=self.user, field_id='habits.sleep_quality').value, 'good')

    def test_legacy_columns_mirror_confirmed_answers(self):
        s = self.service
        s.answer('communication.preferred_name', 'Asha')
        s.answer('communication.timezone', 'Asia/Kolkata')
        s.answer('body.age_range', '25-34')
        s.answer('schedule.work_pattern', 'shift')
        s.answer('schedule.weekly_hours_budget', 12.5)
        profile = mirror(self.user)
        self.assertEqual(
            (profile.display_name, profile.timezone, profile.age_range, profile.schedule_type,
             profile.available_hours_per_week),
            ('Asha', 'Asia/Kolkata', '25-34', 'shift', Decimal('12.5')),
        )
        s.clear('schedule.weekly_hours_budget')
        self.assertIsNone(mirror(self.user).available_hours_per_week)

    def test_repeating_an_answer_does_not_duplicate_rows(self):
        for _ in range(3):
            self.service.answer('habits.sleep_quality', 'good')
        self.assertEqual(ProfileAnswer.objects.filter(field_id='habits.sleep_quality').count(), 1)


class RequiredAndOptionalTests(TestCase):
    def setUp(self):
        self.service = adult(make_user())

    def test_required_questions_cannot_be_skipped_declined_or_cleared(self):
        for field in get_catalog().required_fields:
            for call in (self.service.skip, self.service.decline, self.service.clear):
                with self.subTest(field=field.id, call=call.__name__):
                    with self.assertRaises(NotAllowed) as caught:
                        call(field.id)
                    self.assertEqual(caught.exception.field_id, field.id)

    def test_a_required_answer_can_still_be_changed_to_another_valid_value(self):
        self.service.answer('activity.current_level', 'sedentary')
        row = self.service.answer('activity.current_level', 'very_active')
        self.assertEqual(row.value, 'very_active')

    def test_optional_and_volunteered_questions_can_be_skipped_and_declined(self):
        for field_id in ('communication.language', 'activity.mobility_limitations',
                         'health.pregnancy_considerations', 'health.injuries'):
            self.assertEqual(self.service.skip(field_id).status, 'skipped')
            self.assertEqual(self.service.decline(field_id).status, 'declined')

    def test_no_required_question_is_sensitive(self):
        self.assertFalse(any(f.is_sensitive for f in get_catalog().required_fields))


class RelationTests(TestCase):
    def setUp(self):
        self.service = adult(make_user())

    def test_a_preferred_activity_cannot_also_be_disliked_in_either_order(self):
        s = self.service
        s.answer('activity.preferred_activities', ['running', 'yoga'])
        with self.assertRaises(ValidationFailed) as caught:
            s.answer('activity.disliked_activities', ['running'])
        self.assertEqual(caught.exception.extra['reason'], 'conflict')
        self.assertEqual(caught.exception.extra['conflicts_with'], 'activity.preferred_activities')
        s.answer('activity.disliked_activities', ['swimming'])
        with self.assertRaises(ValidationFailed):
            s.answer('activity.preferred_activities', ['running', 'swimming'])

    def test_liked_and_disliked_foods_cannot_overlap(self):
        self.service.answer('food.liked_foods', ['paneer'])
        with self.assertRaises(ValidationFailed):
            self.service.answer('food.disliked_foods', ['Paneer'])

    def test_wake_and_bed_time_cannot_be_the_same(self):
        self.service.answer('schedule.wake_time', '06:30')
        with self.assertRaises(ValidationFailed):
            self.service.answer('schedule.bedtime', '06:30')
        self.service.answer('schedule.bedtime', '23:00')

    def test_a_skipped_or_declined_counterpart_does_not_constrain(self):
        self.service.decline('activity.preferred_activities')
        self.service.answer('activity.disliked_activities', ['running'])


class GoalLinkTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)

    def goal(self, user=None, **overrides):
        values = dict(user=user or self.user, title='Run 5k', category='fitness',
                      time_horizon='short', status='active')
        values.update(overrides)
        return Goal.objects.create(**values)

    def test_the_profile_links_existing_goals_instead_of_duplicating_them(self):
        fitness, lifestyle = self.goal(), self.goal(title='Sleep', category='lifestyle')
        row = self.service.answer('goals.linked_goal_ids', [fitness.pk, lifestyle.pk])
        self.assertEqual(row.value, [fitness.pk, lifestyle.pk])
        self.assertEqual(Goal.objects.count(), 2)

    def test_only_owned_active_wellness_goals_can_be_linked(self):
        foreign = self.goal(user=make_user())
        for goal_id in (
            foreign.pk,
            self.goal(category='career').pk,
            self.goal(status='abandoned').pk,
            self.goal(status='completed').pk,
            99999,
        ):
            with self.subTest(goal_id), self.assertRaises(ValidationFailed) as caught:
                self.service.answer('goals.linked_goal_ids', [goal_id])
            self.assertEqual(caught.exception.extra['reason'], 'goal_not_found')

    def test_a_foreign_goal_looks_exactly_like_a_missing_one(self):
        foreign = self.goal(user=make_user())
        messages = set()
        for goal_id in (foreign.pk, 99999):
            with self.assertRaises(ValidationFailed) as caught:
                self.service.answer('goals.linked_goal_ids', [goal_id])
            messages.add(caught.exception.message)
        self.assertEqual(len(messages), 1)

    def test_none_can_be_confirmed_without_any_goals(self):
        self.assertEqual(self.service.answer('goals.linked_goal_ids', []).value, [])

    def test_candidates_lists_only_the_users_linkable_goals(self):
        mine = self.goal()
        self.goal(category='career')
        self.goal(user=make_user())
        self.assertEqual([c['id'] for c in self.service.existing_goal_candidates()], [mine.pk])

    def test_completing_onboarding_never_creates_or_changes_goals(self):
        goal = self.goal()
        before = list(Goal.objects.values_list('pk', 'title', 'status', 'progress_pct'))
        user = self.user
        service = self.service
        answer_required(service)
        service.answer('goals.linked_goal_ids', [goal.pk])
        resolve_optional(service)
        service.complete(service.review()['review_digest'])
        self.assertTrue(is_onboarded(user))
        self.assertEqual(list(Goal.objects.values_list('pk', 'title', 'status', 'progress_pct')), before)


class SectionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)
        self.catalog = get_catalog()

    def optional_ids(self, section):
        return [f.id for f in self.catalog.fields_in(section) if f.can_skip and f.blocks_completion]

    def test_skipping_a_section_resolves_only_its_unresolved_optional_questions(self):
        self.service.answer('food.budget', 'moderate')
        affected = self.service.skip_section('food')
        expected = [i for i in self.optional_ids('food') if i != 'food.budget']
        self.assertEqual(affected, expected)
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').status, 'confirmed')
        self.assertFalse(ProfileAnswer.objects.filter(field_id='food.dietary_pattern').exists())
        self.assertEqual(self.service.skip_section('food'), [], 'already resolved: nothing left to do')

    def test_declining_the_health_section_declines_asked_questions_and_leaves_volunteered_alone(self):
        affected = self.service.decline_section('health_safety')
        self.assertEqual(set(affected), set(self.optional_ids('health_safety')))
        self.assertNotIn('health.pregnancy_considerations', affected)
        self.assertEqual(
            set(ProfileAnswer.objects.filter(field_id__in=affected).values_list('status', flat=True)),
            {'declined'},
        )

    def test_declining_a_section_clears_mirrors_but_not_required_answers(self):
        UserProfile.objects.filter(user=self.user).update(display_name='Old', age_range='25-34')
        self.service.answer('communication.timezone', 'Asia/Kolkata')
        self.service.decline_section('about_you')
        profile = mirror(self.user)
        self.assertEqual((profile.display_name, profile.age_range, profile.timezone),
                         ('', '', 'Asia/Kolkata'))
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.timezone').status, 'confirmed')

    def test_section_actions_discard_pending_suggestions(self):
        self.service.propose_draft('food.budget', 'tight', source='legacy_profile')
        self.service.skip_section('food')
        self.assertFalse(ProfileAnswerDraft.objects.exists())


class ProfileEditTests(TestCase):
    """The profile page and legacy API go through the same rules as everything else."""

    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)

    def test_saving_unchanged_values_is_a_noop(self):
        before = ProfileAnswer.objects.count()
        result = self.service.apply_profile_edit({
            'display_name': '', 'age_range': '', 'schedule_type': '', 'available_hours_per_week': None,
            'timezone': 'UTC',
        })
        self.assertEqual(set(result.values()), {'unchanged'})
        self.assertEqual(ProfileAnswer.objects.count(), before)

    def test_a_changed_value_becomes_a_confirmed_answer_with_edit_provenance(self):
        result = self.service.apply_profile_edit({'display_name': 'Asha'})
        self.assertEqual(result, {'display_name': 'updated'})
        row = ProfileAnswer.objects.get(field_id='communication.preferred_name')
        self.assertEqual((row.value, row.source, row.status), ('Asha', 'profile_edit', 'confirmed'))
        self.assertEqual(mirror(self.user).display_name, 'Asha')

    def test_posting_back_a_value_that_was_only_a_suggestion_does_not_confirm_it(self):
        UserProfile.objects.filter(user=self.user).update(display_name='Old name')
        self.service.propose_draft('communication.preferred_name', 'Old name', source='legacy_profile')
        result = self.service.apply_profile_edit({'display_name': 'Old name'})
        self.assertEqual(result, {'display_name': 'unchanged'})
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.preferred_name').exists())
        self.assertTrue(ProfileAnswerDraft.objects.filter(field_id='communication.preferred_name').exists())

    def test_changing_a_suggested_value_confirms_the_new_one_and_drops_the_suggestion(self):
        UserProfile.objects.filter(user=self.user).update(display_name='Old name')
        self.service.propose_draft('communication.preferred_name', 'Old name', source='legacy_profile')
        self.service.apply_profile_edit({'display_name': 'New name'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.preferred_name').value, 'New name')
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_blank_clears_an_optional_value_but_not_a_required_one(self):
        self.service.apply_profile_edit({'display_name': 'Asha'})
        self.assertEqual(self.service.apply_profile_edit({'display_name': ''}), {'display_name': 'cleared'})
        self.assertEqual(mirror(self.user).display_name, '')
        with self.assertRaises(ProfileEditRejected) as caught:
            self.service.apply_profile_edit({'timezone': ''})
        self.assertEqual(caught.exception.extra['errors']['timezone']['code'], 'not_allowed')

    def test_one_bad_field_rejects_the_whole_edit(self):
        with self.assertRaises(ProfileEditRejected) as caught:
            self.service.apply_profile_edit({'display_name': 'Asha', 'timezone': 'Mars/Base'})
        self.assertEqual(list(caught.exception.extra['errors']), ['timezone'])
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.preferred_name').exists())
        self.assertEqual(mirror(self.user).display_name, '')

    def test_decimal_hours_are_accepted(self):
        self.service.apply_profile_edit({'available_hours_per_week': Decimal('12.5')})
        self.assertEqual(ProfileAnswer.objects.get(field_id='schedule.weekly_hours_budget').value, 12.5)
        self.assertEqual(mirror(self.user).available_hours_per_week, Decimal('12.5'))

    def test_edits_are_refused_until_adulthood_is_confirmed(self):
        newcomer = ProfileService(make_user())
        with self.assertRaises(EligibilityRequired):
            newcomer.apply_profile_edit({'display_name': 'Asha'})
        self.assertEqual(newcomer.apply_profile_edit({'display_name': ''}), {'display_name': 'unchanged'})

    def test_only_questionnaire_managed_attributes_are_accepted(self):
        with self.assertRaises(ValueError):
            self.service.apply_profile_edit({'profile_data': {'x': 1}})

    def test_editing_after_completion_keeps_the_user_onboarded(self):
        user = make_user()
        service = onboard(user)
        service.apply_profile_edit({'display_name': 'Asha', 'timezone': 'Europe/London'})
        self.assertTrue(is_onboarded(user))
        self.assertEqual(ProfileAnswer.objects.get(user=user, field_id='communication.timezone').source,
                         'profile_edit')

    def test_a_legacy_value_that_is_valid_but_not_canonical_is_not_confirmed_by_an_untouched_save(self):
        UserProfile.objects.filter(user=self.user).update(
            display_name='Asha   Rao', timezone='asia/kolkata', age_range='25-34',
        )
        result = self.service.apply_profile_edit({
            'display_name': 'Asha   Rao', 'timezone': 'asia/kolkata', 'age_range': '25-34',
        })
        self.assertEqual(set(result.values()), {'unchanged'})
        self.assertEqual(
            list(ProfileAnswer.objects.filter(user=self.user).values_list('field_id', flat=True)),
            ['eligibility.adult_confirmed'],
        )
        # The same text written differently by the user is still a change.
        self.assertEqual(self.service.apply_profile_edit({'timezone': 'Europe/London'}), {'timezone': 'updated'})

    def test_zero_hours_is_a_real_value_that_an_unrelated_edit_must_not_wipe(self):
        self.service.apply_profile_edit({'available_hours_per_week': 0})
        self.assertEqual(ProfileAnswer.objects.get(field_id='schedule.weekly_hours_budget').value, 0.0)
        # What the page posts back for an untouched zero (the view turns the text into a number).
        result = self.service.apply_profile_edit({'available_hours_per_week': 0.0, 'display_name': 'Asha'})
        self.assertEqual(result, {'available_hours_per_week': 'unchanged', 'display_name': 'updated'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='schedule.weekly_hours_budget').status, 'confirmed')
