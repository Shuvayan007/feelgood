"""Delivering a chat turn: serialised, idempotent, explicit about failure, safe to retry."""
from datetime import timedelta
from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.llm import ProviderError
from memory.tests.helpers import (
    FakeProvider, make_user, onboard, use_provider, use_recording_model,
)

from . import turns
from .models import ChatTurn, Conversation, Message
from .orchestrator import DEFAULT_REPLY, MentorOrchestrator
from .services import GREETING, create_conversation

KEY = 'turn-key-0001'
OTHER_KEY = 'turn-key-0002'
TEXT = 'I like evening walks. Any plan ideas?'


def age(seconds, **filters):
    """Make pending turns look as if their attempt began ``seconds`` ago."""
    ChatTurn.objects.filter(**filters).update(updated_at=timezone.now() - timedelta(seconds=seconds))


class TurnTestCase(TestCase):
    def setUp(self):
        self.model = use_recording_model(self)
        self.provider = use_provider(self)
        self.user = make_user()
        onboard(self.user)
        self.client.force_login(self.user)
        self.conversation, _ = create_conversation(self.user)

    def post(self, text=TEXT, key=KEY, conversation=None, **extra):
        body = {'content': text, 'conversation_id': (conversation or self.conversation).pk, **extra}
        if key is not None:
            body['turn_key'] = key
        return self.client.post(reverse('api_chat'), body, content_type='application/json')

    def roles(self):
        return [m.role for m in self.conversation.messages.all()]


class DeliveryTests(TurnTestCase):
    def test_a_turn_is_recorded_with_both_messages_and_completes(self):
        response = self.post()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        turn = ChatTurn.objects.get()
        self.assertEqual((turn.status, turn.attempts, turn.client_key, turn.error_code),
                         ('completed', 1, KEY, ''))
        self.assertEqual((turn.user_message.content, turn.assistant_message.content), (TEXT, 'Happy to help.'))
        self.assertEqual(body['turn'], {
            'key': KEY, 'status': 'completed', 'attempts': 1, 'error_code': None, 'retryable': False,
        })
        self.assertEqual(
            (body['replayed'], body['message']['id'], body['user_message']['id']),
            (False, turn.assistant_message_id, turn.user_message_id),
        )
        self.assertEqual(self.roles(), ['assistant', 'user', 'assistant'], 'greeting, message, reply')

    def test_the_same_key_again_replays_the_reply_and_does_nothing_else(self):
        first = self.post().json()
        before = (len(self.model.sent), len(self.provider.calls), Message.objects.count())
        self.assertGreater(before[1], 0, 'the first send did remember-and-summarise work')

        again = self.post()

        self.assertEqual(again.status_code, 200)
        body = again.json()
        self.assertEqual((body['replayed'], body['message']['id']), (True, first['message']['id']))
        self.assertEqual(
            (len(self.model.sent), len(self.provider.calls), Message.objects.count()), before,
            'no second provider call, no second message, no second remembering',
        )
        self.assertEqual(ChatTurn.objects.count(), 1)

    def test_the_orchestrator_is_told_which_message_it_is_answering(self):
        calls = []
        real = MentorOrchestrator.process_message

        def spy(orchestrator, message, conversation_id=None, message_id=None):
            calls.append((message, conversation_id, message_id))
            return real(orchestrator, message, conversation_id=conversation_id, message_id=message_id)

        with mock.patch.object(MentorOrchestrator, 'process_message', new=spy):
            body = self.post().json()
        self.assertEqual(calls, [(TEXT, self.conversation.pk, body['user_message']['id'])])

    def test_a_key_cannot_stand_for_a_different_message(self):
        self.post()
        response = self.post('Something else entirely, please')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_key_reused'))
        self.assertEqual(Message.objects.filter(role='user').count(), 1)

    def test_a_turn_without_a_key_is_recorded_but_each_send_is_its_own_turn(self):
        first, second = self.post(key=None), self.post(key=None)
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        keys = list(ChatTurn.objects.values_list('client_key', flat=True))
        self.assertEqual(len(set(keys)), 2)
        self.assertTrue(all(turns.is_valid_turn_key(k) for k in keys))
        self.assertEqual(Message.objects.filter(role='user').count(), 2, 'no key, so no way to know it was a repeat')

    def test_the_greeting_is_never_repeated_by_any_of_it(self):
        self.model.script = [ProviderError('Timeout')]
        self.post()
        self.post()
        self.post()
        self.assertEqual(Message.objects.filter(conversation=self.conversation, content=GREETING).count(), 1)
        self.assertEqual(Message.objects.filter(conversation=self.conversation).first().content, GREETING)

    def test_an_empty_reply_from_the_model_is_never_stored_as_a_blank_message(self):
        self.model.script = ['   ']
        body = self.post().json()
        self.assertEqual(body['message']['content'], DEFAULT_REPLY)

    def test_a_reply_that_is_only_a_tool_call_is_answered_not_a_server_error(self):
        self.model.script = [{'content': None, 'tool_calls': [{'name': 'get_user_goals', 'arguments': {}}]}]
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['message']['content'], DEFAULT_REPLY)
        self.assertEqual(ChatTurn.objects.get().status, ChatTurn.Status.COMPLETED)
        self.assertFalse(Message.objects.filter(conversation=self.conversation, content__isnull=True).exists())


class FailureAndRetryTests(TurnTestCase):
    def test_a_provider_failure_is_an_explicit_failed_turn_and_nothing_is_invented(self):
        self.model.script = [ProviderError('Timeout')]
        response = self.post()
        self.assertEqual(response.status_code, 502)
        body = response.json()
        self.assertEqual((body['code'], body['retryable']), ('provider_unavailable', True))
        self.assertEqual(body['turn'], {
            'key': KEY, 'status': 'failed', 'attempts': 1, 'error_code': 'provider_unavailable',
            'retryable': True,
        })
        self.assertEqual(body['user_message']['content'], TEXT, 'the message is kept')
        self.assertIn('saved', body['detail'])
        self.assertEqual(self.roles(), ['assistant', 'user'], 'no reply was made up')
        self.assertEqual(self.provider.calls, [], 'nothing is remembered or summarised for a failed turn')

    def test_trying_again_with_the_same_key_reuses_the_message_and_answers_once(self):
        self.model.script = [ProviderError('Timeout')]
        self.post()

        response = self.post()

        self.assertEqual(response.status_code, 201)
        turn = ChatTurn.objects.get()
        self.assertEqual((turn.status, turn.attempts, turn.error_code), ('completed', 2, ''))
        self.assertEqual(self.roles(), ['assistant', 'user', 'assistant'])
        first, second = self.model.sent
        self.assertEqual(first, second, 'the model saw the same conversation both times')
        self.assertEqual(second[-1], {'role': 'user', 'content': TEXT}, 'with the message once, last')
        self.assertEqual(sum(m['content'] == TEXT for m in second), 1)

    def test_it_can_fail_again_and_still_not_duplicate_anything(self):
        self.model.script = [ProviderError('Timeout'), ProviderError('Timeout')]
        self.post()
        response = self.post()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()['turn']['attempts'], 2)
        self.assertEqual(self.roles(), ['assistant', 'user'])

    def test_an_unexpected_error_also_fails_the_turn_and_never_logs_the_message(self):
        self.model.script = [RuntimeError(f'boom: {TEXT}')]
        with self.assertLogs(level='DEBUG') as logs:
            response = self.post()
        self.assertEqual(response.status_code, 500)
        body = response.json()
        self.assertEqual((body['code'], body['retryable'], body['turn']['error_code']),
                         ('internal_error', True, 'internal_error'))
        self.assertNotIn(TEXT, ' '.join(logs.output))
        self.assertNotIn('boom', ' '.join(logs.output))
        self.assertIn('chat.turn.error error=RuntimeError', ' '.join(logs.output))
        self.assertEqual(self.roles(), ['assistant', 'user'])

    def test_a_failure_log_line_never_contains_the_message(self):
        self.model.script = [ProviderError('Timeout')]
        with self.assertLogs(level='DEBUG') as logs:
            self.post()
        self.assertNotIn(TEXT, ' '.join(logs.output))
        self.assertIn('chat.turn.failed code=provider_unavailable', ' '.join(logs.output))

    def test_an_older_failed_turn_cannot_be_retried_once_a_newer_message_exists(self):
        self.model.script = [ProviderError('Timeout')]
        self.post(key=KEY)
        self.assertEqual(self.post('A different message, sent later', key=OTHER_KEY).status_code, 201)

        response = self.post(key=KEY)

        self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_superseded'))
        self.assertEqual(ChatTurn.objects.get(client_key=KEY).status, 'failed')
        self.assertEqual(Message.objects.filter(role='user', content=TEXT).count(), 1)

    def test_a_failure_with_one_key_does_not_block_a_new_message(self):
        self.model.script = [ProviderError('Timeout')]
        self.post(key=KEY)
        self.assertEqual(self.post('Let me ask something else', key=OTHER_KEY).status_code, 201)


class SerialisationTests(TurnTestCase):
    def test_a_send_is_refused_while_another_is_in_flight(self):
        turns.begin(self.conversation, OTHER_KEY, content='the first message, still being answered')
        before = Message.objects.count()

        response = self.post()

        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertEqual((body['code'], body['retryable']), ('turn_in_progress', True))
        self.assertEqual(response['Retry-After'], '3')
        self.assertEqual((Message.objects.count(), self.model.sent, self.provider.calls), (before, [], []))

    def test_sending_the_turn_that_is_in_flight_again_is_refused_too(self):
        turns.begin(self.conversation, KEY, content=TEXT)
        response = self.post()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_in_progress'))
        self.assertEqual(Message.objects.filter(role='user').count(), 1)
        self.assertEqual(self.model.sent, [])

    def test_the_database_allows_one_turn_in_flight_and_one_turn_per_key(self):
        ChatTurn.objects.create(conversation=self.conversation, client_key='aaaaaaaa')
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChatTurn.objects.create(conversation=self.conversation, client_key='bbbbbbbb')
        ChatTurn.objects.update(status='completed')
        ChatTurn.objects.create(conversation=self.conversation, client_key='bbbbbbbb', status='failed')
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChatTurn.objects.create(conversation=self.conversation, client_key='aaaaaaaa', status='failed')
        other, _ = create_conversation(self.user)
        ChatTurn.objects.create(conversation=other, client_key='aaaaaaaa')  # keys are per conversation

    def test_a_request_that_loses_a_race_on_the_index_is_told_so(self):
        ChatTurn.objects.create(conversation=self.conversation, client_key='competitor-01')
        real = turns._begin
        calls = []

        def first_pass_hits_the_index(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise IntegrityError('UNIQUE constraint failed')
            return real(*args, **kwargs)

        with mock.patch.object(turns, '_begin', side_effect=first_pass_hits_the_index):
            with self.assertRaises(turns.TurnInProgress):
                turns.begin(self.conversation, KEY, content=TEXT)
        self.assertEqual(len(calls), 2, 'it looked again, and saw the winner')
        self.assertFalse(Message.objects.filter(content=TEXT).exists())

    def test_a_request_that_loses_a_race_for_its_own_key_gets_the_winners_reply(self):
        winner = self.post().json()
        real = turns._begin
        calls = []

        def first_pass_hits_the_index(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise IntegrityError('UNIQUE constraint failed')
            return real(*args, **kwargs)

        with mock.patch.object(turns, '_begin', side_effect=first_pass_hits_the_index):
            begun = turns.begin(self.conversation, KEY, content=TEXT)
        self.assertTrue(begun.replay)
        self.assertEqual(begun.turn.assistant_message_id, winner['message']['id'])


class InterruptionTests(TurnTestCase):
    def test_a_turn_stuck_in_flight_is_recovered_and_can_be_retried_by_key(self):
        turns.begin(self.conversation, KEY, content=TEXT)
        age(600)

        response = self.post()

        self.assertEqual(response.status_code, 201)
        turn = ChatTurn.objects.get()
        self.assertEqual((turn.status, turn.attempts), ('completed', 2))
        self.assertEqual(Message.objects.filter(role='user').count(), 1, 'the message already existed')

    def test_a_new_message_can_be_sent_once_an_old_turn_is_written_off(self):
        turns.begin(self.conversation, 'stuck-turn-01', content='an old message that never got a reply')
        age(600)

        response = self.post(key=KEY)

        self.assertEqual(response.status_code, 201)
        stuck = ChatTurn.objects.get(client_key='stuck-turn-01')
        self.assertEqual((stuck.status, stuck.error_code), ('failed', 'interrupted'))

    def test_a_turn_that_is_only_slow_is_not_written_off(self):
        turns.begin(self.conversation, 'slow-turn-001', content='a message being answered')
        age(30)
        self.assertEqual(self.post(key=KEY).status_code, 409)
        self.assertEqual(ChatTurn.objects.get(client_key='slow-turn-001').status, 'pending')

    def test_an_attempt_that_lost_the_turn_cannot_save_a_reply_or_mark_it_failed(self):
        first = turns.begin(self.conversation, KEY, content=TEXT)
        age(600)
        turns.recover_interrupted(self.conversation)
        second = turns.begin(self.conversation, KEY, content=TEXT)
        self.assertEqual((second.attempt, second.resumed), (2, True))

        self.assertIsNone(turns.finish_reply(first.turn, first.attempt, 'stale reply'))
        self.assertFalse(turns.fail(first.turn, first.attempt, 'internal_error'))
        reply = turns.finish_reply(second.turn, second.attempt, 'real reply')

        self.assertEqual(reply.content, 'real reply')
        self.assertFalse(Message.objects.filter(content='stale reply').exists())
        self.assertEqual(ChatTurn.objects.get().status, 'completed')

    def test_a_slow_request_that_was_written_off_cannot_add_a_second_reply(self):
        """The first request is still waiting for the provider when it is written off and the
        client's retry (same key) completes. When the slow one finally returns it must not
        add a reply of its own: it answers with the one that exists."""
        outcomes = []
        model = self.model

        def slow_provider(messages, tools=None):
            model.sent.append(messages)
            if not outcomes:
                outcomes.append('first')
                age(600)  # while it waits, it is written off as interrupted...
                outcomes.append(self.post())  # ...and the client's retry completes
                return {'content': 'late reply', 'tool_calls': []}
            return {'content': 'the retry\'s reply', 'tool_calls': []}

        with mock.patch.object(MentorOrchestrator, '_call_llm', new=staticmethod(slow_provider)):
            slow = self.post()

        retry = outcomes[1]
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(slow.status_code, 200)
        self.assertTrue(slow.json()['replayed'])
        self.assertEqual(slow.json()['message']['content'], "the retry's reply")
        replies = Message.objects.filter(conversation=self.conversation, role='assistant').exclude(content=GREETING)
        self.assertEqual([m.content for m in replies], ["the retry's reply"])
        self.assertEqual(ChatTurn.objects.get().attempts, 2)

    def test_a_conversation_deleted_while_the_provider_was_working_gets_a_clear_answer(self):
        def deletes_the_conversation(messages, tools=None):
            Conversation.objects.filter(pk=self.conversation.pk).delete()
            return {'content': 'a reply nobody will read', 'tool_calls': []}

        with mock.patch.object(
            MentorOrchestrator, '_call_llm', new=staticmethod(deletes_the_conversation),
        ):
            response = self.post()

        self.assertEqual((response.status_code, response.json()['code']), (404, 'conversation_gone'))
        self.assertFalse(Message.objects.filter(content='a reply nobody will read').exists())
        self.assertFalse(ChatTurn.objects.exists())


class ValidationTests(TurnTestCase):
    def assert_refused(self, response, code=None):
        self.assertEqual(response.status_code, 400, response.content)
        if code:
            self.assertEqual(response.json()['code'], code)
        self.assertEqual((self.model.sent, self.provider.calls, ChatTurn.objects.count()), ([], [], 0))
        self.assertEqual(self.roles(), ['assistant'])

    def test_the_message_must_be_text(self):
        for content in (None, 5, True, ['a'], {'a': 1}, '', '   \n'):
            with self.subTest(content=content):
                response = self.client.post(
                    reverse('api_chat'), {'content': content, 'conversation_id': self.conversation.pk},
                    content_type='application/json')
                self.assert_refused(response, 'invalid_request')

    def test_an_over_long_message_is_refused_not_cut(self):
        response = self.post('x' * 4001)
        self.assert_refused(response, 'message_too_long')
        self.assertEqual(response.json()['max_length'], 4000)
        self.assertEqual(self.post('x' * 4000).status_code, 201, 'exactly the limit is fine')

    def test_the_turn_key_must_be_well_formed(self):
        for key in ('short', 'has space 1234', 'x' * 65, 'bad/char/12345', 12345678, ['abcdefgh'], ''):
            with self.subTest(key=key):
                self.assert_refused(self.post(key=key), 'invalid_request')

    def test_the_conversation_id_must_be_a_number(self):
        for value in ('abc', True, 1.5, [1], {'a': 1}, '1; drop', '9' * 40):
            with self.subTest(value=value):
                response = self.client.post(
                    reverse('api_chat'), {'content': TEXT, 'conversation_id': value},
                    content_type='application/json')
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['code'], 'invalid_request')
        self.assertEqual(ChatTurn.objects.count(), 0)

    def test_the_body_must_be_an_object(self):
        for body in ('[1, 2]', '"text"', '5', 'null'):
            with self.subTest(body=body):
                response = self.client.post(reverse('api_chat'), body, content_type='application/json')
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.model.sent, [])

    def test_someone_elses_conversation_is_not_found_and_nothing_is_recorded(self):
        stranger = make_user('stranger')
        onboard(stranger)
        theirs, _ = create_conversation(stranger)
        response = self.post(conversation=theirs)
        self.assertEqual(response.status_code, 404)
        self.assertEqual((ChatTurn.objects.count(), Message.objects.filter(conversation=theirs).count()), (0, 1))
        self.assertEqual(self.model.sent, [])

    def test_a_first_message_creates_its_conversation_once_even_when_repeated(self):
        body = {'content': TEXT, 'creation_key': 'creation-key-1', 'turn_key': KEY}
        first = self.client.post(reverse('api_chat'), body, content_type='application/json')
        again = self.client.post(reverse('api_chat'), body, content_type='application/json')
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.json()['conversation_id'], again.json()['conversation_id'])
        created = Conversation.objects.exclude(pk=self.conversation.pk).get()
        self.assertEqual([m.role for m in created.messages.all()], ['assistant', 'user', 'assistant'])


class TurnStatusTests(TurnTestCase):
    def url(self, key=KEY, conversation=None):
        return reverse('api_chat_turn', args=[(conversation or self.conversation).pk, key])

    def test_a_finished_turn_reports_its_reply(self):
        first = self.post().json()
        body = self.client.get(self.url()).json()
        self.assertEqual(body['turn']['status'], 'completed')
        self.assertEqual(body['message']['id'], first['message']['id'])
        self.assertEqual(body['user_message']['content'], TEXT)

    def test_a_turn_in_flight_reports_pending_and_a_failed_one_says_it_can_be_retried(self):
        turns.begin(self.conversation, KEY, content=TEXT)
        pending = self.client.get(self.url()).json()
        self.assertEqual((pending['turn']['status'], pending['message']), ('pending', None))
        age(600)
        failed = self.client.get(self.url()).json()
        self.assertEqual(
            (failed['turn']['status'], failed['turn']['error_code'], failed['turn']['retryable']),
            ('failed', 'interrupted', True),
        )

    def test_an_unknown_or_malformed_key_is_not_found(self):
        for key in ('does-not-exist', 'x', 'has space in it'):
            with self.subTest(key=key):
                self.assertEqual(self.client.get(self.url(key)).status_code, 404)

    def test_it_is_owner_scoped_and_needs_a_session(self):
        self.post()
        stranger = make_user('stranger')
        onboard(stranger)
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 401)


class ConversationPageTests(TurnTestCase):
    def page(self):
        return self.client.get(reverse('chat_conversation', args=[self.conversation.pk])).content.decode()

    def test_a_message_without_a_reply_is_called_out_with_what_the_script_needs_to_retry_it(self):
        self.model.script = [ProviderError('Timeout')]
        self.post()
        html = self.page()
        self.assertIn('id="turn-notice"', html)
        self.assertIn(f'data-turn-key="{KEY}"', html)
        self.assertIn('data-turn-status="failed"', html)
        self.assertIn('has not had a reply yet', html)

    def test_a_turn_in_flight_says_it_is_being_answered(self):
        turns.begin(self.conversation, KEY, content=TEXT)
        html = self.page()
        self.assertIn('data-turn-status="pending"', html)
        self.assertIn('still being answered', html)

    def test_a_stuck_turn_is_shown_as_failed_so_it_can_be_retried(self):
        turns.begin(self.conversation, KEY, content=TEXT)
        age(600)
        self.assertIn('data-turn-status="failed"', self.page())

    def test_nothing_is_shown_when_the_latest_message_was_answered(self):
        self.model.script = [ProviderError('Timeout')]
        self.post(key=KEY)
        self.post('Something else', key=OTHER_KEY)
        self.assertNotIn('turn-notice', self.page())

    def test_the_message_text_cannot_break_out_of_the_attribute(self):
        turns.begin(self.conversation, KEY, content='"><script>alert(1)</script>')
        html = self.page()
        self.assertNotIn('<script>alert(1)</script>', html)

    def test_the_onboarding_record_has_no_message_box(self):
        record, _ = Conversation.objects.get_or_create(
            user=self.user, purpose='onboarding', is_active=False)
        html = self.client.get(reverse('chat_conversation', args=[record.pk])).content.decode()
        self.assertNotIn('id="chat-form"', html)
        self.assertIn('kept as a record', html)
        self.assertIn('id="chat-messages"', html)

    def test_a_failed_onboarding_turn_is_not_offered_for_retry_on_the_record(self):
        record, _ = Conversation.objects.get_or_create(
            user=self.user, purpose='onboarding', is_active=False)
        ChatTurn.objects.create(conversation=record, client_key='onboarding-turn-1', status='failed',
                                error_code='provider_unavailable')
        html = self.client.get(reverse('chat_conversation', args=[record.pk])).content.decode()
        self.assertNotIn('turn-notice', html)

    def test_a_normal_conversation_has_a_labelled_box_a_log_and_a_status_line(self):
        html = self.page()
        self.assertIn('role="log"', html)
        self.assertIn('id="chat-status"', html)
        self.assertIn('for="chat-input"', html)
        self.assertIn('maxlength="4000"', html)


class NoTransactionAroundTheProviderTests(TransactionTestCase):
    def test_the_mentor_provider_call_runs_outside_any_transaction(self):
        user = make_user()
        onboard(user)
        conversation, _ = create_conversation(user)
        seen = []

        def spy(messages, tools=None):
            seen.append(connection.in_atomic_block)
            return {'content': 'a reply', 'tool_calls': []}

        self.client.force_login(user)
        with mock.patch.object(MentorOrchestrator, '_call_llm', new=staticmethod(spy)), \
                mock.patch('core.llm.complete', new=FakeProvider()):
            response = self.client.post(
                reverse('api_chat'),
                {'content': TEXT, 'conversation_id': conversation.pk, 'turn_key': KEY},
                content_type='application/json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(seen, [False])
        self.assertEqual(ChatTurn.objects.get().status, 'completed')
