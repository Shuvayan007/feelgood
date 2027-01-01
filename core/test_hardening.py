"""Protections that apply to every request: size, caching, CSRF, cookies, release checks, logs."""
import json
import logging
from unittest import mock

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from core import checks
from mentor.models import Conversation, Message
from memory.tests.helpers import make_user, onboard, use_provider, use_recording_model
from onboarding.models import ProfileAnswer


def onboarded_user(prefix='user'):
    user = make_user(prefix)
    onboard(user)
    return user


class RequestSizeTests(TestCase):
    def setUp(self):
        self.user = onboarded_user()
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(user=self.user)

    def post(self, url, body, **extra):
        return self.client.post(url, body, content_type='application/json', **extra)

    @override_settings(REQUEST_MAX_BYTES=2000)
    def test_an_oversized_api_request_is_refused_before_anything_reads_it(self):
        body = json.dumps({'content': 'x' * 5000, 'conversation_id': self.conversation.pk})
        with mock.patch('mentor.views.MentorOrchestrator') as orchestrator:
            response = self.post(reverse('api_chat'), body)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json(), {
            'detail': 'The request is too large.', 'code': 'payload_too_large', 'max_bytes': 2000,
        })
        orchestrator.assert_not_called()
        self.assertFalse(Message.objects.filter(conversation=self.conversation).exists())

    @override_settings(REQUEST_MAX_BYTES=2000)
    def test_the_limit_covers_every_api_and_page_not_just_chat(self):
        big = json.dumps({'status': 'confirmed', 'value': 'x' * 5000})
        for url in (reverse('api_onboarding_answer', args=['communication.preferred_name']),
                    reverse('api_profile'), reverse('goals_api:goal-list')):
            with self.subTest(url=url):
                self.assertEqual(self.client.generic('PUT', url, big, content_type='application/json').status_code, 413)
        page = self.client.post(reverse('profile'), {'display_name': 'x' * 5000})
        self.assertEqual((page.status_code, page['Content-Type']), (413, 'text/plain'))

    @override_settings(REQUEST_MAX_BYTES=2000)
    def test_a_request_just_under_the_limit_is_accepted(self):
        with mock.patch('mentor.views.MentorOrchestrator') as orchestrator:
            orchestrator.return_value.process_message.return_value = {'response': 'ok'}
            response = self.post(reverse('api_chat'), {'content': 'x' * 1000, 'conversation_id': self.conversation.pk})
        self.assertEqual(response.status_code, 201)

    def test_the_default_limit_is_generous_for_real_use_and_small_for_abuse(self):
        from django.conf import settings
        self.assertGreaterEqual(settings.REQUEST_MAX_BYTES, 64 * 1024)
        self.assertLessEqual(settings.REQUEST_MAX_BYTES, 1024 * 1024)
        self.assertEqual(settings.DATA_UPLOAD_MAX_MEMORY_SIZE, settings.REQUEST_MAX_BYTES)

    def test_a_malformed_content_length_is_not_a_crash(self):
        response = self.client.get(reverse('chat'), CONTENT_LENGTH='not-a-number')
        self.assertEqual(response.status_code, 200)


class NoStoreTests(TestCase):
    def setUp(self):
        self.user = onboarded_user()

    def test_api_responses_are_never_cached(self):
        self.client.force_login(self.user)
        for url in (reverse('api_conversations'), reverse('memory_api:memory-list'),
                    reverse('api_profile'), reverse('goals_api:goal-list')):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url)['Cache-Control'], 'no-store')

    def test_an_error_response_is_not_cached_either(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/api/mentor/conversations/999999/messages/')['Cache-Control'], 'no-store')
        self.client.logout()
        self.assertEqual(self.client.get(reverse('api_conversations'))['Cache-Control'], 'no-store')

    def test_signed_in_pages_are_never_cached(self):
        self.client.force_login(self.user)
        for url in (reverse('chat'), reverse('dashboard'), reverse('profile')):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url)['Cache-Control'], 'no-store')

    def test_a_view_that_sets_its_own_policy_keeps_it(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('api_onboarding_state'))
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_public_pages_are_left_alone(self):
        self.assertNotIn('Cache-Control', self.client.get(reverse('login')))

    def test_a_bearer_token_request_is_covered_too(self):
        token = str(AccessToken.for_user(self.user))
        response = APIClient().get(reverse('api_conversations'), HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual((response.status_code, response['Cache-Control']), (200, 'no-store'))


class CsrfTests(TestCase):
    """Browsers authenticate with a session cookie, which makes every state-changing request
    forgeable from another site unless the CSRF token is required. Bearer-token clients are
    not at risk (the token is not sent automatically) and are not asked for it."""

    def setUp(self):
        self.user = onboarded_user()
        self.browser = Client(enforce_csrf_checks=True)
        self.browser.force_login(self.user)
        self.conversation = Conversation.objects.create(user=self.user)
        Message.objects.create(conversation=self.conversation, role='assistant', content='hello')

    def csrf_token(self):
        response = self.browser.get(reverse('chat'))
        return response.cookies['csrftoken'].value

    def test_unsafe_requests_without_the_token_are_refused_and_change_nothing(self):
        body = {'content': 'hello there friend', 'conversation_id': self.conversation.pk}
        cases = [
            ('post', reverse('api_chat'), body),
            ('post', reverse('api_conversations'), {'creation_key': 'creation-key-1'}),
            ('post', reverse('api_check_in'), {'creation_key': 'creation-key-2'}),
            ('delete', reverse('api_conversation_delete', args=[self.conversation.pk]), None),
            ('put', reverse('api_onboarding_answer', args=['communication.preferred_name']),
             {'status': 'confirmed', 'value': 'Eve'}),
            ('put', reverse('api_profile'), {'display_name': 'Eve'}),
            ('post', reverse('goals_api:goal-list'), {'title': 'x', 'category': 'fitness', 'time_horizon': 'short'}),
        ]
        for method, url, payload in cases:
            with self.subTest(method=method, url=url):
                client = getattr(self.browser, method)
                response = client(url, payload, content_type='application/json') if payload is not None else client(url)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.conversation.messages.count(), 1)
        self.assertTrue(Conversation.objects.filter(pk=self.conversation.pk).exists())
        self.assertNotEqual(
            ProfileAnswer.objects.get(user=self.user, field_id='communication.preferred_name').value, 'Eve')

    def test_with_the_token_the_same_requests_work(self):
        token = self.csrf_token()
        with mock.patch('mentor.views.MentorOrchestrator') as orchestrator:
            orchestrator.return_value.process_message.return_value = {'response': 'ok'}
            response = self.browser.post(
                reverse('api_chat'), {'content': 'hello there friend', 'conversation_id': self.conversation.pk},
                content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201)

    def test_a_wrong_token_is_refused(self):
        self.csrf_token()
        response = self.browser.post(
            reverse('api_conversations'), {'creation_key': 'creation-key-1'},
            content_type='application/json', HTTP_X_CSRFTOKEN='not-the-token')
        self.assertEqual(response.status_code, 403)

    def test_the_chat_pages_hand_out_the_token_the_scripts_read(self):
        for url in (reverse('chat'), reverse('chat_conversation', args=[self.conversation.pk])):
            with self.subTest(url=url):
                fresh = Client()
                fresh.force_login(self.user)  # signing in this way sets no CSRF cookie of its own
                self.assertIn('csrftoken', fresh.get(url).cookies)

    def test_bearer_token_clients_are_not_asked_for_a_csrf_token(self):
        token = str(AccessToken.for_user(self.user))
        response = APIClient(enforce_csrf_checks=True).post(
            reverse('api_conversations'), {'creation_key': 'creation-key-3'}, format='json',
            HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(response.status_code, 201)

    def test_page_forms_need_the_token_too(self):
        response = self.browser.post(reverse('profile'), {'display_name': 'Eve'})
        self.assertEqual(response.status_code, 403)


class ReleaseCheckTests(TestCase):
    def ids(self, **overrides):
        with override_settings(**overrides):
            return [w.id for w in checks.release_prerequisites(None)]

    def test_the_privacy_review_is_reported_until_it_is_recorded(self):
        self.assertIn('feelgood.W001', self.ids(PRIVACY_REVIEW_COMPLETED=False))
        self.assertNotIn('feelgood.W001', self.ids(PRIVACY_REVIEW_COMPLETED=True))

    def test_a_switched_off_gate_is_reported(self):
        self.assertIn('feelgood.W002', self.ids(ONBOARDING_GATE_ENABLED=False))
        self.assertNotIn('feelgood.W002', self.ids(ONBOARDING_GATE_ENABLED=True))

    def test_a_provider_endpoint_that_is_not_https_is_reported(self):
        self.assertIn('feelgood.W003', self.ids(AZURE_OPENAI_ENDPOINT='http://models.example/v1'))
        self.assertNotIn('feelgood.W003', self.ids(AZURE_OPENAI_ENDPOINT='https://models.example/v1'))
        self.assertNotIn('feelgood.W003', self.ids(AZURE_OPENAI_ENDPOINT=''))
        self.assertIn('feelgood.W003', self.ids(
            AZURE_OPENAI_ENDPOINT='https://models.example/v1', AZURE_OPENAI_HEAVY_ENDPOINT='http://heavy.example/v1'))

    def test_the_warnings_say_what_to_do_and_never_block(self):
        with override_settings(PRIVACY_REVIEW_COMPLETED=False, ONBOARDING_GATE_ENABLED=False):
            warnings = checks.release_prerequisites(None)
        self.assertTrue(all(w.hint and w.level < 40 for w in warnings), 'warnings only, each with a hint')
        text = ' '.join(w.hint for w in warnings)
        self.assertIn('Consent collection is deliberately not built', text)

    def test_they_run_with_the_deployment_checks_only(self):
        from django.core.checks.registry import registry
        self.assertIn(checks.release_prerequisites, registry.deployment_checks)
        from io import StringIO
        out = StringIO()
        call_command('check', stdout=out)  # an ordinary check stays quiet
        self.assertNotIn('feelgood.W001', out.getvalue())


class SensitiveContentIsNeverLoggedTests(TestCase):
    """A representative walk through the paths that log, with recognisable private text in
    every message and answer. No log record may contain any of it."""

    SECRETS = ('peanut allergy', 'my knee surgery', 'secret-diagnosis-xyz')

    def setUp(self):
        self.model = use_recording_model(self)
        self.provider = use_provider(self)
        self.user = onboarded_user()
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(user=self.user)

    def post(self, text, key):
        return self.client.post(
            reverse('api_chat'),
            {'content': text, 'conversation_id': self.conversation.pk, 'turn_key': key},
            content_type='application/json')

    def test_chat_failures_and_successes_log_no_message_text(self):
        from core.llm import ProviderError
        with self.assertLogs(level='DEBUG') as logs:
            self.model.script = [ProviderError('Timeout'), RuntimeError('mentions peanut allergy')]
            self.post('I have a peanut allergy and secret-diagnosis-xyz', 'turn-key-0001')    # provider failure
            self.post('I have a peanut allergy and secret-diagnosis-xyz', 'turn-key-0001')    # unexpected error
            self.post('I have a peanut allergy and secret-diagnosis-xyz', 'turn-key-0001')    # success
            self.client.delete(reverse('api_conversation_delete', args=[self.conversation.pk]))
        output = ' '.join(logs.output)
        self.assertTrue(output, 'something was logged')
        for secret in self.SECRETS:
            self.assertNotIn(secret, output)

    def test_onboarding_answers_never_reach_a_log(self):
        service_logs = logging.getLogger('onboarding')
        with self.assertLogs(service_logs, level='DEBUG') as logs:
            service_logs.info('sentinel')  # assertLogs needs at least one record
            fresh = make_user('fresh')
            onboard(fresh)
        for secret in ('Asia/Kolkata', 'build_muscle', 'vegetarian'):
            self.assertNotIn(secret, ' '.join(logs.output))


class ProviderLoggingTests(TestCase):
    def test_provider_failures_log_only_the_error_class(self):
        from core import llm
        with override_settings(AZURE_OPENAI_ENDPOINT='https://models.example/v1', AZURE_OPENAI_API_KEY='k'):
            with mock.patch('openai.OpenAI') as client, self.assertLogs('core.llm', level='WARNING') as logs:
                client.return_value.chat.completions.create.side_effect = RuntimeError('prompt: peanut allergy')
                with self.assertRaises(llm.ProviderError):
                    llm.complete([{'role': 'user', 'content': 'peanut allergy'}])
        self.assertEqual(logs.output, ['WARNING:core.llm:llm.failed error=RuntimeError'])
        self.assertNotIn('peanut', str(logs.output))


@override_settings(
    AZURE_OPENAI_ENDPOINT='https://light.example/v1', AZURE_OPENAI_API_KEY='light-key',
    AZURE_OPENAI_HEAVY_DEPLOYMENT='our-heavy-one', AZURE_OPENAI_HEAVY_ENDPOINT='', AZURE_OPENAI_HEAVY_API_KEY='',
    AZURE_OPENAI_HEAVY_REASONING_EFFORT='', AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS=99,
)
class HeavyModelTests(TestCase):
    """The second model is asked in its own way: what the light one is sent would be refused."""

    def ask(self, content='{"week": []}', finish_reason='stop', refusal=None):
        from core import llm
        message = mock.Mock(content=content, refusal=refusal)
        with mock.patch('openai.OpenAI') as client:
            self.client_made, create = client, client.return_value.chat.completions.create
            create.return_value = mock.Mock(
                choices=[mock.Mock(message=message, finish_reason=finish_reason)], usage=mock.Mock(total_tokens=1234))
            written = llm.write_json([{'role': 'user', 'content': 'peanut allergy'}], name='week', schema={'type': 'object'})
            self.sent = create.call_args.kwargs
        return written

    def test_it_is_asked_the_way_a_reasoning_model_has_to_be(self):
        written = self.ask()
        self.assertEqual((written.data, written.tokens), ({'week': []}, 1234))
        self.assertEqual(self.sent, {
            'model': 'our-heavy-one', 'messages': [{'role': 'user', 'content': 'peanut allergy'}], 'max_completion_tokens': 25_000,
            'response_format': {'type': 'json_schema', 'json_schema': {'name': 'week', 'strict': True, 'schema': {'type': 'object'}}},
        }, 'no temperature, no max_tokens and no tools: it refuses those')
        made_with = self.client_made.call_args.kwargs
        self.assertEqual((made_with['timeout'], made_with['max_retries']), (99, 0), 'one attempt: each is slow and paid for')

    def test_it_shares_the_light_models_resource_unless_it_has_its_own(self):
        self.ask()
        self.assertEqual(self.client_made.call_args.kwargs['base_url'], 'https://light.example/v1')
        self.assertEqual(self.client_made.call_args.kwargs['api_key'], 'light-key')
        with self.settings(AZURE_OPENAI_HEAVY_ENDPOINT='https://heavy.example/v1', AZURE_OPENAI_HEAVY_API_KEY='heavy-key',
                           AZURE_OPENAI_HEAVY_REASONING_EFFORT='low'):
            self.ask()
        self.assertEqual(self.client_made.call_args.kwargs['base_url'], 'https://heavy.example/v1')
        self.assertEqual(self.client_made.call_args.kwargs['api_key'], 'heavy-key')
        self.assertEqual(self.sent['reasoning_effort'], 'low')

    def test_without_a_deployment_or_credentials_there_is_none(self):
        from core import llm
        self.assertTrue(llm.has_heavy_model())
        for missing in ({'AZURE_OPENAI_HEAVY_DEPLOYMENT': ''}, {'AZURE_OPENAI_API_KEY': ''}, {'AZURE_OPENAI_ENDPOINT': ''}):
            with self.subTest(missing=missing), self.settings(**missing):
                self.assertFalse(llm.has_heavy_model())

    def test_half_an_answer_is_no_answer_and_only_the_reason_is_logged(self):
        from core.llm import ProviderError
        for reason, answer in (
            ('Incomplete', {'content': '{"week": [', 'finish_reason': 'length'}), ('Refused', {'content': None, 'refusal': 'about peanuts'}),
            ('Refused', {'content': '', 'finish_reason': 'content_filter'}), ('NotJSON', {'content': 'peanuts for everyone'}),
            ('NotJSON', {'content': '["peanuts"]'}), ('NotJSON', {'content': None}),
        ):
            with self.subTest(reason=reason, answer=answer), self.assertLogs('core.llm', level='WARNING') as logs:
                with self.assertRaisesMessage(ProviderError, reason) as failure:
                    self.ask(**answer)
            self.assertEqual(failure.exception.tokens, 1234, 'it was paid for all the same')
            self.assertEqual(logs.output, [f'WARNING:core.llm:llm.failed error={reason} model=heavy'])


class OfflineTestsTests(TestCase):
    def test_no_test_can_reach_a_real_provider(self):
        from core import llm
        self.assertFalse(llm.has_heavy_model(), 'whatever is in .env')
        with mock.patch('openai.OpenAI') as client:
            for ask in (lambda: llm.complete([]), lambda: llm.write_json([], name='x', schema={})):
                with self.assertRaises(llm.ProviderError):
                    ask()
        client.assert_not_called()


class ProviderTimeoutTests(TestCase):
    """A slow or unreachable provider is a bounded, explicit failure, never a hang."""

    def configured(self):
        return override_settings(AZURE_OPENAI_ENDPOINT='https://models.example/v1', AZURE_OPENAI_API_KEY='k')

    def test_a_timeout_from_the_provider_is_a_provider_error(self):
        import httpx
        from openai import APIConnectionError, APITimeoutError
        from core import llm
        request = httpx.Request('POST', 'https://models.example/v1/chat/completions')
        for failure in (APITimeoutError(request=request), APIConnectionError(request=request)):
            with self.subTest(failure=type(failure).__name__), self.configured(), \
                    mock.patch('openai.OpenAI') as client, self.assertLogs('core.llm', level='WARNING'):
                client.return_value.chat.completions.create.side_effect = failure
                with self.assertRaises(llm.ProviderError) as caught:
                    llm.complete([{'role': 'user', 'content': 'hi'}])
                self.assertEqual(str(caught.exception), type(failure).__name__)

    def test_a_missing_configuration_is_a_provider_error_before_any_request(self):
        from core import llm
        with override_settings(AZURE_OPENAI_ENDPOINT='', AZURE_OPENAI_API_KEY=''), \
                mock.patch('openai.OpenAI') as client:
            with self.assertRaises(llm.ProviderError):
                llm.complete([{'role': 'user', 'content': 'hi'}])
        client.assert_not_called()

    def test_every_call_is_bounded_by_a_timeout(self):
        from core import llm
        with self.configured(), override_settings(LLM_TIMEOUT_SECONDS=7), mock.patch('openai.OpenAI') as client:
            client.return_value.chat.completions.create.return_value = mock.Mock(
                choices=[mock.Mock(message=mock.Mock(content='ok', tool_calls=None))], usage=None)
            llm.complete([{'role': 'user', 'content': 'hi'}])
            llm.complete([{'role': 'user', 'content': 'hi'}], timeout=3)
        timeouts = [call.kwargs['timeout'] for call in client.call_args_list]
        self.assertEqual(timeouts, [7, 3])

    def test_the_mentors_reply_goes_through_the_bounded_wrapper_without_our_private_markers(self):
        from mentor.orchestrator import MentorOrchestrator
        from mentor.tools import MENTOR_TOOLS
        user = make_user()
        with self.configured(), mock.patch('openai.OpenAI') as client:
            create = client.return_value.chat.completions.create
            create.return_value = mock.Mock(
                choices=[mock.Mock(message=mock.Mock(content='a reply', tool_calls=None))], usage=None)
            reply = MentorOrchestrator(user)._call_llm(
                [{'role': 'user', 'content': 'hi'}], tools=MENTOR_TOOLS)
        self.assertEqual(reply, {'content': 'a reply', 'tool_calls': []})
        self.assertEqual(client.call_args.kwargs['timeout'], 30.0)
        sent = create.call_args.kwargs
        self.assertEqual((sent['max_tokens'], sent['temperature']), (800, 0.7))
        self.assertTrue(sent['tools'])
        self.assertTrue(all('permission' not in tool for tool in sent['tools']))

    def test_a_model_that_only_calls_a_tool_still_gives_the_user_a_reply(self):
        from core.llm import Completion, ToolCall
        from mentor.orchestrator import DEFAULT_REPLY, MentorOrchestrator
        user = make_user()
        onboard(user)
        call = ToolCall('get_user_goals', {})
        with mock.patch('core.llm.complete', return_value=Completion(None, (call,), 5)):
            result = MentorOrchestrator(user).process_message('How are my goals going?')
        self.assertEqual(result['response'], DEFAULT_REPLY)
        self.assertEqual(result['tool_calls'], [{'name': 'get_user_goals', 'arguments': {}}])
