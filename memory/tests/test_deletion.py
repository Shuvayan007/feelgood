"""Deleting a conversation removes what was derived from it, and only that, atomically."""
from unittest import mock

from django.db import transaction
from django.db.models.signals import pre_delete
from django.test import TestCase
from django.urls import reverse

from memory import services
from memory.models import ConversationSummary, MemoryEntry
from mentor.models import Conversation, Message, Proposal
from onboarding.contract import build_profile_contract
from onboarding.models import ProfileAnswer

from .helpers import checked_memory, conversation_with, item, make_user, onboard, use_provider


def summary_for(conversation, messages):
    return ConversationSummary.objects.create(
        conversation=conversation, summary_text='A summary of the early part.',
        messages_covered_from=messages[0].pk, messages_covered_to=messages[-1].pk,
        message_count=len(messages),
    )


def exists(model, **filters):
    return model.objects.filter(**filters).exists()


def profile_rows():
    return list(
        ProfileAnswer.objects.order_by('pk').values_list('user_id', 'field_id', 'status', 'value')
    )


class DeletingAConversationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        onboard(self.user)
        self.conversation, self.messages = conversation_with(
            self.user, ['I like evening walks a lot', 'Noted, evenings it is.'])
        self.other, self.other_messages = conversation_with(
            self.user, ['I prefer short answers please', 'Understood.'])
        self.from_message = checked_memory(
            self.user, 'Likes evening walks', conversation=self.conversation, message=self.messages[0])
        # An entry that names the conversation but not the message (the case SET_NULL used to orphan).
        self.from_conversation = checked_memory(
            self.user, 'Walks the dog at dusk', conversation=self.conversation)
        self.elsewhere = checked_memory(
            self.user, 'Prefers short answers', conversation=self.other, message=self.other_messages[0])
        self.unsourced = checked_memory(self.user, 'Lives near a park')
        summary_for(self.conversation, self.messages)
        summary_for(self.other, self.other_messages)

    def derived(self):
        return [self.from_message.pk, self.from_conversation.pk]

    def test_the_conversation_and_everything_derived_from_it_is_removed(self):
        self.conversation.delete()
        self.assertFalse(exists(Conversation, pk=self.conversation.pk))
        self.assertFalse(exists(Message, pk__in=[m.pk for m in self.messages]))
        self.assertFalse(exists(ConversationSummary, messages_covered_to=self.messages[-1].pk))
        self.assertFalse(exists(MemoryEntry, pk__in=self.derived()))

    def test_nothing_is_left_behind_as_an_orphan_that_can_no_longer_be_traced(self):
        self.conversation.delete()
        orphans = MemoryEntry.objects.filter(
            source_conversation__isnull=True, source_message__isnull=True,
        ).exclude(pk=self.unsourced.pk)
        self.assertFalse(orphans.exists())

    def test_other_conversations_and_what_came_from_them_stay(self):
        self.conversation.delete()
        self.assertTrue(exists(Conversation, pk=self.other.pk))
        self.assertEqual(Message.objects.filter(conversation=self.other).count(), 2)
        self.assertTrue(exists(ConversationSummary, conversation=self.other))
        kept = MemoryEntry.objects.get(pk=self.elsewhere.pk)
        self.assertEqual((kept.source_conversation_id, kept.source_message_id),
                         (self.other.pk, self.other_messages[0].pk))
        self.assertTrue(exists(MemoryEntry, pk=self.unsourced.pk), 'it never came from a conversation')

    def test_the_confirmed_profile_is_retained(self):
        rows, contract = profile_rows(), build_profile_contract(self.user)
        self.conversation.delete()
        self.assertTrue(rows)
        self.assertEqual(profile_rows(), rows)
        after = build_profile_contract(self.user)
        self.assertEqual((after['fields'], after['onboarding']), (contract['fields'], contract['onboarding']))

    def test_deleting_the_onboarding_conversation_keeps_the_profile_too(self):
        onboarding, _ = conversation_with(
            self.user, ['My name is Asha', 'Nice to meet you.'], purpose=Conversation.Purpose.ONBOARDING)
        rows = profile_rows()
        onboarding.delete()
        self.assertEqual(profile_rows(), rows)
        self.assertTrue(build_profile_contract(self.user)['onboarding']['complete'])

    def test_it_works_for_every_way_a_conversation_can_be_deleted(self):
        Conversation.objects.filter(pk=self.conversation.pk).delete()  # a queryset
        self.assertFalse(exists(MemoryEntry, pk__in=self.derived()))

        victim, [message, _] = conversation_with(self.user, ['I enjoy cycling on weekends', 'Great.'])
        derived = checked_memory(self.user, 'Cycles at weekends', conversation=victim)
        other_users_entry = checked_memory(make_user(), 'Cycles at weekends too')
        Conversation.objects.filter(user=self.user).delete()  # all of the user's conversations
        self.assertFalse(exists(MemoryEntry, pk=derived.pk))
        self.assertFalse(exists(MemoryEntry, pk=self.elsewhere.pk))
        self.assertTrue(exists(MemoryEntry, pk=other_users_entry.pk))
        self.assertTrue(exists(MemoryEntry, pk=self.unsourced.pk))

    def test_deleting_a_message_removes_only_what_was_taken_from_it(self):
        self.messages[0].delete()
        self.assertFalse(exists(MemoryEntry, pk=self.from_message.pk))
        self.assertTrue(exists(MemoryEntry, pk=self.from_conversation.pk), 'it names no message')
        self.assertTrue(exists(Conversation, pk=self.conversation.pk))

    def test_deleting_the_account_removes_everything_it_owned(self):
        self.user.delete()
        self.assertFalse(exists(MemoryEntry, pk__in=[*self.derived(), self.elsewhere.pk, self.unsourced.pk]))
        self.assertFalse(exists(ConversationSummary, conversation__in=[self.conversation, self.other]))

    def test_another_users_identical_memory_is_untouched(self):
        stranger = make_user()
        theirs = checked_memory(stranger, 'Likes evening walks')
        self.conversation.delete()
        self.assertTrue(exists(MemoryEntry, pk=theirs.pk))

    def test_suggestions_made_in_the_conversation_go_with_it_and_no_others(self):
        made_here = Proposal.objects.create(
            user=self.user, conversation=self.conversation, proposal_type='new_goal',
            payload={'title': 'Walk every evening'})
        approved_here = Proposal.objects.create(
            user=self.user, conversation=self.conversation, proposal_type='new_goal',
            payload={'title': 'Sleep earlier'}, status=Proposal.Status.APPROVED)
        made_elsewhere = Proposal.objects.create(
            user=self.user, conversation=self.other, proposal_type='new_goal', payload={'title': 'Stretch'})
        without_conversation = Proposal.objects.create(
            user=self.user, proposal_type='new_goal', payload={'title': 'Hydrate'})
        stranger_proposal = Proposal.objects.create(
            user=make_user(), proposal_type='new_goal', payload={'title': 'Their goal'})
        self.conversation.delete()
        self.assertFalse(exists(Proposal, pk__in=[made_here.pk, approved_here.pk]))
        self.assertEqual(
            set(Proposal.objects.values_list('pk', flat=True)),
            {made_elsewhere.pk, without_conversation.pk, stranger_proposal.pk},
        )


class DeletingThroughTheApiTests(TestCase):
    def setUp(self):
        self.user = make_user()
        onboard(self.user)
        self.conversation, self.messages = conversation_with(self.user, ['I like evening walks a lot', 'Noted.'])
        self.memory = checked_memory(
            self.user, 'Likes evening walks', conversation=self.conversation, message=self.messages[0])
        self.url = reverse('api_conversation_delete', args=[self.conversation.pk])

    def test_the_owner_removes_the_conversation_and_what_was_remembered_from_it(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertFalse(exists(Conversation, pk=self.conversation.pk))
        self.assertFalse(exists(MemoryEntry, pk=self.memory.pk))

    def test_someone_else_cannot_remove_it_or_anything_derived_from_it(self):
        stranger = make_user()
        onboard(stranger)
        self.client.force_login(stranger)
        self.assertEqual(self.client.delete(self.url).status_code, 404)
        self.assertTrue(exists(Conversation, pk=self.conversation.pk))
        self.assertTrue(exists(MemoryEntry, pk=self.memory.pk))

    def test_the_whole_pipeline_from_a_message_to_its_deletion(self):
        provider = use_provider(self)
        conversation, [message, _] = conversation_with(
            self.user, ['I always train after work on Tuesdays', 'Good plan.'])
        provider.memory_replies = [[item(
            'Trains after work on Tuesdays', 'I always train after work on Tuesdays',
            kind='preference',
        )]]
        result = services.remember_from_message(self.user, conversation, message)
        self.assertEqual(len(result.stored), 1)
        entry = MemoryEntry.objects.get(pk=result.stored[0])
        self.assertEqual((entry.source_conversation_id, entry.source_message_id), (conversation.pk, message.pk))

        self.client.force_login(self.user)
        self.assertEqual(
            self.client.delete(reverse('api_conversation_delete', args=[conversation.pk])).status_code, 204)
        self.assertFalse(exists(MemoryEntry, pk=entry.pk))
        listed = self.client.get(reverse('memory_api:memory-list')).json()['results']
        self.assertNotIn(entry.pk, [row['id'] for row in listed])


class AllOrNothingTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.conversation, self.messages = conversation_with(self.user, ['I like evening walks a lot', 'Noted.'])
        self.memory = checked_memory(
            self.user, 'Likes evening walks', conversation=self.conversation, message=self.messages[0])
        self.orphan_candidate = checked_memory(self.user, 'Walks at dusk', conversation=self.conversation)
        summary_for(self.conversation, self.messages)

    def delete_failing_afterwards(self):
        def fail(sender, instance, **kwargs):
            raise RuntimeError('a later step of the delete failed')

        pre_delete.connect(fail, sender=Conversation, weak=False, dispatch_uid='test-failing-receiver')
        self.addCleanup(pre_delete.disconnect, sender=Conversation, dispatch_uid='test-failing-receiver')
        with mock.patch.object(
            services, 'delete_memories_from_conversation', wraps=services.delete_memories_from_conversation,
        ) as purge:
            with self.assertRaises(RuntimeError), transaction.atomic():
                self.conversation.delete()
        return purge

    def test_if_the_delete_fails_after_the_purge_nothing_is_lost(self):
        purge = self.delete_failing_afterwards()
        purge.assert_called_once()  # the purge did run, and was rolled back with the rest
        self.assertTrue(exists(Conversation, pk=self.conversation.pk))
        self.assertEqual(Message.objects.filter(conversation=self.conversation).count(), 2)
        self.assertTrue(exists(ConversationSummary, conversation=self.conversation))
        entries = MemoryEntry.objects.filter(source_conversation=self.conversation)
        self.assertEqual(entries.count(), 2, 'still traceable to their conversation')

    def test_if_the_purge_itself_fails_the_conversation_is_not_deleted(self):
        with mock.patch.object(services, 'delete_memories_from_conversation', side_effect=RuntimeError('x')):
            with self.assertRaises(RuntimeError), transaction.atomic():
                self.conversation.delete()
        self.assertTrue(exists(Conversation, pk=self.conversation.pk))
        self.assertEqual(MemoryEntry.objects.filter(source_conversation=self.conversation).count(), 2)


class WhenOneStatementReplacedAnotherTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.first, [first_message, _] = conversation_with(self.user, ['I like mornings best', 'OK.'])
        self.second, [second_message, _] = conversation_with(self.user, ['Actually evenings suit me', 'OK.'])
        self.old = checked_memory(
            self.user, 'Prefers morning workouts', conversation=self.first, message=first_message)
        self.new = checked_memory(
            self.user, 'Prefers evening workouts', conversation=self.second, message=second_message)
        self.old.superseded_by = self.new
        self.old.save()

    def in_use(self):
        return set(services.active_entries(self.user).values_list('content', flat=True))

    def test_the_older_statement_stays_hidden_while_the_newer_one_exists(self):
        self.assertEqual(self.in_use(), {'Prefers evening workouts'})

    def test_deleting_the_newer_ones_conversation_brings_the_older_statement_back(self):
        self.second.delete()
        self.assertEqual(self.in_use(), {'Prefers morning workouts'})
        self.old.refresh_from_db()
        self.assertIsNone(self.old.superseded_by_id)

    def test_deleting_the_older_ones_conversation_removes_it_and_keeps_the_newer(self):
        self.first.delete()
        self.assertFalse(exists(MemoryEntry, pk=self.old.pk))
        self.assertEqual(self.in_use(), {'Prefers evening workouts'})

    def test_each_source_owns_exactly_what_came_from_it(self):
        # The same statement from two conversations is two entries, never one entry with two
        # sources, so deleting either conversation cannot leave a half-deleted memory.
        provider = use_provider(self)
        said = 'I walk every single morning'
        entries = []
        for conversation in (self.first, self.second):
            message = Message.objects.create(conversation=conversation, role=Message.Role.USER, content=said)
            provider.memory_replies = [[item('Walks every morning', said)]]
            entries.append(services.remember_from_message(self.user, conversation, message).stored)
        (one,), (two,) = entries
        self.assertNotEqual(one, two)
        self.first.delete()
        self.assertFalse(exists(MemoryEntry, pk=one))
        self.assertTrue(exists(MemoryEntry, pk=two))
