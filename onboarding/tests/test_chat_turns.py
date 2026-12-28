"""The onboarding chat's turns are safe to repeat: keyed, served one at a time, and explicit
about failure. (The mechanism is shared with the mentor chat: see mentor/turns.py.)"""
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from mentor import turns
from mentor.models import ChatTurn, Conversation, Message
from onboarding.chat import OnboardingChat
from onboarding.errors import BadTurn, ProviderUnavailable, TurnConflict, TurnInProgress
from onboarding.llm import ProviderError

from .helpers import FakeModel, make_user, tool_call, use_model
from .test_chat import NO_PROVIDER, ChatTestCase

KEY = 'turn-key-0001'
OTHER_KEY = 'turn-key-0002'
NAME = 'communication.preferred_name'
CHAT = reverse('api_onboarding_chat')
CONVERSATION = reverse('api_onboarding_conversation')


class KeyedTurnTests(ChatTestCase):
    def setUp(self):
        super().setUp()
        self.adult()

    def answer_name(self, key=None, value='Asha'):
        payload = {'action': 'answer', 'field_id': NAME, 'value': value}
        if key:
            payload['turn_key'] = key
        return self.chat.handle(payload)

    def test_repeating_a_keyed_turn_replays_it_instead_of_applying_it_twice(self):
        first = self.answer_name(KEY)
        before = self.state_snapshot()

        again = self.answer_name(KEY)

        self.assertTrue(again['replayed'])
        self.assertEqual([m['id'] for m in again['messages']], [m['id'] for m in first['messages']])
        self.assertEqual(again['saved'], first['saved'])
        self.assertEqual(again['ui'], self.chat.state()['ui'], 'drawn from where the chat is now')
        self.assertEqual(self.state_snapshot(), before, 'nothing was applied or written again')
        self.assertEqual(ChatTurn.objects.filter(client_key=KEY).count(), 1)

    def test_without_a_key_a_repeat_is_still_refused_as_a_conflict(self):
        self.answer_name()
        with self.assertRaises(TurnConflict):
            self.answer_name()

    def test_a_replay_keeps_what_the_turn_could_not_use(self):
        self.turn(action='skip')  # the name; now on the required timezone
        payload = {'action': 'answer', 'field_id': 'communication.timezone', 'value': 'Mars/Base',
                   'turn_key': KEY}
        first = self.chat.handle(payload)
        self.assertEqual([r['field_id'] for r in first['rejected']], ['communication.timezone'])

        again = self.chat.handle(payload)

        self.assertTrue(again['replayed'])
        self.assertEqual(again['rejected'], first['rejected'])
        self.assertNotIn('Mars', str(again['rejected']), 'the refusal never repeats the value')

    def test_a_provider_failure_is_recorded_and_the_same_key_can_be_sent_again(self):
        self.model.reads = [ProviderError('Timeout'), [tool_call(NAME, 'Asha')]]
        payload = {'action': 'message', 'text': 'Call me Asha', 'turn_key': KEY}
        before = self.state_snapshot()

        with self.assertRaises(ProviderUnavailable):
            self.chat.handle(payload)

        turn = ChatTurn.objects.get(client_key=KEY)
        self.assertEqual((turn.status, turn.error_code, turn.attempts), ('failed', 'provider_unavailable', 1))
        self.assertEqual(self.state_snapshot(), before, 'nothing was saved and nothing was invented')

        result = self.chat.handle(payload)

        self.assertEqual(result['saved'], [NAME])
        turn.refresh_from_db()
        self.assertEqual((turn.status, turn.attempts), ('completed', 2))
        self.assertEqual(
            Message.objects.filter(conversation=self.chat.conversation, role='user', content='Call me Asha').count(), 1)

    def test_a_conflict_is_recorded_as_a_failed_turn_and_changes_nothing(self):
        self.answer_name(KEY)
        before = self.state_snapshot()
        with self.assertRaises(TurnConflict):
            self.chat.handle({'action': 'answer', 'field_id': NAME, 'value': 'Other', 'turn_key': OTHER_KEY})
        turn = ChatTurn.objects.get(client_key=OTHER_KEY)
        self.assertEqual((turn.status, turn.error_code), ('failed', 'turn_conflict'))
        self.assertEqual(self.state_snapshot(), before)

    def test_turns_are_served_one_at_a_time(self):
        turns.begin(self.chat.conversation, 'other-turn-01')
        before = self.state_snapshot()
        for key in (KEY, 'other-turn-01'):
            with self.subTest(key=key), self.assertRaises(TurnInProgress) as caught:
                self.answer_name(key)
            self.assertEqual(caught.exception.code, 'turn_in_progress')
        self.assertEqual(self.state_snapshot(), before)
        self.assertEqual(self.model.calls, [])

    def test_a_turn_stuck_in_flight_is_recovered_so_the_conversation_is_not_blocked(self):
        turns.begin(self.chat.conversation, 'stuck-turn-01')
        ChatTurn.objects.update(updated_at=timezone.now() - timedelta(minutes=10))

        self.answer_name(KEY)

        stuck = ChatTurn.objects.get(client_key='stuck-turn-01')
        self.assertEqual((stuck.status, stuck.error_code), ('failed', 'interrupted'))
        self.assertEqual(ChatTurn.objects.get(client_key=KEY).status, 'completed')

    def test_every_turn_is_recorded_even_without_a_key(self):
        self.answer_name()
        turn = ChatTurn.objects.latest('id')
        self.assertEqual((turn.status, turn.attempts), ('completed', 1))
        self.assertTrue(turns.is_valid_turn_key(turn.client_key))
        self.assertEqual((turn.user_message.role, turn.assistant_message.role), ('user', 'assistant'))

    def test_the_key_must_be_well_formed(self):
        before = ChatTurn.objects.count()
        for key in ('short', 'has space 12345', 5, ['abcdefgh'], '', 'x' * 65):
            with self.subTest(key=key), self.assertRaises(BadTurn):
                self.chat.handle({'action': 'answer', 'field_id': NAME, 'value': 'A', 'turn_key': key})
        self.assertEqual(ChatTurn.objects.count(), before, 'a malformed turn is refused before it is recorded')

    def test_declaring_under_18_leaves_no_turn_record_behind_with_the_deleted_chat(self):
        self.chat.handle({'action': 'eligibility', 'adult': False, 'turn_key': KEY})
        self.assertFalse(ChatTurn.objects.exists())
        self.assertFalse(Conversation.objects.exists())


@NO_PROVIDER
class KeyedTurnApiTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.model = use_model(self)
        self.api.post(CONVERSATION)

    def turn(self, **payload):
        return self.api.post(CHAT, payload, format='json')

    def test_sending_a_turn_again_is_a_200_replay_with_the_same_messages(self):
        first = self.turn(action='eligibility', adult=True, turn_key=KEY)
        again = self.turn(action='eligibility', adult=True, turn_key=KEY)
        self.assertEqual((first.status_code, again.status_code), (200, 200))
        self.assertTrue(again.json()['replayed'])
        self.assertEqual([m['id'] for m in again.json()['messages']], [m['id'] for m in first.json()['messages']])
        self.assertEqual(Message.objects.filter(conversation__user=self.user, role='user').count(), 1)

    def test_a_turn_in_flight_is_a_409_with_a_code_the_client_can_act_on(self):
        self.turn(action='eligibility', adult=True)
        turns.begin(Conversation.objects.get(user=self.user), 'other-turn-01')
        response = self.turn(action='answer', field_id=NAME, value='Asha', turn_key=KEY)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_in_progress'))
        self.assertIn('still working', response.json()['detail'])
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_a_malformed_key_is_a_400(self):
        response = self.turn(action='eligibility', adult=True, turn_key='nope')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_turn'))

    def test_a_provider_failure_is_still_a_502_and_the_retry_with_the_key_succeeds(self):
        self.turn(action='eligibility', adult=True)
        self.model.reads = [ProviderError('Timeout'), [tool_call(NAME, 'Asha')]]
        payload = {'action': 'message', 'text': 'Call me Asha', 'turn_key': KEY}
        failed = self.turn(**payload)
        self.assertEqual((failed.status_code, failed.json()['code']), (502, 'provider_unavailable'))
        retried = self.turn(**payload)
        self.assertEqual((retried.status_code, retried.json()['saved']), (200, [NAME]))


@NO_PROVIDER
class NoTransactionAroundTheProviderTests(TransactionTestCase):
    def test_the_onboarding_provider_calls_run_outside_any_transaction(self):
        atomic = []

        class Spy(FakeModel):
            def __call__(self, messages, **kwargs):
                atomic.append(connection.in_atomic_block)
                return super().__call__(messages, **kwargs)

        user = make_user()
        chat, _ = OnboardingChat.start(user)
        chat.handle({'action': 'eligibility', 'adult': True})
        model = use_model(self, Spy(reads=[[tool_call(NAME, 'Asha')]]))

        result = chat.handle({'action': 'message', 'text': 'Call me Asha', 'turn_key': KEY})

        self.assertEqual(result['saved'], [NAME])
        self.assertEqual(len(model.calls), 2, 'the reading of the reply, then the acknowledgement')
        self.assertEqual(atomic, [False, False])
