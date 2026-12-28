"""The chat endpoint with the real orchestrator: the reply comes first, and remembering and
summarising happen after it and can never get in its way."""
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from core.llm import ProviderError
from memory import services as memory_services
from memory.models import ConversationSummary, MemoryEntry
from memory.tests.helpers import (
    SUMMARY_TEXT, conversation_with, item, make_user, numbered, onboard, use_provider,
    use_recording_model,
)

from .models import Conversation, Message
from .orchestrator import MentorOrchestrator
from .services import GREETING

SAID = 'I always train after work on Tuesdays'


class ChatTurnTests(TestCase):
    def setUp(self):
        self.model = use_recording_model(self)
        self.provider = use_provider(self)
        self.user = make_user()
        onboard(self.user)
        self.client.force_login(self.user)

    def post(self, text, conversation=None):
        payload = {'content': text}
        if conversation is not None:
            payload['conversation_id'] = conversation.pk
        return self.client.post(reverse('api_chat'), payload, content_type='application/json')

    def remember_reply(self, content='Trains after work on Tuesdays', evidence=SAID):
        self.provider.memory_replies = [[item(content, evidence)]]

    def test_the_history_is_sent_once_and_the_reply_is_saved(self):
        conversation, _ = conversation_with(self.user, numbered(6))
        response = self.post('message 6', conversation)
        self.assertEqual(response.status_code, 201)
        sent = self.model.sent[-1]
        self.assertEqual([m['content'] for m in sent[1:]], numbered(7))
        self.assertEqual(sum(m['content'] == 'message 6' for m in sent), 1)
        replies = Message.objects.filter(conversation=conversation).order_by('created_at', 'id')
        self.assertEqual([m.role for m in replies][-2:], ['user', 'assistant'])
        self.assertEqual(response.json()['message']['content'], 'Happy to help.')

    def test_a_new_conversation_starts_with_its_greeting_which_the_model_sees_first(self):
        response = self.post('Hello there, I would like some help')
        self.assertEqual(response.status_code, 201)
        sent = self.model.sent[-1]
        self.assertEqual([m['role'] for m in sent], ['system', 'assistant', 'user'])
        self.assertEqual(sent[1]['content'], GREETING)

    def test_what_the_user_said_is_remembered_with_its_provenance(self):
        conversation, _ = conversation_with(self.user, numbered(2))
        self.remember_reply()
        self.post(SAID, conversation)
        entry = MemoryEntry.objects.get()
        said = Message.objects.get(conversation=conversation, content=SAID)
        self.assertEqual(
            (entry.content, entry.source_conversation_id, entry.source_message_id, entry.verification),
            ('Trains after work on Tuesdays', conversation.pk, said.pk, 'checked'),
        )
        self.assertEqual(said.role, Message.Role.USER, "never the mentor's own words")

    def test_the_reply_is_saved_before_remembering_starts(self):
        conversation, _ = conversation_with(self.user, numbered(2))
        seen = {}
        real = memory_services.remember_from_message

        def spy(user, conversation, message):
            seen['replies'] = conversation.messages.filter(role=Message.Role.ASSISTANT).count()
            return real(user, conversation, message)

        before = conversation.messages.filter(role=Message.Role.ASSISTANT).count()
        with mock.patch.object(memory_services, 'remember_from_message', side_effect=spy):
            self.post(SAID, conversation)
        self.assertEqual(seen['replies'], before + 1)

    def test_a_provider_failure_while_remembering_leaves_the_reply_alone(self):
        conversation, _ = conversation_with(self.user, numbered(2))
        self.provider.memory_replies = [ProviderError('Timeout')]
        response = self.post(SAID, conversation)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['message']['content'], 'Happy to help.')
        self.assertFalse(MemoryEntry.objects.exists())
        self.assertEqual(conversation.messages.count(), 4)

    def test_any_error_after_the_reply_is_swallowed_and_logged_without_content(self):
        conversation, _ = conversation_with(self.user, numbered(2))
        with mock.patch.object(memory_services, 'remember_from_message', side_effect=RuntimeError(SAID)):
            with self.assertLogs('mentor.orchestrator', level='WARNING') as logged:
                response = self.post(SAID, conversation)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(logged.output, ['WARNING:mentor.orchestrator:mentor.after_turn.failed error=RuntimeError'])
        self.assertEqual(conversation.messages.filter(role=Message.Role.ASSISTANT).count(), 2)

    def test_a_long_conversation_is_summarised_after_the_reply_and_the_summary_is_used_next(self):
        conversation, messages = conversation_with(self.user, numbered(30))
        self.post('message 30', conversation)
        summary = ConversationSummary.objects.get(conversation=conversation)
        self.assertEqual(summary.message_count, 24, '32 messages less the newest 8, kept verbatim')
        self.assertEqual(summary.messages_covered_to, messages[23].pk)
        self.assertEqual(len(self.provider.summary_calls), 1)

        self.post('and one more thing', conversation)
        system, *rest = self.model.sent[-1]
        self.assertIn(SUMMARY_TEXT, system['content'])
        contents = [m['content'] for m in rest]
        self.assertFalse(set(numbered(24)) & set(contents), 'what the summary covers is not repeated')
        self.assertEqual(contents[:6], [f'message {i}' for i in range(24, 30)])
        self.assertEqual(contents[-1], 'and one more thing')

    def test_a_short_conversation_is_not_summarised(self):
        conversation, _ = conversation_with(self.user, numbered(10))
        self.post('message 10', conversation)
        self.assertEqual(self.provider.summary_calls, [])
        self.assertFalse(ConversationSummary.objects.exists())

    def test_someone_elses_conversation_is_refused_before_anything_runs(self):
        stranger = make_user('stranger')
        onboard(stranger)
        theirs, _ = conversation_with(stranger, numbered(2))
        response = self.post('hello', theirs)
        self.assertEqual(response.status_code, 404)
        self.assertEqual((self.model.sent, self.provider.calls), ([], []))
        self.assertEqual(theirs.messages.count(), 2)

    def test_an_onboarding_transcript_is_a_record_that_chat_cannot_add_to(self):
        conversation, _ = conversation_with(
            self.user, [f'My answer {i} about my health' for i in range(30)],
            purpose=Conversation.Purpose.ONBOARDING)
        response = self.post('Thanks for that', conversation)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conversation_read_only'))
        self.assertEqual((self.model.sent, self.provider.calls), ([], []))
        self.assertEqual(conversation.messages.count(), 30)
        self.assertFalse(MemoryEntry.objects.exists() or ConversationSummary.objects.exists())

    def test_a_blank_message_does_nothing(self):
        response = self.post('   ')
        self.assertEqual(response.status_code, 400)
        self.assertEqual((self.model.sent, self.provider.calls), ([], []))
        self.assertFalse(Conversation.objects.filter(user=self.user).exists())

    def test_no_provider_call_carries_stored_sensitive_answers_or_anyone_elses_data(self):
        """One turn that triggers every provider call (the reply, remembering, summarising)
        for a user with sensitive answers on file, in a world with another user's data."""
        from .test_context import EXTRA_ANSWERS, onboard_with

        patient = make_user('patient')
        onboard_with(patient, EXTRA_ANSWERS)
        self.client.force_login(patient)
        conversation, _ = conversation_with(patient, numbered(30))
        stranger = make_user('stranger')
        onboard(stranger)
        theirs, _ = conversation_with(stranger, ['stranger-secret-phrase about a knee', 'noted'])
        from memory.tests.helpers import checked_memory
        checked_memory(stranger, 'Stranger memory phrase about evenings')
        checked_memory(patient, 'Likes evening walks')

        self.post('Can you help me plan my evenings around my training?', conversation)

        self.assertEqual(len(self.model.sent), 1)
        self.assertGreaterEqual(len(self.provider.extraction_calls), 1, 'remembering ran')
        self.assertGreaterEqual(len(self.provider.summary_calls), 1, 'summarising ran')
        everything = ' '.join(str(payload) for payload in (
            self.model.sent, [c['messages'] for c in self.provider.calls]))
        for private in ('peanuts', '82.5', 'Allergies', 'Weight', 'Stress', 'high',
                        'stranger-secret-phrase', 'Stranger memory phrase', patient.email, stranger.email):
            self.assertNotIn(private, everything, private)
        self.assertIn('Asha', everything, 'the preferred name is the kind of thing that is sent')
        self.assertIn('Likes evening walks', everything, 'and the user\'s own memory')


class AfterTurnOwnershipTests(TestCase):
    """``after_turn`` is handed ids, so it checks whose they are before it reads or writes."""

    def setUp(self):
        self.provider = use_provider(self)
        self.owner, self.stranger = make_user(), make_user()
        # Long enough to be summarised, with a user message worth remembering first.
        self.conversation, self.messages = conversation_with(self.owner, [SAID, *numbered(30)])
        self.provider.memory_replies = [[item('Trains after work on Tuesdays', SAID)]]

    def test_someone_else_cannot_make_it_work_on_this_conversation(self):
        MentorOrchestrator(self.stranger).after_turn(self.conversation.pk, self.messages[0].pk)
        self.assertEqual(self.provider.calls, [])
        self.assertFalse(MemoryEntry.objects.exists() or ConversationSummary.objects.exists())

    def test_it_will_not_take_a_message_from_another_conversation(self):
        other, [theirs] = conversation_with(self.owner, [SAID])
        MentorOrchestrator(self.owner).after_turn(self.conversation.pk, theirs.pk)
        self.assertEqual(self.provider.calls, [])
        self.assertFalse(MemoryEntry.objects.exists())

    def test_the_owner_with_the_right_ids_does_get_the_work_done(self):
        MentorOrchestrator(self.owner).after_turn(self.conversation.pk, self.messages[0].pk)
        self.assertEqual(MemoryEntry.objects.get().source_conversation, self.conversation)
        self.assertTrue(ConversationSummary.objects.filter(conversation=self.conversation).exists())
