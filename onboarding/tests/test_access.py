"""The shared access policy: what a signed-in user who has not finished onboarding may reach."""
import re
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import URLPattern, URLResolver, get_resolver, resolve, reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from core.models import User
from mentor.models import Conversation
from onboarding import access
from onboarding.chat import OnboardingChat
from onboarding.services import ProfileService

from .helpers import adult, make_user, onboard

SAMPLES = {
    'int': '1', 'str': 'sample', 'slug': 'sample', 'path': 'a/b',
    'uuid': '00000000-0000-0000-0000-000000000001',
}


def all_routes():
    """Every concrete URL in the project's URL configuration (except the admin)."""
    found = []

    def walk(patterns, prefix):
        for pattern in patterns:
            route = str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                walk(pattern.url_patterns, prefix + route)
            elif isinstance(pattern, URLPattern):
                full = prefix + route
                if not full.startswith('admin/'):
                    found.append(re.sub(
                        r'<(?:(\w+):)?\w+>', lambda m: SAMPLES[m.group(1) or 'str'], full,
                    ))

    walk(get_resolver().url_patterns, '')
    return ['/' + route for route in found]


def bearer(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return client


class PolicyCoverageTests(TestCase):
    """Default deny: the lists in access.py are the only way to be reachable."""

    def test_every_route_is_classified_and_the_allow_lists_name_real_routes(self):
        names = {resolve(path).view_name for path in all_routes()}
        listed = access.AUTH_ROUTES | access.ONBOARDING_ROUTES
        self.assertEqual(listed - names, set(), 'allow-list entries that match no route')
        self.assertGreater(len(names - listed), 15, 'the rest of the app must be protected')

    def test_the_rest_of_the_app_is_blocked_for_someone_who_has_not_finished(self):
        user = make_user()
        adult(user)
        self.client.force_login(user)
        protected = [p for p in all_routes() if access.classify_path(p) is access.Route.PROTECTED]
        for key in ('/', '/dashboard/', '/chat/', '/goals/', '/api/mentor/chat/', '/api/profile/v1/',
                    '/api/memory/', '/api/goals/', '/api/dashboard/'):
            self.assertIn(key, protected)
        for path in protected:
            with self.subTest(path=path):
                response = self.client.get(path)
                if path.startswith('/api/'):
                    self.assertEqual(response.status_code, 403, path)
                    self.assertEqual(response.json()['code'], 'onboarding_required')
                else:
                    self.assertEqual(response.status_code, 302, path)
                    self.assertIn(response['Location'], ('/onboarding/', '/onboarding/chat/'))

    def test_only_authentication_onboarding_and_profile_correction_stay_reachable(self):
        self.assertEqual(
            access.ONBOARDING_ROUTES & {'profile', 'api_profile'}, {'profile', 'api_profile'},
        )
        for name in ('dashboard', 'chat', 'api_chat', 'api_check_in', 'api_profile_contract',
                     'goals_list', 'habits', 'finance', 'wellness', 'api_dashboard', 'index'):
            self.assertNotIn(name, access.AUTH_ROUTES | access.ONBOARDING_ROUTES, name)

    def test_the_admin_is_exempt_because_it_has_its_own_login(self):
        self.assertIs(access.classify(resolve('/admin/login/')), access.Route.EXEMPT)


class BlockedPagesTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_a_blocked_page_redirects_to_the_introduction_before_the_conversation_exists(self):
        response = self.client.get('/dashboard/')
        self.assertRedirects(response, reverse('onboarding'), fetch_redirect_response=False)

    def test_it_redirects_to_the_conversation_once_there_is_one(self):
        adult(self.user)
        OnboardingChat.start(self.user)
        for path in ('/dashboard/', '/chat/', '/chat/123/', '/goals/', '/habits/', '/'):
            with self.subTest(path=path):
                self.assertRedirects(
                    self.client.get(path), reverse('onboarding_chat'), fetch_redirect_response=False,
                )

    def test_the_new_chat_and_check_in_entry_points_lead_back_to_onboarding(self):
        adult(self.user)
        chat, _ = OnboardingChat.start(self.user)
        self.assertRedirects(self.client.get('/chat/'), reverse('onboarding_chat'), fetch_redirect_response=False)
        response = self.client.post('/api/mentor/check-in/', {}, content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['onboarding']['links']['continue'], reverse('onboarding_chat'))
        self.assertEqual(Conversation.objects.filter(user=self.user).count(), 1, 'no extra conversation')
        self.assertEqual(Conversation.objects.get().pk, chat.conversation.pk)

    def test_onboarding_the_profile_and_authentication_pages_stay_open(self):
        for name in ('onboarding', 'profile'):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        self.assertEqual(self.client.get(reverse('logout')).status_code, 302)

    def test_the_blocked_page_is_remembered_and_offered_after_completion(self):
        self.client.get('/goals/?filter=active')
        onboard(self.user)
        response = self.client.get(reverse('onboarding_done'))
        self.assertEqual(response.context['destination'], '/goals/?filter=active')

    def test_only_get_requests_are_remembered(self):
        self.client.post('/habits/', {})
        onboard(self.user)
        self.assertEqual(self.client.get(reverse('onboarding_done')).context['destination'], '/dashboard/')

    def test_someone_who_has_finished_reaches_everything(self):
        onboard(self.user)
        for path in ('/dashboard/', '/chat/', '/goals/', '/habits/', '/finance/', '/wellness/'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_navigation_is_limited_while_onboarding_and_complete_afterwards(self):
        page = self.client.get(reverse('profile'))
        self.assertContains(page, 'Getting started')
        self.assertNotContains(page, reverse('goals_list'))
        onboard(self.user)
        page = self.client.get(reverse('profile'))
        self.assertContains(page, reverse('goals_list'))
        self.assertNotContains(page, 'Getting started')

    def test_the_gate_can_be_switched_off_for_a_staged_rollout(self):
        with override_settings(ONBOARDING_GATE_ENABLED=False):
            self.assertEqual(self.client.get('/dashboard/').status_code, 200)
            self.assertEqual(self.client.get('/api/dashboard/').status_code, 200)
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)

    def test_anonymous_visitors_are_not_affected(self):
        self.client.logout()
        self.assertEqual(self.client.get('/dashboard/')['Location'].split('?')[0], '/login/')
        self.assertEqual(self.client.get('/api/dashboard/').status_code, 401)
        self.assertEqual(self.client.get('/').status_code, 200)


class BlockedApiTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_login(self.user)

    def test_the_response_is_actionable_json_not_a_redirect(self):
        adult(self.user)
        chat, _ = OnboardingChat.start(self.user)
        response = self.api.get('/api/mentor/conversations/')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response['Content-Type'].startswith('application/json'))
        self.assertEqual(response['Cache-Control'], 'no-store')
        body = response.json()
        self.assertEqual(body['code'], 'onboarding_required')
        info = body['onboarding']
        self.assertEqual((info['status'], info['complete'], info['conversation_id']),
                         ('in_progress', False, chat.conversation.pk))
        self.assertEqual(info['next_action'], 'answer')
        self.assertEqual(info['links']['conversation'], reverse('api_onboarding_conversation'))
        self.assertEqual(info['links']['continue'], reverse('onboarding_chat'))
        self.assertIn('progress', info)

    def test_every_method_is_blocked(self):
        for method in ('get', 'post', 'put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(self.api, method)('/api/goals/', {}, format='json')
                self.assertEqual(response.status_code, 403)

    def test_the_read_contract_is_withheld_until_onboarding_is_complete(self):
        response = self.api.get(reverse('api_profile_contract'))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'onboarding_required'))
        onboard(self.user)
        self.assertEqual(self.api.get(reverse('api_profile_contract')).status_code, 200)

    def test_the_onboarding_and_profile_endpoints_are_reachable(self):
        for url in (reverse('api_onboarding_state'), reverse('api_onboarding_questionnaire'),
                    reverse('api_onboarding_conversation'), reverse('api_profile')):
            with self.subTest(url=url):
                self.assertEqual(self.api.get(url).status_code, 200)

    def test_someone_who_declared_they_are_under_18_is_told_so_clearly(self):
        ProfileService(self.user).answer('eligibility.adult_confirmed', False)
        response = self.api.get('/api/goals/')
        body = response.json()
        self.assertEqual((response.status_code, body['code']), (403, 'ineligible'))
        self.assertIn('18', body['detail'])
        self.assertEqual(body['onboarding']['next_action'], 'ineligible')
        self.assertEqual(body['onboarding']['links']['continue'], reverse('onboarding'))
        self.client.force_login(self.user)
        self.assertRedirects(
            self.client.get('/dashboard/'), reverse('onboarding'), fetch_redirect_response=False,
        )

    def test_unknown_eligibility_is_blocked_too(self):
        self.assertEqual(self.api.get('/api/habits/').json()['code'], 'onboarding_required')

    def test_a_user_whose_completion_no_longer_holds_is_blocked_again(self):
        onboard(self.user)
        self.assertEqual(self.api.get('/api/goals/').status_code, 200)
        ProfileService(self.user).answer('eligibility.adult_confirmed', False)
        self.assertEqual(self.api.get('/api/goals/').json()['code'], 'ineligible')


class JwtTests(TestCase):
    def test_a_token_holder_is_held_to_the_same_rule(self):
        user = make_user()
        adult(user)
        response = bearer(user).get('/api/goals/')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'onboarding_required'))
        self.assertEqual(bearer(user).get(reverse('api_onboarding_state')).status_code, 200)
        onboard(user)
        self.assertEqual(bearer(user).get('/api/goals/').status_code, 200)

    def test_the_token_decides_who_is_acting_not_a_cookie_that_happens_to_be_present(self):
        finished, unfinished = make_user(), make_user()
        onboard(finished)
        client = APIClient()
        client.force_login(finished)
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(unfinished).access_token}')
        self.assertEqual(client.get('/api/goals/').status_code, 403)

        client.force_login(unfinished)
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(finished).access_token}')
        self.assertEqual(client.get('/api/goals/').status_code, 200)

    def test_a_bad_token_gets_the_usual_401_not_an_onboarding_answer(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer not-a-real-token')
        self.assertEqual(client.get('/api/goals/').status_code, 401)
        finished = make_user()
        onboard(finished)
        client.force_login(finished)
        self.assertEqual(client.get('/api/goals/').status_code, 401)


class SignInRoutingTests(TestCase):
    PASSWORD = 'a-Strong-pass-phrase-77'

    def make(self, finished=False):
        user = make_user()
        user.set_password(self.PASSWORD)
        user.save()
        if finished:
            onboard(user)
        return user

    def sign_in(self, user, **extra):
        return self.client.post(
            reverse('login'), {'email': user.email, 'password': self.PASSWORD, **extra},
        )

    def test_someone_who_has_not_finished_lands_in_onboarding(self):
        response = self.sign_in(self.make())
        self.assertRedirects(response, reverse('onboarding'), fetch_redirect_response=False)

    def test_they_resume_the_conversation_when_there_is_one(self):
        user = self.make()
        adult(user)
        OnboardingChat.start(user)
        self.assertRedirects(self.sign_in(user), reverse('onboarding_chat'), fetch_redirect_response=False)

    def test_someone_who_has_finished_goes_to_the_dashboard_or_where_they_were_going(self):
        user = self.make(finished=True)
        self.assertRedirects(self.sign_in(user), reverse('dashboard'), fetch_redirect_response=False)
        self.client.logout()
        self.assertRedirects(self.sign_in(user, next='/goals/'), '/goals/', fetch_redirect_response=False)

    def test_a_requested_page_is_kept_for_after_onboarding(self):
        user = self.make()
        self.sign_in(user, next='/goals/')
        onboard(user)
        self.assertEqual(self.client.get(reverse('onboarding_done')).context['destination'], '/goals/')

    def test_unsafe_next_values_are_ignored(self):
        user = self.make(finished=True)
        # Not just other sites: anything that is not an absolute path on this site, including
        # bare words that Django's redirect() would try to resolve as a URL name.
        for bad in ('https://evil.example/', '//evil.example/x', 'javascript:alert(1)', '/login/',
                    'x', 'login', 'foo bar', 'a/b', '?x=1', '#frag', '/\\evil.example'):
            with self.subTest(next=bad):
                self.client.logout()
                response = self.sign_in(user, next=bad)
                self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)

    def test_a_signed_in_visitor_with_an_unsafe_next_is_sent_on_rather_than_failing(self):
        self.client.force_login(self.make(finished=True))
        for bad in ('x', 'foo bar', '?x=1', '#frag', 'login'):
            with self.subTest(next=bad):
                response = self.client.get(reverse('login'), {'next': bad})
                self.assertRedirects(response, reverse('dashboard'), fetch_redirect_response=False)

    def test_the_login_page_carries_a_safe_next_through_the_form(self):
        page = self.client.get(reverse('login'), {'next': '/goals/'})
        self.assertContains(page, 'name="next" value="/goals/"')
        page = self.client.get(reverse('login'), {'next': 'https://evil.example/'})
        self.assertNotContains(page, 'evil.example')

    def test_a_blank_password_never_signs_anyone_in(self):
        user = make_user()  # created without a usable password
        user.set_password('')
        user.save()
        response = self.client.post(reverse('login'), {'email': user.email, 'password': ''})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid email or password')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_a_signed_in_visitor_to_the_login_page_is_sent_on(self):
        user = self.make()
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse('login')), reverse('onboarding'), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('register')), reverse('onboarding'), fetch_redirect_response=False)


class RegistrationTests(TestCase):
    GOOD = 'a-Strong-pass-phrase-77'

    def register(self, **fields):
        data = {'email': 'new@example.com', 'password1': self.GOOD, 'password2': self.GOOD}
        data.update(fields)
        return self.client.post(reverse('register'), data)

    def test_registering_signs_in_with_the_chosen_password_and_starts_onboarding(self):
        response = self.register()
        self.assertRedirects(response, reverse('onboarding'), fetch_redirect_response=False)
        user = User.objects.get(email='new@example.com')
        self.assertTrue(user.check_password(self.GOOD))
        self.assertFalse(user.check_password(''))
        self.assertEqual(self.client.get('/dashboard/')['Location'], reverse('onboarding'))

    def test_bad_passwords_are_explained_and_create_nothing(self):
        for fields, message in (
            ({'password1': '', 'password2': ''}, 'too short'),
            ({'password1': 'short', 'password2': 'short'}, 'too short'),
            ({'password1': 'password123', 'password2': 'password123'}, 'too common'),
            ({'password2': 'different-one-1234'}, 'do not match'),
            ({'email': ''}, 'email'),
            ({'email': 'not-an-email'}, 'valid email'),
        ):
            with self.subTest(fields=fields):
                response = self.register(**fields)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, message)
        self.assertFalse(User.objects.filter(email__in=['new@example.com', 'not-an-email']).exists())

    def test_an_existing_email_is_refused_and_the_form_keeps_what_was_typed(self):
        existing = make_user('taken')
        response = self.register(email=existing.email)
        self.assertContains(response, 'already exists')
        self.assertContains(response, f'value="{existing.email}"')


class AuthApiTests(TestCase):
    def test_register_and_login_say_where_the_user_stands(self):
        api = APIClient()
        body = {'email': 'api@example.com', 'password': 'a-Strong-pass-phrase-77',
                'password_confirm': 'a-Strong-pass-phrase-77'}
        created = api.post(reverse('api_register'), body, format='json')
        self.assertEqual(created.status_code, 201)
        info = created.json()['onboarding']
        self.assertEqual((info['status'], info['complete'], info['next_action']),
                         ('not_started', False, 'confirm_eligibility'))
        self.assertEqual(info['links']['continue'], reverse('onboarding'))

        logged_in = api.post(reverse('api_login'), {'email': body['email'], 'password': body['password']}, format='json')
        self.assertEqual(logged_in.status_code, 200)
        self.assertFalse(logged_in.json()['onboarding']['complete'])

    def test_authentication_endpoints_work_for_someone_who_has_not_finished(self):
        user = make_user()
        refresh = RefreshToken.for_user(user)
        api = APIClient()
        self.assertEqual(api.post(reverse('api_token_refresh'), {'refresh': str(refresh)}, format='json').status_code, 200)
        api.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')
        self.assertEqual(api.post(reverse('api_logout')).status_code, 200)


class PerRequestCacheTests(TestCase):
    def test_the_decision_is_computed_once_per_request(self):
        user = make_user()
        onboard(user)
        self.client.force_login(user)
        for path in ('/dashboard/', reverse('profile')):
            with self.subTest(path=path), mock.patch.object(
                ProfileService, 'is_onboarded', autospec=True, side_effect=ProfileService.is_onboarded,
            ) as spy:
                self.assertEqual(self.client.get(path).status_code, 200)
                # The gate and the navigation (context processor) share one answer.
                self.assertEqual(spy.call_count, 1)
