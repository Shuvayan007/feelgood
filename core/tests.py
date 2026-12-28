import re
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from core.models import UserProfile
from onboarding.models import ProfileAnswer, ProfileAnswerDraft
from onboarding.services import ProfileService
from onboarding.tests.helpers import adult, make_user, onboard


def profile_of(user):
    return UserProfile.objects.get(user=user)


class ProfileApiTests(TestCase):
    URL = '/api/profile/'

    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_completion_is_derived_and_reported_with_eligibility(self):
        body = self.api.get(self.URL).json()
        self.assertEqual((body['onboarding_completed'], body['eligibility']), (False, 'unknown'))
        done = make_user()
        onboard(done)
        client = APIClient()
        client.force_authenticate(done)
        body = client.get(self.URL).json()
        self.assertEqual((body['onboarding_completed'], body['eligibility']), (True, 'adult_confirmed'))

    def test_the_old_completion_flag_neither_shows_as_complete_nor_can_be_written(self):
        UserProfile.objects.update_or_create(user=self.user, defaults={'legacy_onboarding_completed': True})
        self.assertFalse(self.api.get(self.URL).json()['onboarding_completed'])
        adult(self.user)
        for method in (self.api.patch, self.api.put):
            response = method(self.URL, {'onboarding_completed': True}, format='json')
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()['onboarding_completed'])
        self.assertFalse(ProfileService(self.user).is_onboarded())

    def test_unvalidated_legacy_json_is_read_only(self):
        adult(self.user)
        response = self.api.patch(
            self.URL, {'profile_data': {'x': 1}, 'privacy_settings': {'y': 2}}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        profile = profile_of(self.user)
        self.assertEqual((profile.profile_data, profile.privacy_settings), ({}, {}))

    def test_edits_are_refused_until_adulthood_is_confirmed(self):
        response = self.api.patch(self.URL, {'display_name': 'Asha'}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'eligibility_required')
        self.assertEqual(profile_of(self.user).display_name, '')
        self.assertFalse(ProfileAnswer.objects.exists())

    def test_an_edit_becomes_a_confirmed_answer_with_provenance_and_the_mirror_follows(self):
        adult(self.user)
        response = self.api.patch(self.URL, {'display_name': 'Asha', 'timezone': 'asia/kolkata'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()['display_name'], response.json()['timezone']), ('Asha', 'Asia/Kolkata'))
        row = ProfileAnswer.objects.get(user=self.user, field_id='communication.preferred_name')
        self.assertEqual((row.value, row.source, row.status), ('Asha', 'profile_edit', 'confirmed'))
        self.assertEqual(profile_of(self.user).timezone, 'Asia/Kolkata')

    def test_invalid_values_give_a_field_keyed_400_and_change_nothing(self):
        adult(self.user)
        response = self.api.patch(
            self.URL, {'display_name': 'Asha', 'timezone': 'Mars/Base'}, format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.json()), ['timezone'])
        self.assertEqual(profile_of(self.user).display_name, '')
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.preferred_name').exists())

    def test_blank_clears_an_optional_value_but_a_required_one_is_refused(self):
        adult(self.user)
        self.api.patch(self.URL, {'display_name': 'Asha'}, format='json')
        self.assertEqual(self.api.patch(self.URL, {'display_name': ''}, format='json').json()['display_name'], '')
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.preferred_name').status, 'unknown')
        response = self.api.patch(self.URL, {'timezone': ''}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('timezone', response.json())

    def test_put_leaves_omitted_fields_alone_and_a_suggestion_is_not_confirmed_by_resending_it(self):
        adult(self.user)
        UserProfile.objects.filter(user=self.user).update(display_name='Old name')
        ProfileService(self.user).propose_draft('communication.preferred_name', 'Old name', source='legacy_profile')
        response = self.api.put(self.URL, {'display_name': 'Old name', 'timezone': 'UTC'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.preferred_name').exists())
        self.assertTrue(ProfileAnswerDraft.objects.filter(field_id='communication.preferred_name').exists())

    def test_hours_accept_decimals(self):
        adult(self.user)
        response = self.api.patch(self.URL, {'available_hours_per_week': '12.5'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(profile_of(self.user).available_hours_per_week, Decimal('12.5'))
        self.assertEqual(ProfileAnswer.objects.get(field_id='schedule.weekly_hours_budget').value, 12.5)
        bad = self.api.patch(self.URL, {'available_hours_per_week': '500'}, format='json')
        self.assertEqual(bad.status_code, 400)

    def test_someone_who_declared_they_are_under_18_cannot_edit_the_profile(self):
        service = adult(self.user)
        service.answer('eligibility.adult_confirmed', False)
        response = self.api.patch(self.URL, {'display_name': 'Asha'}, format='json')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'ineligible'))

    def test_editing_never_unsets_completion(self):
        user = make_user()
        onboard(user)
        client = APIClient()
        client.force_authenticate(user)
        body = client.patch(self.URL, {'display_name': 'Asha'}, format='json').json()
        self.assertTrue(body['onboarding_completed'])

    def test_authentication_is_required(self):
        self.assertEqual(APIClient().patch(self.URL, {}, format='json').status_code, 401)


class ProfilePageTests(TestCase):
    URL = '/profile/'

    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def post(self, **fields):
        base = {
            'display_name': '', 'age_range': '', 'timezone': 'UTC', 'schedule_type': '',
            'available_hours_per_week': '',
        }
        base.update(fields)
        return self.client.post(self.URL, base)

    def test_login_is_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.URL).status_code, 302)

    def test_the_badge_follows_the_derived_completion_not_the_old_flag(self):
        UserProfile.objects.update_or_create(user=self.user, defaults={'legacy_onboarding_completed': True})
        page = self.client.get(self.URL)
        self.assertContains(page, 'Complete onboarding')
        self.assertNotContains(page, 'Onboarding complete')
        done = make_user()
        onboard(done)
        self.client.force_login(done)
        page = self.client.get(self.URL)
        self.assertContains(page, 'Onboarding complete')
        self.assertNotContains(page, 'Complete onboarding')

    def test_saving_before_adulthood_is_confirmed_explains_why_and_saves_nothing(self):
        page = self.post(display_name='Asha')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '18 or older')
        self.assertEqual(profile_of(self.user).display_name, '')

    def test_saving_goes_through_the_canonical_service(self):
        adult(self.user)
        page = self.post(display_name='Asha', timezone='Asia/Kolkata', available_hours_per_week='10')
        self.assertContains(page, 'value="Asha"')
        row = ProfileAnswer.objects.get(user=self.user, field_id='communication.preferred_name')
        self.assertEqual((row.value, row.source), ('Asha', 'profile_edit'))
        self.assertEqual(ProfileAnswer.objects.get(field_id='schedule.weekly_hours_budget').value, 10.0)

    def test_a_form_full_of_unchanged_values_confirms_nothing(self):
        adult(self.user)
        UserProfile.objects.filter(user=self.user).update(display_name='Old name', age_range='25-34')
        ProfileService(self.user).propose_draft('communication.preferred_name', 'Old name', source='legacy_profile')
        self.post(display_name='Old name', age_range='25-34')
        self.assertEqual(
            list(ProfileAnswer.objects.filter(user=self.user).values_list('field_id', flat=True)),
            ['eligibility.adult_confirmed'],
        )

    def test_bad_input_is_explained_and_not_saved(self):
        adult(self.user)
        self.assertContains(self.post(available_hours_per_week='abc'), 'as a number')
        self.assertContains(self.post(display_name='Asha', timezone='Mars/Base'), 'IANA timezone')
        self.assertEqual(profile_of(self.user).display_name, '')

    def test_clearing_the_hours_field_clears_the_answer(self):
        adult(self.user)
        self.post(available_hours_per_week='8')
        self.assertEqual(profile_of(self.user).available_hours_per_week, Decimal('8'))
        self.post(available_hours_per_week='')
        self.assertIsNone(profile_of(self.user).available_hours_per_week)
        self.assertEqual(ProfileAnswer.objects.get(field_id='schedule.weekly_hours_budget').status, 'unknown')

    def test_zero_hours_is_shown_as_zero_and_survives_an_unrelated_save(self):
        adult(self.user)
        self.post(available_hours_per_week='0')
        page = self.client.get(self.URL)
        self.assertContains(page, 'name="available_hours_per_week"')
        self.assertRegex(page.content.decode(), r'name="available_hours_per_week"[^>]*value="0(\.0)?"')

        # Saving the form exactly as the browser would send it back, with another field changed.
        shown = re.search(r'name="available_hours_per_week"[^>]*value="([^"]*)"', page.content.decode()).group(1)
        self.post(available_hours_per_week=shown, display_name='Asha')
        row = ProfileAnswer.objects.get(user=self.user, field_id='schedule.weekly_hours_budget')
        self.assertEqual((row.status, row.value), ('confirmed', 0.0))
        self.assertEqual(profile_of(self.user).available_hours_per_week, Decimal('0'))

    def test_an_empty_hours_field_is_still_empty_when_there_is_no_value(self):
        page = self.client.get(self.URL)
        self.assertRegex(page.content.decode(), r'name="available_hours_per_week"[^>]*value=""')

    def test_the_page_links_to_the_review_once_adulthood_is_confirmed(self):
        self.assertNotContains(self.client.get(self.URL), reverse('onboarding_review'))
        adult(self.user)
        self.assertContains(self.client.get(self.URL), reverse('onboarding_review'))
