from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from memory import services, summaries
from memory.models import ConversationSummary, MemoryEntry
from mentor.models import Conversation, Message

BEFORE = [('memory', '0001_initial')]


class LegacyMemoryMigrationTests(TransactionTestCase):
    """Run the real migration against rows shaped like the app before chat context was built."""

    def setUp(self):
        self.addCleanup(self.migrate_to_latest)
        self.migrate(BEFORE)
        self.old = MigrationExecutor(connection).loader.project_state(BEFORE).apps
        self.seed()

    @staticmethod
    def migrate(targets):
        MigrationExecutor(connection).migrate(targets)

    def migrate_to_latest(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def seed(self):
        self.user = get_user_model().objects.create_user(email='legacy@example.com', password=None)
        self.conversation = Conversation.objects.create(user=self.user, purpose='general')
        self.messages = [
            Message.objects.create(conversation=self.conversation, role='user' if i % 2 == 0 else 'assistant',
                                   content=f'message {i}')
            for i in range(4)
        ]
        OldMemory = self.old.get_model('memory', 'MemoryEntry')
        OldSummary = self.old.get_model('memory', 'ConversationSummary')
        self.entry = OldMemory.objects.create(
            user_id=self.user.pk, memory_type='fact', content='Likes tea',
            source_conversation_id=self.conversation.pk, is_user_verified=False,
        )
        self.confirmed = OldMemory.objects.create(
            user_id=self.user.pk, memory_type='preference', content='Short answers', is_user_verified=True,
        )
        # Two summaries of one conversation could exist before it was limited to one.
        OldSummary.objects.create(
            conversation_id=self.conversation.pk, summary_text='older', messages_covered_from=1,
            messages_covered_to=2,
        )
        self.newest = OldSummary.objects.create(
            conversation_id=self.conversation.pk, summary_text='newer', messages_covered_from=1,
            messages_covered_to=3,
        )

    def test_existing_entries_are_kept_as_they_were_but_are_not_trusted(self):
        self.migrate_to_latest()
        entry = MemoryEntry.objects.get(pk=self.entry.pk)
        self.assertEqual((entry.content, entry.memory_type, entry.source_conversation_id),
                         ('Likes tea', 'fact', self.conversation.pk))
        self.assertEqual(entry.last_observed_at, entry.created_at, 'observed when it was created')
        self.assertEqual((entry.verification, entry.content_key, entry.source_message_id,
                          entry.superseded_by_id), ('unchecked', '', None, None))
        confirmed = MemoryEntry.objects.get(pk=self.confirmed.pk)
        self.assertEqual(confirmed.verification, 'confirmed', "the user's own confirmation survives")

    def test_nothing_that_was_not_checked_by_the_server_can_reach_the_model(self):
        self.migrate_to_latest()
        self.assertEqual(list(services.active_entries(self.user)), [])
        self.assertEqual(services.select_for_context(self.user, 'tea', max_items=8, token_budget=400), [])
        self.assertEqual(MemoryEntry.objects.filter(user=self.user).count(), 2, 'and nothing was deleted')

    def test_only_the_newest_summary_of_a_conversation_is_kept_and_it_is_not_trusted(self):
        self.migrate_to_latest()
        summary = ConversationSummary.objects.get()
        self.assertEqual((summary.pk, summary.summary_text), (self.newest.pk, 'newer'))
        self.assertEqual(summary.message_count, 0, 'an unknown count is never treated as matching')
        self.assertIsNotNone(summary.updated_at)
        self.assertIsNone(summaries.current(self.conversation))

    def test_conversations_and_messages_are_untouched(self):
        self.migrate_to_latest()
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(
            list(Message.objects.order_by('pk').values_list('pk', 'content')),
            [(m.pk, m.content) for m in self.messages],
        )

    def test_the_new_constraints_hold_after_the_upgrade(self):
        self.migrate_to_latest()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ConversationSummary.objects.create(
                conversation=self.conversation, summary_text='second', messages_covered_from=1,
                messages_covered_to=2,
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            MemoryEntry.objects.create(
                user=self.user, memory_type='fact', content='x', evidence_checked_at=timezone.now(),
                content_key='',
            )

    def test_the_migration_can_be_reversed_without_losing_the_rows(self):
        self.migrate_to_latest()
        self.migrate(BEFORE)
        old = MigrationExecutor(connection).loader.project_state(BEFORE).apps
        self.assertEqual(old.get_model('memory', 'MemoryEntry').objects.count(), 2)
        self.assertEqual(old.get_model('memory', 'ConversationSummary').objects.count(), 1)
