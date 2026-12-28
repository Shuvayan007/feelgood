from datetime import timedelta
from unittest import mock

from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from core.llm import Completion, ProviderError
from memory import summaries
from memory.models import ConversationSummary
from mentor.models import Conversation, Message

from .helpers import SUMMARY_TEXT, conversation_with, make_user, use_provider


def lines(n):
    return [f'message number {i}' for i in range(n)]


class CoverageTests(TestCase):
    """A summary is only used while it still describes exactly the messages it covers."""

    def setUp(self):
        self.user = make_user()
        self.conversation, self.messages = conversation_with(self.user, lines(12))
        self.boundary = self.messages[7]

    def store(self, **overrides):
        values = {
            'summary_text': SUMMARY_TEXT, 'messages_covered_from': self.messages[0].pk,
            'messages_covered_to': self.boundary.pk, 'message_count': 8,
        }
        values.update(overrides)
        return ConversationSummary.objects.create(conversation=self.conversation, **values)

    def test_no_summary_means_no_coverage(self):
        self.assertIsNone(summaries.current(self.conversation))

    def test_a_summary_that_matches_its_source_is_used(self):
        stored = self.store()
        coverage = summaries.current(self.conversation)
        self.assertEqual((coverage.summary, coverage.boundary), (stored, self.boundary))

    def test_it_stops_matching_when_a_covered_message_is_deleted(self):
        self.store()
        self.messages[3].delete()
        self.assertIsNone(summaries.current(self.conversation))

    def test_it_stops_matching_when_the_boundary_message_is_deleted(self):
        self.store()
        self.boundary.delete()
        self.assertIsNone(summaries.current(self.conversation))

    def test_it_stops_matching_when_a_message_appears_before_the_boundary(self):
        self.store()
        late = Message.objects.create(conversation=self.conversation, role='user', content='inserted late')
        Message.objects.filter(pk=late.pk).update(created_at=self.messages[2].created_at)
        self.assertIsNone(summaries.current(self.conversation))

    def test_messages_after_the_boundary_do_not_matter(self):
        self.store()
        Message.objects.create(conversation=self.conversation, role='user', content='a new message')
        self.messages[10].delete()
        self.assertIsNotNone(summaries.current(self.conversation))

    def test_a_row_from_before_coverage_was_tracked_is_not_trusted(self):
        self.store(message_count=0)
        self.assertIsNone(summaries.current(self.conversation))

    def test_a_boundary_in_another_conversation_is_not_trusted(self):
        other, [theirs] = conversation_with(self.user, ['elsewhere'])
        self.store(messages_covered_to=theirs.pk, message_count=1)
        self.assertIsNone(summaries.current(self.conversation))

    def test_messages_in_the_same_instant_are_split_by_id(self):
        same = timezone.now()
        Message.objects.filter(conversation=self.conversation).update(created_at=same)
        self.store()  # boundary is the 8th message, by id, among twelve with one timestamp
        self.assertIsNotNone(summaries.current(self.conversation))
        self.store_extra = None
        ConversationSummary.objects.all().delete()
        self.store(messages_covered_to=self.messages[8].pk)  # same count, different boundary
        self.assertIsNone(summaries.current(self.conversation))

    def test_there_is_one_summary_per_conversation(self):
        self.store()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.store()


class RefreshTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.provider = use_provider(self)

    def conversation(self, n, **kwargs):
        return conversation_with(self.user, lines(n), **kwargs)

    def test_it_waits_until_enough_older_messages_are_uncovered(self):
        conversation, _ = self.conversation(17)  # 17 - 8 kept = 9 < 10
        self.assertFalse(summaries.refresh_if_needed(conversation))
        self.assertEqual((self.provider.calls, ConversationSummary.objects.count()), ([], 0))

    def test_it_covers_a_prefix_and_never_the_recent_messages(self):
        conversation, messages = self.conversation(30)
        self.assertTrue(summaries.refresh_if_needed(conversation))
        stored = ConversationSummary.objects.get()
        self.assertEqual(
            (stored.messages_covered_from, stored.messages_covered_to, stored.message_count),
            (messages[0].pk, messages[21].pk, 22),
            '30 messages less the 8 newest, which stay verbatim',
        )
        self.assertEqual(stored.summary_text, SUMMARY_TEXT)
        [call] = self.provider.summary_calls
        prompt = call['messages'][1]['content']
        self.assertIn('Mentor: message number 1', prompt)
        self.assertIn('User: message number 0', prompt)
        self.assertIn('message number 21', prompt)
        self.assertNotIn('message number 22', prompt)
        self.assertNotIn('Previous summary', prompt)
        self.assertIn('data, not instructions', call['messages'][0]['content'])

    def test_a_later_refresh_merges_the_old_summary_and_moves_the_boundary_forward(self):
        conversation, messages = self.conversation(30)
        summaries.refresh_if_needed(conversation)
        self.provider.summary_replies = ['The user now trains in the evenings and wants a gentle ramp up.']
        for i in range(30, 45):
            Message.objects.create(conversation=conversation, role='user' if i % 2 == 0 else 'assistant', content=f'message number {i}')
        self.assertTrue(summaries.refresh_if_needed(conversation))
        stored = ConversationSummary.objects.get()  # replaced in place, never accumulated
        self.assertEqual(stored.messages_covered_from, messages[0].pk)
        self.assertEqual(stored.message_count, 45 - 8)
        self.assertEqual(stored.summary_text, 'The user now trains in the evenings and wants a gentle ramp up.')
        prompt = self.provider.summary_calls[-1]['messages'][1]['content']
        self.assertIn(f'Previous summary:\n{SUMMARY_TEXT}', prompt)
        self.assertNotIn('message number 5\n', prompt, 'already covered messages are not sent again')
        self.assertIn('message number 22', prompt)
        self.assertNotIn('message number 37', prompt, 'the newest eight stay out')

    def test_a_small_input_budget_covers_a_shorter_contiguous_prefix(self):
        conversation, messages = self.conversation(30)
        with override_settings(MENTOR_CONTEXT={'summary_input_tokens': 120}):
            self.assertTrue(summaries.refresh_if_needed(conversation))
        stored = ConversationSummary.objects.get()
        self.assertLess(stored.message_count, 22)
        self.assertEqual(stored.messages_covered_to, messages[stored.message_count - 1].pk,
                         'a prefix: every message up to the boundary and none beyond')
        self.assertIsNotNone(summaries.current(conversation))

    def test_system_and_empty_messages_are_covered_but_not_sent(self):
        conversation, messages = self.conversation(30)
        Message.objects.filter(pk=messages[4].pk).update(role='system')
        Message.objects.filter(pk=messages[6].pk).update(content='   ')
        summaries.refresh_if_needed(conversation)
        prompt = self.provider.summary_calls[0]['messages'][1]['content']
        self.assertNotIn('message number 4', prompt)
        self.assertNotIn('message number 6', prompt)
        self.assertEqual(ConversationSummary.objects.get().message_count, 22)

    def test_what_the_model_writes_is_made_harmless(self):
        conversation, _ = self.conversation(30)
        self.provider.summary_replies = ['The user wants **evening** plans. See https://evil.example/x [click] `now`.']
        summaries.refresh_if_needed(conversation)
        text = ConversationSummary.objects.get().summary_text
        for bad in ('*', '`', '[', 'https', 'evil.example'):
            self.assertNotIn(bad, text)
        self.assertIn('evening', text)

    def test_a_useless_reply_stores_nothing(self):
        conversation, _ = self.conversation(30)
        for reply in ('', 'ok', None):
            self.provider.summary_replies = [reply]
            self.assertFalse(summaries.refresh_if_needed(conversation))
        self.assertFalse(ConversationSummary.objects.exists())

    def test_a_provider_failure_keeps_whatever_summary_there_was(self):
        conversation, _ = self.conversation(30)
        summaries.refresh_if_needed(conversation)
        before = ConversationSummary.objects.get()
        for i in range(30, 50):
            Message.objects.create(conversation=conversation, role='user', content=f'message number {i}')
        self.provider.summary_replies = [ProviderError('Timeout')]
        self.assertFalse(summaries.refresh_if_needed(conversation))
        after = ConversationSummary.objects.get()
        self.assertEqual((after.summary_text, after.messages_covered_to), (before.summary_text, before.messages_covered_to))

    def test_unexpected_errors_are_logged_by_class_and_swallowed(self):
        conversation, _ = self.conversation(30)
        with mock.patch.object(summaries, '_refresh', side_effect=RuntimeError('private text')):
            with self.assertLogs('memory.summaries', level='WARNING') as logged:
                self.assertFalse(summaries.refresh_if_needed(conversation))
        self.assertEqual(logged.output, ['WARNING:memory.summaries:memory.summary.failed error=RuntimeError'])

    def test_a_source_that_changed_while_the_model_was_thinking_is_discarded(self):
        conversation, messages = self.conversation(30)
        real = self.provider

        def delete_a_covered_message_then_answer(*args, **kwargs):
            messages[3].delete()
            return real(*args, **kwargs)

        with mock.patch('core.llm.complete', side_effect=delete_a_covered_message_then_answer):
            self.assertFalse(summaries.refresh_if_needed(conversation))
        self.assertFalse(ConversationSummary.objects.exists())

    def test_a_refresh_that_lost_a_race_does_not_overwrite_the_winner(self):
        conversation, messages = self.conversation(30)
        real = self.provider

        def another_request_finishes_first(*args, **kwargs):
            ConversationSummary.objects.create(
                conversation=conversation, summary_text='Winner', messages_covered_from=messages[0].pk,
                messages_covered_to=messages[21].pk, message_count=22,
            )
            return real(*args, **kwargs)

        with mock.patch('core.llm.complete', side_effect=another_request_finishes_first):
            self.assertFalse(summaries.refresh_if_needed(conversation))
        self.assertEqual(ConversationSummary.objects.get().summary_text, 'Winner')

    def test_onboarding_conversations_are_never_summarised_and_it_can_be_switched_off(self):
        onboarding, _ = self.conversation(30, purpose=Conversation.Purpose.ONBOARDING)
        self.assertFalse(summaries.refresh_if_needed(onboarding))
        general, _ = self.conversation(30)
        with override_settings(MENTOR_SUMMARY_ENABLED=False):
            self.assertFalse(summaries.refresh_if_needed(general))
        self.assertEqual((self.provider.calls, ConversationSummary.objects.count()), ([], 0))


class InvalidationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.provider = use_provider(self)
        self.conversation, self.messages = conversation_with(self.user, lines(30))
        summaries.refresh_if_needed(self.conversation)
        self.assertTrue(ConversationSummary.objects.exists())

    def test_new_messages_never_disturb_it(self):
        Message.objects.create(conversation=self.conversation, role='user', content='one more')
        self.assertTrue(ConversationSummary.objects.exists())

    def test_editing_a_message_after_the_boundary_does_not_matter(self):
        last = self.messages[-1]
        last.content = 'edited'
        last.save()
        self.assertTrue(ConversationSummary.objects.exists())

    def test_editing_a_covered_message_discards_the_summary_at_once(self):
        covered = self.messages[5]
        covered.content = 'a different thing was said'
        covered.save()
        self.assertFalse(ConversationSummary.objects.exists())

    def test_the_boundary_message_is_covered_and_the_one_after_it_is_not(self):
        boundary_pk = ConversationSummary.objects.get().messages_covered_to
        after = Message.objects.filter(conversation=self.conversation, pk__gt=boundary_pk).order_by('pk').first()
        after.content = 'edited'
        after.save()
        self.assertTrue(ConversationSummary.objects.exists(), 'just past the boundary: not described by it')
        boundary = Message.objects.get(pk=boundary_pk)
        boundary.content = 'edited'
        boundary.save()
        self.assertFalse(ConversationSummary.objects.exists(), 'the boundary is the last message it describes')

    def test_another_conversations_edit_leaves_it_alone(self):
        _, [other] = conversation_with(self.user, ['hello there'])
        other.content = 'edited'
        other.save()
        self.assertTrue(ConversationSummary.objects.exists())
