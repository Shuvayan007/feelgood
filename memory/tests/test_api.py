"""The existing memory API stays user-scoped; entries now also say how they were verified."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from memory.models import MemoryEntry

from .helpers import checked_memory, conversation_with, make_user, onboard

LIST = 'memory_api:memory-list'
DELETE = 'memory_api:memory-delete'


def onboarded(prefix):
    user = make_user(prefix)
    onboard(user)
    return user


class MemoryListTests(TestCase):
    def setUp(self):
        self.user = onboarded('me')
        self.client.force_login(self.user)

    def listed(self, **params):
        response = self.client.get(reverse(LIST), params)
        self.assertEqual(response.status_code, 200)
        return {row['content']: row for row in response.json()['results']}

    def test_only_the_callers_own_entries_are_listed(self):
        checked_memory(self.user, 'Likes evening walks')
        checked_memory(onboarded('other'), 'Likes cold showers')
        self.assertEqual(set(self.listed()), {'Likes evening walks'})

    def test_expired_entries_are_not_listed(self):
        checked_memory(self.user, 'Likes evening walks')
        checked_memory(self.user, 'Used to run at dawn', expires=timezone.now() - timedelta(days=1))
        self.assertEqual(set(self.listed()), {'Likes evening walks'})

    def test_an_entry_says_how_it_was_verified_and_where_it_came_from(self):
        conversation, [message, _] = conversation_with(self.user, ['I like evening walks a lot', 'OK.'])
        checked_memory(self.user, 'Likes evening walks', conversation=conversation, message=message)
        checked_memory(self.user, 'Confirmed by me', is_user_verified=True)
        MemoryEntry.objects.create(user=self.user, memory_type='fact', content='Added by hand')
        rows = self.listed()
        self.assertEqual(rows['Likes evening walks']['verification'], 'checked')
        self.assertEqual(rows['Likes evening walks']['source_conversation'], conversation.pk)
        self.assertTrue(rows['Likes evening walks']['last_observed_at'])
        self.assertEqual(rows['Confirmed by me']['verification'], 'confirmed')
        self.assertEqual(rows['Added by hand']['verification'], 'unchecked',
                         'never sent to the model, and the user can see why')
        self.assertIsNone(rows['Added by hand']['source_conversation'])

    def test_the_type_filter_still_works(self):
        checked_memory(self.user, 'Likes evening walks', kind='preference')
        checked_memory(self.user, 'Works nights', kind='fact')
        self.assertEqual(set(self.listed(memory_type='fact')), {'Works nights'})

    def test_it_is_read_only(self):
        response = self.client.post(reverse(LIST), {'memory_type': 'fact', 'content': 'x'})
        self.assertEqual(response.status_code, 405)
        self.assertFalse(MemoryEntry.objects.exists())

    def test_it_requires_authentication(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse(LIST)).status_code, 401)


class MemoryDeleteTests(TestCase):
    def setUp(self):
        self.user = onboarded('me')
        self.client.force_login(self.user)
        self.entry = checked_memory(self.user, 'Likes evening walks')

    def test_the_owner_can_delete_an_entry(self):
        self.assertEqual(self.client.delete(reverse(DELETE, args=[self.entry.pk])).status_code, 204)
        self.assertFalse(MemoryEntry.objects.filter(pk=self.entry.pk).exists())

    def test_the_owner_can_delete_an_expired_entry_too(self):
        expired = checked_memory(self.user, 'Used to run', expires=timezone.now() - timedelta(days=1))
        self.assertEqual(self.client.delete(reverse(DELETE, args=[expired.pk])).status_code, 204)

    def test_someone_elses_entry_cannot_be_deleted(self):
        theirs = checked_memory(onboarded('other'), 'Likes cold showers')
        self.assertEqual(self.client.delete(reverse(DELETE, args=[theirs.pk])).status_code, 404)
        self.assertTrue(MemoryEntry.objects.filter(pk=theirs.pk).exists())

    def test_deleting_one_entry_leaves_the_conversation_and_the_rest(self):
        conversation, [message, _] = conversation_with(self.user, ['I like evening walks a lot', 'OK.'])
        first = checked_memory(self.user, 'Likes walks', conversation=conversation, message=message)
        second = checked_memory(self.user, 'Likes tea', conversation=conversation, message=message)
        self.client.delete(reverse(DELETE, args=[first.pk]))
        self.assertTrue(MemoryEntry.objects.filter(pk=second.pk).exists())
        self.assertTrue(conversation.messages.filter(pk=message.pk).exists())

    def test_an_entry_cannot_be_edited_through_the_api(self):
        for method in (self.client.put, self.client.patch):
            response = method(
                reverse(DELETE, args=[self.entry.pk]), {'content': 'Changed', 'is_user_verified': True},
                content_type='application/json',
            )
            self.assertEqual(response.status_code, 405)
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.content, self.entry.is_user_verified), ('Likes evening walks', False))

    def test_it_requires_authentication(self):
        self.client.logout()
        self.assertEqual(self.client.delete(reverse(DELETE, args=[self.entry.pk])).status_code, 401)
        self.assertTrue(MemoryEntry.objects.filter(pk=self.entry.pk).exists())
