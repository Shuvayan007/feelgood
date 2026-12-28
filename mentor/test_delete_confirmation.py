"""The confirmation shown before a conversation is deleted says what goes and what stays."""
from django.test import TestCase
from django.urls import reverse

from memory.tests.helpers import checked_memory, conversation_with, make_user, onboard

from .models import Conversation, Proposal


def info_block(html, conversation_id):
    """The text of the confirmation for one conversation."""
    marker = f'<template data-delete-info="{conversation_id}">'
    start = html.index(marker) + len(marker)
    return html[start:html.index('</template>', start)]


class DeleteConfirmationTests(TestCase):
    def setUp(self):
        self.user = make_user()
        onboard(self.user)
        self.client.force_login(self.user)

    def page(self):
        response = self.client.get(reverse('chat'))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_it_says_what_is_removed_with_the_real_counts(self):
        conversation, messages = conversation_with(self.user, ['one', 'two', 'three'])
        checked_memory(self.user, 'Likes tea', conversation=conversation, message=messages[0])
        checked_memory(self.user, 'Likes walks', conversation=conversation, message=messages[0])
        other, other_messages = conversation_with(self.user, ['solo'])
        checked_memory(self.user, 'Likes cycling', conversation=other, message=other_messages[0])
        html = self.page()

        text = info_block(html, conversation.pk)
        self.assertIn('its 3 messages', text)
        self.assertIn('any summary of it', text)
        self.assertIn('the 2 things the mentor remembered from it', text)
        self.assertIn('This cannot be undone', text)
        single = info_block(html, other.pk)
        self.assertIn('its 1 message<', single, 'singular')
        self.assertIn('the 1 thing the mentor remembered from it', single)

    def test_it_says_what_stays(self):
        conversation, _ = conversation_with(self.user, ['one'])
        text = info_block(self.page(), conversation.pk)
        self.assertIn('the answers you confirmed in onboarding or on your profile page', text)
        self.assertIn('your other conversations', text)
        self.assertIn('anything the mentor remembered from it', text, 'no count when there is nothing')
        self.assertNotIn('suggestion', text, 'nothing to say about suggestions when there are none')

    def test_it_counts_the_suggestions_that_go_with_the_conversation(self):
        conversation, _ = conversation_with(self.user, ['one'])
        for title in ('Walk', 'Sleep'):
            Proposal.objects.create(
                user=self.user, conversation=conversation, proposal_type='new_goal', payload={'title': title})
        elsewhere, _ = conversation_with(self.user, ['two'])
        Proposal.objects.create(user=self.user, conversation=elsewhere, proposal_type='new_goal', payload={})
        html = self.page()
        self.assertIn('the 2 suggestions the mentor made in it', info_block(html, conversation.pk))
        self.assertIn('the 1 suggestion the mentor made in it<', info_block(html, elsewhere.pk))

    def test_an_onboarding_conversation_explains_what_happens_to_unconfirmed_answers(self):
        onboarding, _ = conversation_with(self.user, ['hi'], purpose=Conversation.Purpose.ONBOARDING)
        general, _ = conversation_with(self.user, ['hi'])
        html = self.page()
        self.assertIn('Suggested answers you have not confirmed yet are discarded', info_block(html, onboarding.pk))
        self.assertNotIn('Suggested answers you have not confirmed', info_block(html, general.pk))

    def test_counts_are_not_multiplied_by_the_two_relations(self):
        conversation, messages = conversation_with(self.user, [f'm{i}' for i in range(5)])
        for i in range(4):
            checked_memory(self.user, f'Fact number {i}', conversation=conversation, message=messages[0])
        text = info_block(self.page(), conversation.pk)
        self.assertIn('its 5 messages', text)
        self.assertIn('the 4 things', text)

    def test_the_counts_only_cover_the_users_own_conversations(self):
        stranger = make_user('stranger')
        onboard(stranger)
        theirs, their_messages = conversation_with(stranger, ['their message'])
        checked_memory(stranger, 'Their memory', conversation=theirs, message=their_messages[0])
        mine, _ = conversation_with(self.user, ['mine'])
        html = self.page()
        self.assertNotIn(f'data-delete-info="{theirs.pk}"', html)
        self.assertIn(f'data-delete-info="{mine.pk}"', html)

    def test_the_page_has_the_dialog_the_script_opens(self):
        conversation_with(self.user, ['one'])
        html = self.page()
        for needle in ('id="delete-dialog"', 'id="delete-dialog-body"', 'value="delete"', 'value="cancel"'):
            self.assertIn(needle, html)
