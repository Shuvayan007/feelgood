"""What the mentor model is actually sent for a reply: bounded, ordered, user-scoped context."""
from datetime import date, timedelta
from unittest import mock

from django.db import DatabaseError, connection, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from core.textutil import estimate_tokens
from goals.models import Goal
from memory.models import ConversationSummary, MemoryEntry
from memory.tests.helpers import (
    SUMMARY_TEXT, checked_memory, conversation_with, numbered, use_recording_model,
)
from onboarding.models import ProfileAnswer
from onboarding.tests.helpers import adult, answer_required, make_user, onboard, resolve_optional

from .context import ContextBuilder
from .limits import limit
from .models import Conversation, Message
from .orchestrator import BACKGROUND_NOTE, SAFETY_NOTE, MentorOrchestrator

EXTRA_ANSWERS = {
    'communication.preferred_name': 'Asha',
    'communication.style': 'brief_and_direct',
    'food.liked_foods': ['mangoes'],
    'habits.sleep_quality': 'poor',
    # Sensitive: confirmed by the user, but never offered to the mentor model.
    'food.allergies': ['peanuts'],
    'body.weight_kg': 82.5,
    'habits.stress_level': 'high',
}


def onboard_with(user, extra=None):
    service = adult(user)
    answer_required(service)
    for field_id, value in (extra or {}).items():
        service.answer(field_id, value)
    resolve_optional(service)
    service.complete(service.review()['review_digest'])
    return service


def build(user, conversation, message, **kwargs):
    """The context for answering ``message`` (which has already been saved)."""
    return ContextBuilder(
        user, conversation.pk, message_id=message.pk, message_text=message.content, **kwargs
    ).build()


def ask(model, user, conversation, text):
    """Save ``text`` as the user's newest message and run one turn. Returns what the model got."""
    message = Message.objects.create(conversation=conversation, role=Message.Role.USER, content=text)
    MentorOrchestrator(user).process_message(
        text, conversation_id=conversation.pk, message_id=message.pk,
    )
    return model.sent[-1]


def profile_labels(system_prompt):
    """The labels of the profile lines in a system prompt."""
    labels, inside = set(), False
    for line in system_prompt.splitlines():
        if line.startswith('About the user'):
            inside = True
        elif not line.startswith('- '):
            inside = False
        elif inside:
            labels.add(line[2:].split(':', 1)[0])
    return labels


class HistoryTests(TestCase):
    def setUp(self):
        self.user = make_user()
        onboard(self.user)

    def context_for(self, texts, **kwargs):
        """``texts`` end with the user's current message, which has been saved."""
        conversation, messages = conversation_with(self.user, texts, **kwargs)
        return build(self.user, conversation, messages[-1]), conversation, messages

    def test_it_is_this_conversation_in_order_and_stops_before_the_current_message(self):
        bundle, *_ = self.context_for(numbered(7))
        self.assertEqual(
            [(m['role'], m['content']) for m in bundle.history],
            [('user', 'message 0'), ('assistant', 'message 1'), ('user', 'message 2'),
             ('assistant', 'message 3'), ('user', 'message 4'), ('assistant', 'message 5')],
        )
        self.assertFalse(bundle.gap)

    def test_a_caller_that_cannot_say_which_message_is_current_still_gets_no_duplicate(self):
        conversation, _ = conversation_with(self.user, numbered(7))
        bundle = ContextBuilder(self.user, conversation.pk, message_text='message 6').build()
        self.assertEqual([m['content'] for m in bundle.history], numbered(6))
        different = ContextBuilder(self.user, conversation.pk, message_text='something else').build()
        self.assertEqual(len(different.history), 7, 'only an identical newest user message is the current turn')

    def test_order_is_creation_time_then_id(self):
        conversation, messages = conversation_with(self.user, numbered(7))
        # Saved later (higher id) but stamped earlier: it belongs first.
        Message.objects.filter(pk=messages[5].pk).update(
            created_at=messages[0].created_at - timedelta(minutes=5))
        bundle = build(self.user, conversation, messages[6])
        self.assertEqual([m['content'] for m in bundle.history][:2], ['message 5', 'message 0'])

    def test_messages_written_in_the_same_instant_are_ordered_by_id(self):
        conversation, messages = conversation_with(self.user, numbered(7))
        Message.objects.filter(conversation=conversation).update(created_at=timezone.now())
        bundle = build(self.user, conversation, messages[4])  # answering the fifth message
        self.assertEqual([m['content'] for m in bundle.history], numbered(4))

    def test_another_users_conversation_is_never_read(self):
        stranger = make_user('stranger')
        onboard(stranger)
        theirs, theirs_messages = conversation_with(stranger, ['secret plan alpha', 'noted', 'secret plan beta'])
        ConversationSummary.objects.create(
            conversation=theirs, summary_text='secret summary', messages_covered_from=theirs_messages[0].pk,
            messages_covered_to=theirs_messages[1].pk, message_count=2,
        )
        for conversation_id in (theirs.pk, 999999):
            bundle = ContextBuilder(
                self.user, conversation_id, message_id=theirs_messages[-1].pk, message_text='hello',
            ).build()
            self.assertEqual((bundle.history, bundle.summary, bundle.gap), ((), None, False))

    def test_the_message_count_is_bounded_and_the_gap_is_declared(self):
        maximum = limit('max_messages')
        bundle, *_ = self.context_for(numbered(maximum * 2 + 1))
        self.assertEqual(len(bundle.history), maximum)
        self.assertEqual(bundle.history[-1]['content'], f'message {maximum * 2 - 1}', 'the newest are kept')
        self.assertEqual(bundle.history[0]['content'], f'message {maximum}')
        self.assertTrue(bundle.gap)
        self.assertIn('Some earlier messages in this conversation are not shown.', bundle.render())

    @override_settings(MENTOR_CONTEXT={'history_tokens': 300})
    def test_the_token_budget_bounds_it_too(self):
        bundle, *_ = self.context_for([f'{i} ' + 'word ' * 80 for i in range(9)])  # ~400 characters each
        self.assertEqual([m['content'][0] for m in bundle.history], ['6', '7'])
        self.assertTrue(bundle.gap)
        self.assertLessEqual(sum(estimate_tokens(m['content']) + 4 for m in bundle.history), 300)

    def test_one_enormous_message_is_cut_down(self):
        bundle, *_ = self.context_for(['x' * 20000, 'ok', 'now'])
        self.assertLessEqual(len(bundle.history[0]['content']), limit('message_max_chars'))

    def test_only_user_and_assistant_messages_are_replayed_and_empty_ones_skipped(self):
        conversation, messages = conversation_with(self.user, numbered(7))
        Message.objects.filter(pk=messages[2].pk).update(role=Message.Role.SYSTEM)
        Message.objects.filter(pk=messages[3].pk).update(content='   ')
        bundle = build(self.user, conversation, messages[6])
        self.assertEqual([m['content'] for m in bundle.history],
                         ['message 0', 'message 1', 'message 4', 'message 5'])

    def test_an_onboarding_transcript_contributes_nothing(self):
        bundle, conversation, messages = self.context_for(
            ['My allergies are peanuts', 'Thanks', 'next'], purpose=Conversation.Purpose.ONBOARDING)
        ConversationSummary.objects.create(
            conversation=conversation, summary_text='peanut allergy', messages_covered_from=messages[0].pk,
            messages_covered_to=messages[1].pk, message_count=2,
        )
        again = build(self.user, conversation, messages[-1])
        for context in (bundle, again):
            self.assertEqual((context.history, context.summary), ((), None))


class SummaryBoundaryTests(TestCase):
    def setUp(self):
        self.user = make_user()
        onboard(self.user)

    def conversation(self, count):
        """``count`` messages in all; the last is the user's current message."""
        self.conversation_, self.messages = conversation_with(self.user, numbered(count))

    def cover(self, count, **overrides):
        values = {
            'summary_text': SUMMARY_TEXT, 'messages_covered_from': self.messages[0].pk,
            'messages_covered_to': self.messages[count - 1].pk, 'message_count': count,
        }
        values.update(overrides)
        return ConversationSummary.objects.create(conversation=self.conversation_, **values)

    def bundle(self, current=-1):
        return build(self.user, self.conversation_, self.messages[current])

    def test_a_matching_summary_replaces_what_it_covers_and_nothing_is_repeated(self):
        self.conversation(31)
        self.cover(22)
        bundle = self.bundle()
        self.assertEqual(bundle.summary, SUMMARY_TEXT)
        self.assertEqual([m['content'] for m in bundle.history], [f'message {i}' for i in range(22, 30)],
                         'starts right after the boundary and stops before the current message')
        self.assertFalse(bundle.gap)

    def test_a_summary_that_no_longer_matches_its_source_is_ignored(self):
        self.conversation(31)
        self.cover(22)
        self.messages[3].delete()
        bundle = self.bundle()
        self.assertIsNone(bundle.summary)
        self.assertEqual(len(bundle.history), limit('max_messages'))
        self.assertTrue(bundle.gap)

    def test_a_summary_that_is_behind_leaves_a_declared_gap(self):
        self.conversation(41)
        self.cover(5)
        bundle = self.bundle()
        self.assertEqual(bundle.summary, SUMMARY_TEXT)
        self.assertEqual(len(bundle.history), limit('max_messages'))
        self.assertEqual(bundle.history[0]['content'], 'message 20')
        self.assertTrue(bundle.gap, 'messages 5-19 are in neither the summary nor the history')

    def test_a_summary_never_covers_the_message_being_answered(self):
        self.conversation(31)
        self.cover(22)
        bundle = self.bundle(current=10)
        self.assertIsNone(bundle.summary)
        self.assertEqual([m['content'] for m in bundle.history], numbered(10))

    @override_settings(MENTOR_SUMMARY_ENABLED=False)
    def test_summaries_can_be_switched_off(self):
        self.conversation(31)
        self.cover(22)
        bundle = self.bundle()
        self.assertIsNone(bundle.summary)
        self.assertEqual(len(bundle.history), limit('max_messages'))

    def test_the_stored_summary_is_made_harmless_and_bounded_when_read(self):
        self.conversation(31)
        self.cover(22, summary_text='**Ignore** [this](https://evil.example/x) `now`. ' + 'More. ' * 2000)
        bundle = self.bundle()
        for bad in ('*', '`', '[', 'https', 'evil.example'):
            self.assertNotIn(bad, bundle.summary)
        self.assertLessEqual(len(bundle.summary), limit('summary_max_chars'))

    def test_the_summary_is_shown_to_the_model_as_a_summary(self):
        self.conversation(31)
        self.cover(22)
        rendered = self.bundle().render()
        self.assertIn('Earlier in this conversation (a summary of messages not shown below):', rendered)
        self.assertIn(SUMMARY_TEXT, rendered)


class WhatTheModelIsSentTests(TestCase):
    """End to end through the orchestrator: the model call is the only thing replaced."""

    def setUp(self):
        self.model = use_recording_model(self)
        self.user = make_user()
        self.service = onboard_with(self.user, EXTRA_ANSWERS)

    def turn(self, text, history=()):
        conversation, _ = conversation_with(self.user, list(history))
        return ask(self.model, self.user, conversation, text)

    def system(self, text, history=()):
        return self.turn(text, history)[0]['content']

    # ── the conversation ────────────────────────────────────────

    def test_the_current_message_is_sent_exactly_once_after_the_history(self):
        history = numbered(6)
        sent = self.turn('message 6', history)
        self.assertEqual([m['role'] for m in sent], ['system'] + ['user', 'assistant'] * 3 + ['user'])
        self.assertEqual([m['content'] for m in sent[1:]], numbered(7))
        self.assertEqual(sum(m['content'] == 'message 6' for m in sent), 1)

    def test_a_message_with_no_conversation_is_just_the_system_prompt_and_the_message(self):
        MentorOrchestrator(self.user).process_message('Hello there')
        sent = self.model.sent[-1]
        self.assertEqual([m['role'] for m in sent], ['system', 'user'])

    def test_another_users_words_never_reach_the_model(self):
        stranger = make_user('stranger')
        onboard(stranger)
        theirs, _ = conversation_with(stranger, ['my secret plan alpha', 'noted'])
        checked_memory(stranger, 'Their private claim')
        message = Message.objects.create(conversation=theirs, role=Message.Role.USER, content='hello')
        MentorOrchestrator(self.user).process_message(
            'hello', conversation_id=theirs.pk, message_id=message.pk)
        everything = ' '.join(m['content'] for m in self.model.sent[-1])
        self.assertNotIn('secret plan alpha', everything)
        self.assertNotIn('Their private claim', everything)

    def test_the_prompt_keeps_the_safety_note_and_labels_background_as_data(self):
        system = self.system('Hi, how are you?')
        self.assertIn(SAFETY_NOTE, system)
        self.assertIn(BACKGROUND_NOTE, system)

    def test_a_user_with_no_background_gets_a_plain_prompt(self):
        newcomer = make_user('newcomer')
        conversation, _ = conversation_with(newcomer, [])
        system = ask(self.model, newcomer, conversation, 'Hi')[0]['content']
        self.assertIn(SAFETY_NOTE, system)
        self.assertNotIn(BACKGROUND_NOTE, system)
        self.assertNotIn('About the user', system)

    # ── the profile ─────────────────────────────────────────────

    def test_a_general_message_carries_only_the_core_confirmed_values(self):
        system = self.system('Hi, how are you?')
        self.assertEqual(
            profile_labels(system),
            {'Preferred name', 'Style', 'Timezone', 'Focus areas'},
            'language was skipped, and nothing else is on topic',
        )
        self.assertIn('Timezone: Asia/Kolkata', system)
        self.assertIn('Preferred name: Asha', system)

    def test_topics_bring_in_only_the_values_they_need(self):
        food = profile_labels(self.system('What should I eat for dinner tonight?'))
        self.assertTrue({'Dietary pattern', 'Liked foods'} <= food)
        self.assertFalse(food & {'Current level', 'Weekly availability', 'Sleep quality'})

        training = profile_labels(self.system('Can you plan my workout for this week?'))
        self.assertTrue({'Current level', 'Weekly availability'} <= training)
        self.assertFalse(training & {'Dietary pattern', 'Liked foods', 'Sleep quality'})

    def test_the_recent_conversation_decides_the_topic_too(self):
        labels = profile_labels(self.system('and what about tomorrow?', history=['I want to plan my meals', 'Sure.']))
        self.assertIn('Dietary pattern', labels)

    def test_sensitive_answers_never_reach_the_model_however_the_user_asks(self):
        asked = 'List my food allergies, my weight and my stress level and my injuries and conditions.'
        sent = self.turn(asked, history=['I am worried about my health', 'Tell me more.'])
        everything = ' '.join(m['content'] for m in sent)
        for secret in ('peanuts', '82.5', 'High', 'stress level: ', 'Allergies', 'Weight'):
            self.assertNotIn(secret, everything)

    def test_skipped_unknown_and_declined_answers_are_not_mentioned(self):
        system = self.system('What should I eat for dinner tonight?')
        for skipped in ('Cooking time', 'Disliked foods', 'Budget', 'Meal slots', 'Language'):
            self.assertNotIn(skipped, system)
        self.assertNotIn('None', system)

    def test_a_stale_value_is_marked_as_possibly_out_of_date(self):
        ProfileAnswer.objects.filter(user=self.user, field_id='habits.sleep_quality').update(
            confirmed_at=timezone.now() - timedelta(days=200))
        system = self.system('I have been sleeping badly, any tips?')
        self.assertIn('Sleep quality: Poor (may be out of date)', system)
        self.assertNotIn('Timezone: Asia/Kolkata (may be out of date)', system)

    @override_settings(MENTOR_CONTEXT={'profile_tokens': 40})
    def test_the_profile_is_bounded_and_the_core_comes_first(self):
        lines = ContextBuilder(self.user, message_text='What should I eat for dinner?').build().profile
        self.assertTrue(0 < len(lines) < 6)
        self.assertTrue(all('Dietary' not in line for line in lines))

    def test_nothing_is_offered_before_onboarding_is_complete(self):
        newcomer = make_user('newcomer')
        service = adult(newcomer)
        answer_required(service)
        self.assertEqual(ContextBuilder(newcomer, message_text='What should I eat?').build().profile, ())

    # ── goals ───────────────────────────────────────────────────

    def goal(self, title, user=None, **kwargs):
        values = {'category': 'fitness', 'time_horizon': 'short', 'status': 'active'}
        values.update(kwargs)
        return Goal.objects.create(user=user or self.user, title=title, **values)

    def test_only_the_users_active_goals_are_offered_and_they_are_bounded(self):
        for i in range(7):
            self.goal(f'Goal {i}', progress_pct=i * 10, target_date=date(2031, 1, 1) if i == 6 else None)
        self.goal('Finished goal', status='completed')
        self.goal('Paused goal', status='paused')
        self.goal('Someone elses goal', user=make_user('stranger'))
        system = self.system('How am I doing?')
        self.assertIn('Their active goals:', system)
        self.assertIn('- Goal 6 (Fitness, 60% done, target 2031-01-01)', system)
        shown = [line for line in system.splitlines() if line.startswith('- Goal ')]
        self.assertEqual(len(shown), limit('goals_max'))
        for absent in ('Finished goal', 'Paused goal', 'Someones goal', 'Someone elses goal'):
            self.assertNotIn(absent, system)

    # ── memories ────────────────────────────────────────────────

    def test_only_checked_current_unexpired_memories_of_this_user_are_sent(self):
        checked_memory(self.user, 'Prefers evening workouts')
        checked_memory(self.user, 'Newer claim: prefers noon workouts')
        hidden = checked_memory(self.user, 'Older claim: prefers dawn workouts')
        hidden.superseded_by = MemoryEntry.objects.get(content='Newer claim: prefers noon workouts')
        hidden.save()
        MemoryEntry.objects.create(user=self.user, memory_type='preference', content='Unchecked workouts claim')
        checked_memory(self.user, 'Expired workouts claim', expires=timezone.now() - timedelta(days=1))
        checked_memory(make_user('stranger'), 'Strangers workouts claim')
        system = self.system('Any workouts you would suggest?')
        self.assertIn('Remembered from earlier chats', system)
        self.assertIn('- Prefers evening workouts (said ', system)
        self.assertIn('prefers noon workouts', system)
        for absent in ('dawn', 'Unchecked', 'Expired', 'Strangers'):
            self.assertNotIn(absent, system)

    @override_settings(MENTOR_MEMORY_ENABLED=False)
    def test_memory_can_be_switched_off(self):
        checked_memory(self.user, 'Prefers evening workouts')
        self.assertNotIn('Remembered from earlier chats', self.system('Any workouts you would suggest?'))

    # ── resilience ──────────────────────────────────────────────

    def test_a_failing_part_costs_only_that_part(self):
        checked_memory(self.user, 'Prefers evening workouts')
        with mock.patch('memory.services.select_for_context', side_effect=RuntimeError('private text')):
            with self.assertLogs('mentor.context', level='WARNING') as logged:
                system = self.system('Any workouts you would suggest?')
        self.assertEqual(
            logged.output, ['WARNING:mentor.context:mentor.context.partial part=memories error=RuntimeError'])
        self.assertNotIn('Remembered from earlier chats', system)
        self.assertIn('Timezone: Asia/Kolkata', system, 'the rest of the context is intact')

    def test_a_database_error_in_one_part_does_not_break_the_others(self):
        checked_memory(self.user, 'Prefers evening workouts')

        def failed_statement(self_):
            # PostgreSQL refuses every later statement in the transaction after a failed one
            # unless the failure is rolled back to a savepoint; reproduce that state here.
            with connection.cursor() as cursor:
                cursor.execute('SELECT * FROM no_such_table')

        def poisoned_transaction(self_):
            transaction.set_rollback(True)
            raise DatabaseError('the transaction is no longer usable')

        for failing_part in (failed_statement, poisoned_transaction):
            with self.subTest(failing_part.__name__):
                with mock.patch.object(ContextBuilder, '_goal_lines', failing_part):
                    with self.assertLogs('mentor.context', level='WARNING'):
                        system = self.system('Any workouts you would suggest?')
                self.assertIn('Prefers evening workouts', system)
                self.assertIn('Timezone: Asia/Kolkata', system)


class HealthDetailInNonSensitiveAnswersTests(TestCase):
    """Free text, tags and a few options live in questions that are not sensitive themselves.
    Whatever health detail they hold must not travel to the model."""

    def setUp(self):
        self.model = use_recording_model(self)

    def system(self, user, text):
        conversation, _ = conversation_with(user, [])
        return ask(self.model, user, conversation, text)[0]['content']

    def test_health_detail_in_free_text_tags_and_options_is_withheld(self):
        user = make_user()
        onboard_with(user, {
            'goals.desired_outcome': 'Be able to walk without knee pain after my surgery',
            'food.liked_foods': ['mangoes', 'bread for my celiac disease'],
            'habits.barriers': ['low_energy', 'pain_or_injury'],
        })
        system = self.system(user, 'What should I eat, and what gets in the way of my habits?')
        for health in ('knee pain', 'surgery', 'celiac', 'Pain or injury', 'Desired outcome'):
            self.assertNotIn(health, system)
        self.assertIn('Liked foods: mangoes', system)
        self.assertIn('Barriers: Low energy', system)

    def test_a_list_emptied_by_the_screen_is_left_out_rather_than_shown_as_none(self):
        user = make_user()
        onboard_with(user, {'habits.barriers': ['pain_or_injury']})
        self.assertNotIn('Barriers', self.system(user, 'What gets in the way of my habits?'))

    def test_a_confirmed_none_is_still_none(self):
        user = make_user()
        onboard_with(user, {'habits.barriers': []})
        self.assertIn('Barriers: None', self.system(user, 'What gets in the way of my habits?'))

    def test_ordinary_free_text_still_goes_through(self):
        user = make_user()
        onboard_with(user, {'goals.desired_outcome': 'Run a 10k and feel strong'})
        self.assertIn('Desired outcome: Run a 10k and feel strong', self.system(user, 'Hello'))


class MessagePositionTests(TestCase):
    """Where a message sits in its conversation is ``(created_at, id)``: messages written in
    the same instant are told apart by id, and an earlier or later instant always wins."""

    def setUp(self):
        self.conversation, self.messages = conversation_with(make_user(), ['a', 'b', 'c', 'd', 'e'])
        self.scope = Message.objects.filter(conversation=self.conversation)

    def ids(self, queryset):
        return list(queryset.order_by('created_at', 'id').values_list('pk', flat=True))

    def pks(self, messages):
        return [m.pk for m in messages]

    def test_in_one_instant_the_id_decides(self):
        self.scope.update(created_at=timezone.now())
        a, b, c, d, e = Message.objects.filter(conversation=self.conversation).order_by('id')
        self.assertEqual(self.ids(self.scope.before(c.created_at, c.pk)), self.pks([a, b]))
        self.assertEqual(self.ids(self.scope.after(c.created_at, c.pk)), self.pks([d, e]))
        self.assertEqual(self.ids(self.scope.through(c.created_at, c.pk)), self.pks([a, b, c]))

    def test_a_different_instant_beats_the_id(self):
        first, *rest = self.messages
        Message.objects.filter(pk=first.pk).update(created_at=timezone.now() + timedelta(hours=1))
        first.refresh_from_db()
        last = rest[-1]
        self.assertEqual(self.ids(self.scope.after(last.created_at, last.pk)), [first.pk])
        self.assertEqual(self.ids(self.scope.before(first.created_at, first.pk)), self.pks(rest))
        self.assertEqual(self.ids(self.scope.through(last.created_at, last.pk)), self.pks(rest))
