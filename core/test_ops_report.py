"""The operational report is counts only, and the counts are right."""
import json
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.management.commands.ops_report import collect
from wellness.models import PlannerRun
from memory.models import ConversationSummary, MemoryEntry
from mentor.models import ChatTurn, Conversation, Message
from onboarding.tests.helpers import adult, make_user, onboard


class OpsReportTests(TestCase):
    def setUp(self):
        self.done = make_user('done')
        onboard(self.done)
        self.partway = make_user('partway')
        adult(self.partway).answer('communication.preferred_name', 'Priya Secretname')
        self.minor = make_user('minor')
        adult(self.minor).answer('eligibility.adult_confirmed', False)
        self.untouched = make_user('untouched')
        self.conversation = Conversation.objects.create(user=self.done)
        Message.objects.create(conversation=self.conversation, role='user', content='my private message')

    def turn(self, key, status, code='', age_seconds=0, created_days_ago=0):
        row = ChatTurn.objects.create(
            conversation=self.conversation, client_key=key, status=status, error_code=code)
        ChatTurn.objects.filter(pk=row.pk).update(
            updated_at=timezone.now() - timedelta(seconds=age_seconds),
            created_at=timezone.now() - timedelta(days=created_days_ago),
        )
        return row

    def test_accounts_and_onboarding_are_counted(self):
        report = collect()
        accounts = report['accounts']
        self.assertEqual(accounts['total'], 4)
        self.assertEqual(accounts['onboarding_completed'], 1)
        self.assertEqual(accounts['under_18'], 1)
        self.assertEqual(
            accounts['onboarding_completed'] + accounts['onboarding_in_progress'] + accounts['onboarding_not_started'],
            4)
        self.assertEqual(report['onboarding']['completed_in_window'], 1)

    def test_turns_are_counted_by_outcome_and_failure_code_within_the_window(self):
        self.turn('turn-key-0001', 'completed')
        self.turn('turn-key-0002', 'failed', 'provider_unavailable')
        self.turn('turn-key-0003', 'failed', 'provider_unavailable')
        self.turn('turn-key-0004', 'failed', 'interrupted')
        self.turn('turn-key-0005', 'completed', created_days_ago=10)   # outside the window
        stuck = self.turn('turn-key-0006', 'pending', age_seconds=3600)
        turns = collect(hours=24)['chat_turns']
        self.assertEqual((turns['in_window'], turns['completed'], turns['failed'], turns['pending']), (5, 1, 3, 1))
        self.assertEqual(turns['failed_by_code'], {'provider_unavailable': 2, 'interrupted': 1})
        self.assertEqual(turns['stuck_pending_now'], 1)
        stuck.delete()
        self.turn('turn-key-0007', 'pending', age_seconds=5)
        self.assertEqual(collect()['chat_turns']['stuck_pending_now'], 0, 'a turn that is merely in flight is not stuck')

    def test_what_has_accumulated_is_counted(self):
        MemoryEntry.objects.create(user=self.done, memory_type='fact', content='likes tea')
        ConversationSummary.objects.create(
            conversation=self.conversation, summary_text='s', messages_covered_from=1, messages_covered_to=1)
        memory = collect()['memory']
        self.assertEqual((memory['entries'], memory['unchecked_entries'], memory['summaries']), (1, 1, 1))

    def test_the_report_is_counts_only(self):
        self.turn('turn-key-0001', 'failed', 'provider_unavailable')
        MemoryEntry.objects.create(user=self.done, memory_type='fact', content='my secret memory')
        text = json.dumps(collect())
        for private in ('Secretname', 'my private message', 'my secret memory', self.done.email,
                        self.partway.email, 'turn-key-0001', 'Asia/Kolkata'):
            self.assertNotIn(private, text)

        def leaves(value):
            if isinstance(value, dict):
                for inner in value.values():
                    yield from leaves(inner)
            else:
                yield value

        for leaf in leaves({k: v for k, v in collect().items() if k not in ('generated_at', 'questionnaire_version')}):
            self.assertIsInstance(leaf, (int, bool), leaf)

    def test_the_command_prints_text_or_json(self):
        out = StringIO()
        call_command('ops_report', stdout=out)
        self.assertIn('[accounts]', out.getvalue())
        self.assertIn('onboarding_completed: 1', out.getvalue())
        as_json = StringIO()
        call_command('ops_report', '--json', '--hours', '48', stdout=as_json)
        parsed = json.loads(as_json.getvalue())
        self.assertEqual((parsed['window_hours'], parsed['accounts']['total']), (48, 4))

    def test_the_switches_show_what_is_on(self):
        from django.test import override_settings
        with override_settings(ONBOARDING_GATE_ENABLED=False, MENTOR_MEMORY_ENABLED=False):
            switches = collect()['switches']
        self.assertEqual(switches, {
            'onboarding_gate_enabled': False, 'memory_enabled': False, 'summaries_enabled': True, 'heavy_model': False,
        })

    def test_what_the_heavy_model_was_asked_and_took_is_counted(self):
        for status, code, tokens in (('done', '', 9000), ('done', '', 4000), ('failed', 'NotFoundError', None), ('running', '', None)):
            PlannerRun.objects.create(user=self.done, part='activity', status=status, error_code=code, tokens=tokens)
        self.assertEqual(collect()['planner'], {
            'asked': 4, 'answered': 2, 'failed': 1, 'failed_by_code': {'NotFoundError': 1}, 'tokens': 13000})
