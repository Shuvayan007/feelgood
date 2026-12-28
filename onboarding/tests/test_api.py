import json

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from onboarding.catalog import get_catalog
from onboarding.catalog.types import DAYS
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft
from onboarding.services import ProfileService

from .helpers import REQUIRED_ANSWERS, adult, make_user, onboard


def answer_url(field_id):
    return reverse('api_onboarding_answer', args=[field_id])


class ApiTestCase(TestCase):
    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def put(self, field_id, body, client=None):
        return (client or self.api).put(answer_url(field_id), body, format='json')

    def confirm_adult(self):
        return self.put('eligibility.adult_confirmed', {'status': 'confirmed', 'value': True})


class AuthenticationTests(TestCase):
    URLS = [
        ('get', reverse('api_profile_contract')),
        ('get', reverse('api_onboarding_state')),
        ('get', reverse('api_onboarding_questionnaire')),
        ('get', reverse('api_onboarding_review')),
        ('put', answer_url('food.budget')),
        ('delete', answer_url('food.budget')),
        ('post', reverse('api_onboarding_section_skip', args=['food'])),
        ('post', reverse('api_onboarding_section_decline', args=['food'])),
        ('post', reverse('api_onboarding_draft_confirm', args=['food.budget'])),
        ('delete', reverse('api_onboarding_draft', args=['food.budget'])),
        ('post', reverse('api_onboarding_complete')),
        ('get', reverse('api_onboarding_conversation')),
        ('post', reverse('api_onboarding_conversation')),
        ('delete', reverse('api_onboarding_conversation')),
        ('post', reverse('api_onboarding_chat')),
    ]

    def test_every_endpoint_requires_authentication(self):
        anonymous = APIClient()
        for method, url in self.URLS:
            with self.subTest(method=method, url=url):
                response = getattr(anonymous, method)(url, {}, format='json')
                self.assertEqual(response.status_code, 401)

    def test_responses_are_never_cached(self):
        api = APIClient()
        api.force_authenticate(make_user())
        for url in (reverse('api_profile_contract'), reverse('api_onboarding_state')):
            self.assertEqual(api.get(url)['Cache-Control'], 'no-store')
        self.assertEqual(APIClient().get(reverse('api_profile_contract'))['Cache-Control'], 'no-store')

    def test_session_authentication_enforces_csrf_on_writes(self):
        user = make_user()
        browser = APIClient(enforce_csrf_checks=True)
        browser.force_login(user)
        self.assertEqual(browser.get(reverse('api_onboarding_state')).status_code, 200)
        response = browser.put(
            answer_url('eligibility.adult_confirmed'), {'status': 'confirmed', 'value': True}, format='json',
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ProfileAnswer.objects.exists())

    def test_other_applications_can_read_the_contract_with_a_jwt(self):
        user = make_user()
        service = onboard(user)
        service.answer('communication.timezone', 'Asia/Kolkata')
        token = RefreshToken.for_user(user).access_token
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        response = client.get(reverse('api_profile_contract'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['fields']['communication.timezone']['value'], 'Asia/Kolkata')


class ContractEndpointTests(ApiTestCase):
    def test_returns_the_versioned_contract_for_the_caller_only(self):
        self.confirm_adult()
        self.put('communication.preferred_name', {'status': 'confirmed', 'value': 'Asha-only'})
        body = self.api.get(reverse('api_profile_contract')).json()
        self.assertEqual(body['contract'], {'name': 'feelgood.profile', 'version': 1})
        self.assertEqual(body['fields']['communication.preferred_name']['value'], 'Asha-only')

        stranger = APIClient()
        stranger.force_authenticate(make_user())
        self.assertNotIn('Asha-only', json.dumps(stranger.get(reverse('api_profile_contract')).json()))

    def test_sensitive_values_need_an_explicit_request(self):
        self.confirm_adult()
        self.put('food.allergies', {'status': 'confirmed', 'value': ['peanuts']})
        url = reverse('api_profile_contract')
        default = self.api.get(url).json()
        self.assertTrue(default['fields']['food.allergies']['redacted'])
        for value in ('true', '1', 'yes'):
            body = self.api.get(url, {'include_sensitive': value}).json()
            self.assertEqual(body['fields']['food.allergies']['value'], ['peanuts'], value)
        for value in ('false', '0', 'no', 'maybe', ''):
            self.assertTrue(self.api.get(url, {'include_sensitive': value}).json()
                            ['fields']['food.allergies']['redacted'], value)


class QuestionnaireEndpointTests(ApiTestCase):
    def test_describes_the_catalog_with_wording_types_units_and_rules(self):
        body = self.api.get(reverse('api_onboarding_questionnaire')).json()
        catalog = get_catalog()
        self.assertEqual((body['version'], body['fingerprint']), (1, catalog.fingerprint()))
        self.assertEqual([s['id'] for s in body['sections']], [s.id for s in catalog.sections])
        fields = {f['id']: f for s in body['sections'] for f in s['fields']}
        self.assertEqual(len(fields), len(catalog.fields))
        diet = fields['food.dietary_pattern']
        self.assertEqual((diet['requirement'], diet['can_skip']), ('required', False))
        self.assertIn({'value': 'vegan', 'label': 'Vegan'}, diet['type']['choices'])
        weight = fields['body.weight_kg']
        self.assertEqual((weight['unit'], weight['sensitivity'], weight['can_decline']), ('kg', 'sensitive', True))
        self.assertEqual((weight['type']['minimum'], weight['type']['maximum']), (25, 400))
        self.assertIn('lb', weight['type']['accepted_units'])
        self.assertTrue(all(f['question'] for f in fields.values()))


class StateEndpointTests(ApiTestCase):
    def test_a_new_user_is_pointed_at_the_eligibility_question(self):
        body = self.api.get(reverse('api_onboarding_state')).json()
        self.assertEqual(body['status'], 'not_started')
        self.assertEqual(body['resume']['next_action'], 'confirm_eligibility')
        self.assertEqual(body['eligibility']['status'], 'unknown')
        self.assertFalse(body['complete'])

    def test_reading_the_state_creates_nothing(self):
        self.api.get(reverse('api_onboarding_state'))
        self.assertFalse(ProfileAnswer.objects.exists())
        self.assertFalse(OnboardingSession.objects.exists())


class AnswerEndpointTests(ApiTestCase):
    def test_nothing_can_be_answered_before_adulthood_is_confirmed(self):
        response = self.put('communication.timezone', {'status': 'confirmed', 'value': 'Asia/Kolkata'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'eligibility_required')
        self.assertEqual(response.json()['eligibility'], 'unknown')
        self.assertFalse(ProfileAnswer.objects.exists())

    def test_confirming_returns_the_stored_value_progress_and_where_to_resume(self):
        self.assertEqual(self.confirm_adult().status_code, 200)
        response = self.put('body.height_cm', {'status': 'confirmed', 'value': 70, 'unit': 'in'})
        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual((body['field_id'], body['status'], body['value'], body['unit']),
                         ('body.height_cm', 'confirmed', 177.8, 'cm'))
        self.assertEqual(body['resume']['next_action'], 'answer')
        self.assertIn('percent', body['progress'])
        self.assertFalse(body['complete'])

    def test_invalid_values_get_a_precise_400_that_does_not_echo_the_input(self):
        self.confirm_adult()
        response = self.put('food.allergies', {'status': 'confirmed', 'value': ['<b>SECRET</b>']})
        body = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual((body['code'], body['field_id'], body['reason']),
                         ('invalid_value', 'food.allergies', 'characters'))
        self.assertNotIn('SECRET', json.dumps(body))

    def test_unknown_questions_are_404(self):
        self.confirm_adult()
        response = self.put('nope.nope', {'status': 'confirmed', 'value': 1})
        self.assertEqual((response.status_code, response.json()['code']), (404, 'unknown_field'))

    def test_required_questions_cannot_be_skipped_or_declined_or_deleted(self):
        self.confirm_adult()
        for status in ('skipped', 'declined', 'unknown'):
            response = self.put('food.dietary_pattern', {'status': status})
            self.assertEqual((response.status_code, response.json()['code']), (400, 'not_allowed'), status)
        response = self.api.delete(answer_url('food.dietary_pattern'))
        self.assertEqual((response.status_code, response.json()['code']), (400, 'not_allowed'))

    def test_skip_decline_and_clear_work_for_optional_questions(self):
        self.confirm_adult()
        self.assertEqual(self.put('habits.readiness', {'status': 'skipped'}).json()['status'], 'skipped')
        self.assertEqual(self.put('habits.readiness', {'status': 'declined'}).json()['status'], 'declined')
        self.put('habits.readiness', {'status': 'confirmed', 'value': 'exploring'})
        response = self.put('habits.readiness', {'status': 'skipped'})
        self.assertEqual((response.status_code, response.json()['code']), (409, 'state_conflict'))
        cleared = self.api.delete(answer_url('habits.readiness')).json()
        self.assertEqual((cleared['status'], cleared['value']), ('unknown', None))
        self.assertEqual(self.put('habits.readiness', {'status': 'unknown'}).json()['status'], 'unknown')

    def test_malformed_requests_are_400s(self):
        self.confirm_adult()
        bad_bodies = [
            {}, {'status': 'maybe'}, {'status': 'confirmed'},
            {'status': 'skipped', 'value': 'x'}, {'status': 'declined', 'unit': 'kg'},
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                response = self.put('habits.readiness', body)
                self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_request'))
        response = self.api.put(answer_url('habits.readiness'), [1, 2], format='json')
        self.assertEqual(response.status_code, 400)

    def test_json_of_the_wrong_shape_is_a_400_never_a_500(self):
        self.confirm_adult()
        for status in (['x'], {'a': 1}, 5, None, True):
            with self.subTest(status=status):
                response = self.put('habits.readiness', {'status': status})
                self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_request'))
        for unit in (['cm'], {'cm': 1}, 5):
            with self.subTest(unit=unit):
                response = self.put('body.height_cm', {'status': 'confirmed', 'value': 170, 'unit': unit})
                self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_value'))
                self.assertEqual(response.json()['reason'], 'unit')
        huge = self.put('schedule.weekly_availability', {
            'status': 'confirmed', 'value': {d: 10 ** 400 if d == 'mon' else 0 for d in DAYS},
        })
        self.assertEqual((huge.status_code, huge.json()['reason']), (400, 'type'))
        goals = self.put('goals.linked_goal_ids', {'status': 'confirmed', 'value': [2 ** 63]})
        self.assertEqual((goals.status_code, goals.json()['reason']), (400, 'goal_not_found'))

    def test_the_caller_sees_their_own_sensitive_value_in_the_response(self):
        self.confirm_adult()
        body = self.put('food.allergies', {'status': 'confirmed', 'value': []}).json()
        self.assertEqual((body['status'], body['value']), ('confirmed', []))

    def test_declaring_under_18_through_the_api_erases_other_answers(self):
        self.confirm_adult()
        self.put('communication.preferred_name', {'status': 'confirmed', 'value': 'Asha'})
        self.put('eligibility.adult_confirmed', {'status': 'confirmed', 'value': False})
        self.assertEqual(list(ProfileAnswer.objects.values_list('field_id', flat=True)),
                         ['eligibility.adult_confirmed'])
        response = self.put('communication.preferred_name', {'status': 'confirmed', 'value': 'Asha'})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'ineligible'))
        self.assertIn('18', self.api.get(reverse('api_onboarding_state')).json()['eligibility']['message'])

    def test_provenance_records_whether_an_answer_was_given_during_onboarding_or_edited_later(self):
        self.confirm_adult()
        self.put('habits.readiness', {'status': 'confirmed', 'value': 'exploring'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='habits.readiness').source, 'form')
        onboard(make_user())  # unrelated user must not matter
        done = make_user()
        onboard(done)
        client = APIClient()
        client.force_authenticate(done)
        client.put(answer_url('habits.readiness'), {'status': 'confirmed', 'value': 'ready_to_start'}, format='json')
        self.assertEqual(ProfileAnswer.objects.get(user=done, field_id='habits.readiness').source, 'profile_edit')

    def test_each_user_only_ever_changes_their_own_answers(self):
        other = make_user()
        other_api = APIClient()
        other_api.force_authenticate(other)
        for api in (self.api, other_api):
            api.put(answer_url('eligibility.adult_confirmed'), {'status': 'confirmed', 'value': True}, format='json')
        self.api.put(answer_url('habits.readiness'), {'status': 'confirmed', 'value': 'exploring'}, format='json')
        other_api.put(answer_url('habits.readiness'), {'status': 'confirmed', 'value': 'ready_to_start'}, format='json')
        self.assertEqual(ProfileAnswer.objects.get(user=self.user, field_id='habits.readiness').value, 'exploring')
        self.assertEqual(ProfileAnswer.objects.get(user=other, field_id='habits.readiness').value, 'ready_to_start')


class SectionEndpointTests(ApiTestCase):
    def test_skip_and_decline_resolve_a_whole_section_of_optional_questions(self):
        self.confirm_adult()
        skipped = self.api.post(reverse('api_onboarding_section_skip', args=['habits_barriers'])).json()
        self.assertEqual((skipped['status'], len(skipped['affected'])), ('skipped', 6))
        declined = self.api.post(reverse('api_onboarding_section_decline', args=['health_safety'])).json()
        self.assertEqual(declined['status'], 'declined')
        self.assertNotIn('health.pregnancy_considerations', declined['affected'])
        self.assertEqual(self.api.post(reverse('api_onboarding_section_skip', args=['habits_barriers'])).json()['affected'], [])

    def test_unknown_sections_are_404_and_age_must_be_confirmed_first(self):
        self.assertEqual(
            self.api.post(reverse('api_onboarding_section_skip', args=['food'])).json()['code'],
            'eligibility_required',
        )
        self.confirm_adult()
        response = self.api.post(reverse('api_onboarding_section_skip', args=['nope']))
        self.assertEqual((response.status_code, response.json()['code']), (404, 'unknown_section'))


class DraftEndpointTests(ApiTestCase):
    def test_a_suggestion_can_be_confirmed_or_discarded(self):
        service = adult(self.user)
        service.propose_draft('communication.preferred_name', 'Asha', source='legacy_profile')
        service.propose_draft('food.budget', 'tight', source='legacy_profile')

        confirmed = self.api.post(reverse('api_onboarding_draft_confirm', args=['communication.preferred_name']))
        self.assertEqual((confirmed.status_code, confirmed.json()['value']), (200, 'Asha'))
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.preferred_name').source, 'legacy_profile')

        discard = reverse('api_onboarding_draft', args=['food.budget'])
        self.assertEqual(self.api.delete(discard).status_code, 204)
        self.assertEqual(self.api.delete(discard).status_code, 204, 'idempotent')
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_confirming_without_a_suggestion_is_a_conflict(self):
        self.confirm_adult()
        response = self.api.post(reverse('api_onboarding_draft_confirm', args=['food.budget']))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'state_conflict'))


class ReviewAndCompleteEndpointTests(ApiTestCase):
    def finish_questions(self):
        self.confirm_adult()
        for field_id, value in REQUIRED_ANSWERS.items():
            self.put(field_id, {'status': 'confirmed', 'value': value})
        for section in get_catalog().sections:
            name = 'api_onboarding_section_decline' if section.id == 'health_safety' else 'api_onboarding_section_skip'
            self.api.post(reverse(name, args=[section.id]))

    def test_the_whole_flow_through_the_api(self):
        self.finish_questions()
        review = self.api.get(reverse('api_onboarding_review')).json()
        self.assertTrue(review['ready_to_confirm'])
        self.assertEqual(len(review['items']), len(get_catalog().fields))

        complete = reverse('api_onboarding_complete')
        self.assertEqual(self.api.post(complete, {}, format='json').json()['code'], 'review_required')
        wrong = self.api.post(complete, {'review_digest': '0' * 64}, format='json')
        self.assertEqual((wrong.status_code, wrong.json()['code']), (409, 'review_mismatch'))

        done = self.api.post(complete, {'review_digest': review['review_digest']}, format='json')
        self.assertEqual(done.status_code, 200)
        self.assertTrue(done.json()['complete'])
        self.assertEqual(done.json()['status'], 'completed')

        contract = self.api.get(reverse('api_profile_contract')).json()
        self.assertTrue(contract['onboarding']['complete'])
        self.assertEqual(self.api.post(complete, {'review_digest': review['review_digest']}, format='json').status_code, 200)

    def test_incomplete_onboarding_cannot_be_completed_and_says_why(self):
        self.confirm_adult()
        review = self.api.get(reverse('api_onboarding_review')).json()
        self.assertFalse(review['ready_to_confirm'])
        response = self.api.post(
            reverse('api_onboarding_complete'), {'review_digest': review['review_digest']}, format='json',
        )
        body = response.json()
        self.assertEqual((response.status_code, body['code']), (409, 'onboarding_incomplete'))
        codes = {b['code'] for b in body['blockers']}
        self.assertEqual(codes, {'required_unanswered', 'optional_unresolved'})

    def test_the_review_is_refused_until_adulthood_is_confirmed(self):
        response = self.api.get(reverse('api_onboarding_review'))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'eligibility_required'))

    def test_a_digest_goes_stale_when_an_answer_changes(self):
        self.finish_questions()
        digest = self.api.get(reverse('api_onboarding_review')).json()['review_digest']
        self.put('habits.readiness', {'status': 'confirmed', 'value': 'exploring'})
        response = self.api.post(reverse('api_onboarding_complete'), {'review_digest': digest}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'review_mismatch'))
        self.assertFalse(ProfileService(self.user).is_onboarded())

    def test_completion_cannot_be_forced_with_a_non_object_body(self):
        self.finish_questions()
        response = self.api.post(reverse('api_onboarding_complete'), [1], format='json')
        self.assertEqual(response.status_code, 400)

    def test_a_digest_of_the_wrong_type_or_alphabet_is_a_mismatch_not_a_crash(self):
        self.finish_questions()
        for digest in ('é' * 64, ['x'], {'a': 1}, 12345, '\u202e'):
            with self.subTest(digest=digest):
                response = self.api.post(
                    reverse('api_onboarding_complete'), {'review_digest': digest}, format='json',
                )
                self.assertIn(response.status_code, (400, 409))
                self.assertIn(response.json()['code'], ('review_mismatch', 'review_required'))
        self.assertFalse(ProfileService(self.user).is_onboarded())
