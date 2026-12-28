import json
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from goals.models import Goal
from onboarding.catalog import get_catalog
from onboarding.contract import CONTRACT_NAME, CONTRACT_VERSION, build_profile_contract
from onboarding.models import ProfileAnswer
from .helpers import adult, make_user, onboard, resolve_optional, switch_to_v2, answer_required

SAFETY_NONE_ANSWERS = (
    'food.allergies', 'food.intolerances', 'health.injuries', 'health.conditions',
    'health.medication_categories', 'health.clinician_activity_advice',
    'health.clinician_dietary_advice',
)


class ContractShapeTests(TestCase):
    def test_a_new_user_gets_a_complete_but_empty_contract(self):
        user = make_user()
        contract = build_profile_contract(user)
        catalog = get_catalog()

        self.assertEqual(contract['contract'], {'name': CONTRACT_NAME, 'version': CONTRACT_VERSION})
        self.assertEqual((CONTRACT_NAME, CONTRACT_VERSION), ('feelgood.profile', 1))
        self.assertEqual(contract['questionnaire'], {'version': 1, 'fingerprint': catalog.fingerprint()})
        self.assertEqual(contract['onboarding'],
                         {'complete': False, 'status': 'not_started', 'completed_at': None})
        self.assertEqual(contract['eligibility'], {'status': 'unknown', 'confirmed_at': None})
        self.assertEqual(list(contract['fields']), [f.id for f in catalog.fields])
        for entry in contract['fields'].values():
            self.assertEqual(entry['status'], 'unknown')
            self.assertNotIn('value', entry)
        self.assertEqual(len(contract['completeness']['missing_required']), 6)
        self.assertIn('not a medical', contract['disclaimer'])
        json.dumps(contract)

    def test_sections_give_order_and_grouping(self):
        contract = build_profile_contract(make_user())
        self.assertEqual([s['id'] for s in contract['sections']], [s.id for s in get_catalog().sections])
        grouped = [i for s in contract['sections'] for i in s['field_ids']]
        self.assertEqual(grouped, list(contract['fields']))

    def test_entries_carry_typed_values_units_status_provenance_and_times(self):
        user = make_user()
        service = adult(user)
        service.answer('body.height_cm', 70, unit='in', source='profile_edit')
        service.answer('schedule.wake_time', '06:30')

        contract = build_profile_contract(user, include_sensitive=True)

        height = contract['fields']['body.height_cm']
        self.assertEqual((height['status'], height['value'], height['unit']), ('confirmed', 177.8, 'cm'))
        self.assertEqual((height['source'], height['question_version']), ('profile_edit', 1))
        self.assertEqual((height['section'], height['requirement'], height['sensitivity']),
                         ('health_safety', 'optional', 'sensitive'))
        self.assertTrue(height['updated_at'].endswith('Z') and height['confirmed_at'].endswith('Z'))
        self.assertIs(height['none'], False)
        self.assertEqual(contract['fields']['schedule.wake_time']['value'], '06:30')
        self.assertIsNone(contract['fields']['schedule.wake_time']['unit'])
        self.assertEqual(contract['eligibility']['status'], 'adult_confirmed')
        self.assertTrue(contract['eligibility']['confirmed_at'].endswith('Z'))
        self.assertEqual(contract['fields']['schedule.weekly_availability']['unit'], 'minutes')

    def test_unknown_skipped_declined_and_confirmed_none_are_four_different_things(self):
        user = make_user()
        service = adult(user)
        service.answer('food.allergies', [])
        service.skip('food.intolerances')
        service.decline('food.cultural_preferences')
        fields = build_profile_contract(user, include_sensitive=True)['fields']

        allergies = fields['food.allergies']
        self.assertEqual((allergies['status'], allergies['value'], allergies['none']), ('confirmed', [], True))
        self.assertEqual(fields['food.intolerances']['status'], 'skipped')
        self.assertEqual(fields['food.cultural_preferences']['status'], 'declined')
        self.assertEqual(fields['food.liked_foods']['status'], 'unknown')
        for field_id in ('food.intolerances', 'food.cultural_preferences', 'food.liked_foods'):
            self.assertNotIn('value', fields[field_id])
            self.assertIsNone(fields[field_id]['confirmed_at'])

    def test_a_none_choice_is_recognised_too(self):
        user = make_user()
        service = adult(user)
        service.answer('health.pregnancy_considerations', 'not_applicable')
        entry = build_profile_contract(user, include_sensitive=True)['fields']['health.pregnancy_considerations']
        self.assertIs(entry['none'], True)

    def test_drafts_are_never_exposed(self):
        user = make_user()
        service = adult(user)
        service.propose_draft('communication.preferred_name', 'Asha-draft', source='legacy_profile')
        contract = build_profile_contract(user)
        self.assertEqual(contract['fields']['communication.preferred_name']['status'], 'unknown')
        self.assertNotIn('Asha-draft', json.dumps(contract))
        self.assertEqual(contract['completeness']['pending_drafts'], 1)

    def test_nothing_is_exposed_until_adulthood_is_confirmed(self):
        user = make_user()
        service = adult(user)
        service.answer('communication.preferred_name', 'Asha')
        service.answer('eligibility.adult_confirmed', False)
        contract = build_profile_contract(user)
        self.assertEqual(contract['eligibility']['status'], 'underage')
        self.assertEqual(
            {e['status'] for fid, e in contract['fields'].items() if fid != 'eligibility.adult_confirmed'},
            {'unknown'},
        )
        self.assertNotIn('Asha', json.dumps(contract))
        self.assertIn('eligibility_not_confirmed', contract['safety']['limit_reasons'])

    def test_users_only_ever_see_their_own_data(self):
        a, b = make_user(), make_user()
        adult(a).answer('communication.preferred_name', 'Asha-A-only')
        adult(b).answer('communication.preferred_name', 'Bela-B-only')
        self.assertIn('Asha-A-only', json.dumps(build_profile_contract(a)))
        self.assertNotIn('Asha-A-only', json.dumps(build_profile_contract(b)))
        self.assertNotIn('Bela-B-only', json.dumps(build_profile_contract(a)))

    def test_completeness_names_what_is_missing_skipped_and_declined(self):
        user = make_user()
        service = adult(user)
        service.skip('communication.language')
        service.decline('communication.style')
        completeness = build_profile_contract(user)['completeness']
        self.assertIn('communication.timezone', completeness['missing_required'])
        self.assertIn('communication.language', completeness['skipped'])
        self.assertIn('communication.style', completeness['declined'])
        self.assertIn('communication.preferred_name', completeness['unresolved_optional'])
        self.assertNotIn('communication.language', completeness['unresolved_optional'])
        self.assertNotIn('activity.mobility_limitations', completeness['unresolved_optional'])
        self.assertGreater(completeness['percent_resolved'], 0)
        self.assertLess(completeness['percent_resolved'], 100)

    def test_a_completed_profile_reports_completion_and_full_resolution(self):
        user = make_user()
        onboard(user)
        contract = build_profile_contract(user)
        self.assertTrue(contract['onboarding']['complete'])
        self.assertEqual(contract['onboarding']['status'], 'completed')
        self.assertTrue(contract['onboarding']['completed_at'].endswith('Z'))
        self.assertEqual(contract['completeness']['percent_resolved'], 100)
        self.assertEqual(contract['completeness']['missing_required'], [])
        self.assertEqual(contract['completeness']['unresolved_optional'], [])


class RedactionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        service = adult(self.user)
        service.answer('food.allergies', ['peanuts'])
        service.answer('body.weight_kg', 70)
        service.answer('food.budget', 'tight')

    def test_sensitive_values_are_withheld_by_default_but_their_status_is_not(self):
        contract = build_profile_contract(self.user)
        for field_id in ('food.allergies', 'body.weight_kg'):
            entry = contract['fields'][field_id]
            self.assertEqual(entry['status'], 'confirmed')
            self.assertIs(entry['redacted'], True)
            self.assertNotIn('value', entry)
            self.assertNotIn('none', entry)
        self.assertNotIn('peanuts', json.dumps(contract))
        self.assertIs(contract['include_sensitive'], False)
        self.assertEqual(contract['fields']['food.budget']['value'], 'tight')

    def test_sensitive_values_are_returned_only_on_explicit_request(self):
        contract = build_profile_contract(self.user, include_sensitive=True)
        self.assertEqual(contract['fields']['food.allergies']['value'], ['peanuts'])
        self.assertNotIn('redacted', contract['fields']['food.allergies'])
        self.assertIs(contract['include_sensitive'], True)

    def test_safety_flags_still_say_something_was_reported_without_the_detail(self):
        contract = build_profile_contract(self.user)
        self.assertEqual(contract['safety']['topics']['food_allergies']['status'], 'reported')
        self.assertNotIn('peanuts', json.dumps(contract))


class FreshnessTests(TestCase):
    def test_stale_answers_are_flagged_with_a_due_date(self):
        user = make_user()
        service = adult(user)
        answered_at = timezone.now()
        with mock.patch('onboarding.services._now', return_value=answered_at):
            service.answer('body.weight_kg', 70)          # refreshes after 90 days
            service.answer('body.height_cm', 170)         # refreshes after 730 days
            service.answer('communication.preferred_name', 'Asha')  # never goes stale

        fresh = build_profile_contract(user, include_sensitive=True, now=answered_at + timedelta(days=89))
        self.assertEqual(fresh['completeness']['stale'], [])
        stale = build_profile_contract(user, include_sensitive=True, now=answered_at + timedelta(days=91))
        self.assertEqual(stale['completeness']['stale'], ['body.weight_kg'])
        weight = stale['fields']['body.weight_kg']
        self.assertIs(weight['stale'], True)
        self.assertEqual(weight['refresh_due_at'],
                         (answered_at + timedelta(days=90)).isoformat().replace('+00:00', 'Z'))
        self.assertIs(stale['fields']['body.height_cm']['stale'], False)
        name = stale['fields']['communication.preferred_name']
        self.assertEqual((name['stale'], name['refresh_due_at']), (False, None))

    def test_only_confirmed_answers_can_be_stale(self):
        user = make_user()
        adult(user).skip('body.weight_kg')
        later = timezone.now() + timedelta(days=1000)
        entry = build_profile_contract(user, now=later)['fields']['body.weight_kg']
        self.assertEqual((entry['status'], entry['stale'], entry['refresh_due_at']), ('skipped', False, None))


class SafetyTests(TestCase):
    def topics(self, user, **kwargs):
        return build_profile_contract(user, include_sensitive=True, **kwargs)['safety']

    def test_missing_safety_inputs_are_visible_not_assumed_safe(self):
        user = make_user()
        adult(user)
        safety = self.topics(user)
        self.assertEqual(safety['clearance'], 'not_assessed')
        for topic in ('food_allergies', 'injuries', 'health_conditions', 'clinician_guidance'):
            self.assertEqual(safety['topics'][topic]['status'], 'not_provided', topic)
        self.assertEqual(safety['topics']['pregnancy']['status'], 'not_provided')
        self.assertEqual(
            set(safety['unresolved_topics']),
            {'food_allergies', 'injuries', 'health_conditions', 'clinician_guidance'},
        )
        self.assertNotIn('pregnancy', safety['unresolved_topics'], 'it is volunteered, never asked')
        self.assertTrue(safety['limit_recommendations'])

    def test_reported_none_reported_and_incomplete_are_told_apart(self):
        user = make_user()
        service = adult(user)
        service.answer('food.allergies', ['peanuts'])
        service.answer('food.intolerances', [])
        service.answer('health.injuries', [])
        service.answer('health.clinician_activity_advice', ['avoid_high_impact'])
        service.skip('health.clinician_dietary_advice')
        service.answer('health.pregnancy_considerations', 'pregnant')
        topics = self.topics(user)['topics']

        self.assertEqual(topics['food_allergies']['status'], 'reported')
        self.assertIs(topics['food_allergies']['incomplete'], False)
        self.assertEqual(topics['injuries']['status'], 'none_reported')
        self.assertEqual(topics['clinician_guidance']['status'], 'reported')
        self.assertIs(topics['clinician_guidance']['incomplete'], True)
        self.assertEqual(topics['clinician_guidance']['fields']['health.clinician_dietary_advice'], 'skipped')
        self.assertEqual(topics['pregnancy']['status'], 'reported')
        self.assertEqual(topics['health_conditions']['status'], 'not_provided')

    def test_a_volunteered_none_choice_counts_as_none_reported(self):
        user = make_user()
        adult(user).answer('health.pregnancy_considerations', 'not_applicable')
        self.assertEqual(self.topics(user)['topics']['pregnancy']['status'], 'none_reported')

    def test_skipped_and_declined_are_not_provided_rather_than_none(self):
        user = make_user()
        service = adult(user)
        service.skip('food.allergies')
        service.decline('food.intolerances')
        self.assertEqual(self.topics(user)['topics']['food_allergies']['status'], 'not_provided')

    def test_completing_onboarding_does_not_by_itself_make_recommendations_safe(self):
        user = make_user()
        onboard(user)  # health questions declined, allergies skipped
        safety = self.topics(user)
        self.assertTrue(build_profile_contract(user)['onboarding']['complete'])
        self.assertTrue(safety['limit_recommendations'])
        self.assertNotIn('onboarding_incomplete', safety['limit_reasons'])
        self.assertIn('food_allergies_not_provided', safety['limit_reasons'])
        self.assertIn('health_conditions_not_provided', safety['limit_reasons'])
        self.assertEqual(safety['clearance'], 'not_assessed')

    def test_recommendations_are_only_unlimited_when_onboarded_and_every_safety_topic_is_answered(self):
        user = make_user()
        service = adult(user)
        answer_required(service)
        for field_id in SAFETY_NONE_ANSWERS:
            service.answer(field_id, [])
        resolve_optional(service)
        self.assertTrue(self.topics(user)['limit_recommendations'], 'not completed yet')
        service.complete(service.review()['review_digest'])
        safety = self.topics(user)
        self.assertEqual(safety['unresolved_topics'], [])
        self.assertFalse(safety['limit_recommendations'])
        self.assertEqual(safety['limit_reasons'], [])
        self.assertEqual(safety['clearance'], 'not_assessed', 'still not a medical clearance')
        self.assertIn('not a medical', build_profile_contract(user)['disclaimer'])

    def test_incomplete_onboarding_is_a_reason_to_limit(self):
        user = make_user()
        adult(user)
        self.assertIn('onboarding_incomplete', self.topics(user)['limit_reasons'])


class LinkedGoalTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.service = adult(self.user)
        self.goal = Goal.objects.create(
            user=self.user, title='Run 5k', category='fitness', time_horizon='short', status='active',
        )
        self.service.answer('goals.linked_goal_ids', [self.goal.pk])

    def linked(self, user=None):
        return build_profile_contract(user or self.user)['goals']

    def test_goals_are_resolved_live_and_never_copied(self):
        goals = self.linked()
        self.assertEqual(goals['owner'], 'goals.Goal')
        self.assertEqual(goals['linked'], [{
            'id': self.goal.pk, 'title': 'Run 5k', 'category': 'fitness', 'status': 'active',
            'target_date': None, 'progress_pct': 0,
        }])
        Goal.objects.filter(pk=self.goal.pk).update(title='Run 10k', progress_pct=40)
        self.assertEqual((self.linked()['linked'][0]['title'], self.linked()['linked'][0]['progress_pct']),
                         ('Run 10k', 40))

    def test_a_goal_that_is_abandoned_or_deleted_drops_out_but_the_stored_link_is_untouched(self):
        Goal.objects.filter(pk=self.goal.pk).update(status='abandoned')
        self.assertEqual(self.linked()['linked'], [])
        self.assertEqual(ProfileAnswer.objects.get(field_id='goals.linked_goal_ids').value, [self.goal.pk])
        Goal.objects.filter(pk=self.goal.pk).update(status='active')
        self.assertEqual(len(self.linked()['linked']), 1)
        self.goal.delete()
        self.assertEqual(self.linked()['linked'], [])

    def test_another_users_goal_never_appears_even_if_a_link_was_tampered_with(self):
        foreign = Goal.objects.create(
            user=make_user(), title='Someone else', category='fitness', time_horizon='short', status='active',
        )
        ProfileAnswer.objects.filter(field_id='goals.linked_goal_ids').update(value=[foreign.pk])
        self.assertEqual(self.linked()['linked'], [])
        self.assertNotIn('Someone else', json.dumps(build_profile_contract(self.user)))

    def test_no_link_means_no_goals(self):
        self.assertEqual(self.linked(make_user())['linked'], [])


class VersionedContractTests(TestCase):
    def test_answers_from_an_incompatible_version_need_review_and_hide_their_value(self):
        user = make_user()
        onboard(user)
        switch_to_v2(self)

        contract = build_profile_contract(user)
        self.assertEqual(contract['questionnaire']['version'], 2)
        level = contract['fields']['activity.current_level']
        self.assertEqual(level['status'], 'needs_review')
        self.assertNotIn('value', level)
        self.assertEqual(level['question_version'], 1)
        self.assertEqual(contract['completeness']['needs_review'], ['activity.current_level'])
        self.assertIn('activity.current_level', contract['completeness']['missing_required'])
        self.assertFalse(contract['onboarding']['complete'])
        self.assertEqual(contract['fields']['communication.timezone']['value'], 'Asia/Kolkata')
        self.assertEqual(contract['fields']['communication.timezone']['question_version'], 1)
        self.assertEqual(contract['fields']['habits.hydration']['status'], 'unknown')
