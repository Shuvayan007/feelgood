from datetime import timedelta
from unittest.mock import patch

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.test.html import parse_html
from django.urls import reverse
from django.utils import timezone

from onboarding.tests.helpers import make_user, onboard

from .models import Conversation, Message
from .services import CHECK_IN_PROMPT, GREETING, CreationKeyReused, create_conversation

EXACT_GREETING = (
    "You are speaking with Feel Good, your AI personal mentor. I'm here to help you define "
    "meaningful goals and guide you toward achieving them through personalized, actionable "
    "steps. How can I assist you today?"
)


def onboarded_user(prefix='user'):
    user = make_user(prefix)
    onboard(user)
    return user


def find_by_id(node, element_id):
    if isinstance(node, str):
        return None
    if dict(node.attributes).get('id') == element_id:
        return node
    for child in node.children:
        found = find_by_id(child, element_id)
        if found is not None:
            return found
    return None


class ConversationDeleteTests(TestCase):
    def setUp(self):
        self.owner = onboarded_user('owner')
        self.other = onboarded_user('other')
        self.conversation = Conversation.objects.create(user=self.owner)
        Message.objects.create(
            conversation=self.conversation, role=Message.Role.USER, content='hi'
        )
        self.url = reverse('api_conversation_delete', args=[self.conversation.id])

    def test_owner_can_delete_conversation_and_its_messages(self):
        self.client.force_login(self.owner)

        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Conversation.objects.filter(pk=self.conversation.pk).exists())
        self.assertFalse(Message.objects.filter(conversation_id=self.conversation.pk).exists())

    def test_cannot_delete_another_users_conversation(self):
        self.client.force_login(self.other)

        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, 404)
        self.assertTrue(Conversation.objects.filter(pk=self.conversation.pk).exists())

    def test_requires_authentication(self):
        response = self.client.delete(self.url)

        self.assertEqual(response.status_code, 401)
        self.assertTrue(Conversation.objects.filter(pk=self.conversation.pk).exists())


class ChatPageTests(TestCase):
    def setUp(self):
        self.user = onboarded_user('chat')
        self.client.force_login(self.user)

    def test_history_renders_in_order_inside_the_message_container(self):
        conversation = Conversation.objects.create(user=self.user)
        for role, text in [('user', 'first'), ('assistant', 'second'), ('user', 'third')]:
            Message.objects.create(conversation=conversation, role=role, content=text)

        response = self.client.get(reverse('chat_conversation', args=[conversation.id]))

        # The JS appends new messages to #chat-messages, so the history has to live there too.
        container = find_by_id(parse_html(response.content.decode()), 'chat-messages')
        bubbles = [str(child) for child in container.children if not isinstance(child, str)]
        self.assertEqual(len(bubbles), 3)
        for bubble, text in zip(bubbles, ['first', 'second', 'third']):
            self.assertIn(text, bubble)
        # Chat messages must not leak into the Django messages-framework alerts.
        self.assertNotContains(response, 'class="alert')

    def test_new_chat_placeholder_can_be_removed_by_the_script(self):
        response = self.client.get(reverse('chat'))

        container = find_by_id(parse_html(response.content.decode()), 'chat-messages')
        self.assertIsNotNone(find_by_id(container, 'chat-empty'))

    def test_every_history_item_has_a_delete_button(self):
        conversations = [Conversation.objects.create(user=self.user) for _ in range(2)]

        response = self.client.get(reverse('chat'))

        for conversation in conversations:
            self.assertContains(response, f'data-delete-conversation="{conversation.id}"')

    @patch('mentor.views.MentorOrchestrator')
    def test_replying_in_a_conversation_moves_it_to_the_top_of_history(self, orchestrator):
        orchestrator.return_value.process_message.return_value = {'response': 'ok'}
        older = Conversation.objects.create(user=self.user)
        Conversation.objects.create(user=self.user)
        Conversation.objects.filter(pk=older.pk).update(
            last_message_at=timezone.now() - timedelta(days=1)
        )

        self.client.post(
            reverse('api_chat'),
            {'content': 'hello', 'conversation_id': older.id},
            content_type='application/json',
        )

        response = self.client.get(reverse('chat'))
        self.assertEqual(response.context['conversations'][0].id, older.id)

    @patch('mentor.views.MentorOrchestrator')
    def test_replying_in_someone_elses_conversation_is_refused(self, orchestrator):
        stranger = Conversation.objects.create(user=onboarded_user('stranger'))

        response = self.client.post(
            reverse('api_chat'),
            {'content': 'hello', 'conversation_id': stranger.id},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(stranger.messages.exists())
        orchestrator.assert_not_called()

    def test_loading_the_chat_page_never_creates_a_conversation(self):
        self.client.get(reverse('chat'))
        self.client.get(reverse('chat'))
        self.assertFalse(Conversation.objects.filter(user=self.user).exists())

    def test_the_chat_page_keeps_the_element_ids_the_script_depends_on(self):
        # The element ids the script depends on must stay put (see static/js/app.js).
        response = self.client.get(reverse('chat'))
        document = parse_html(response.content.decode())
        for element_id in ('chat-messages', 'chat-empty', 'chat-form', 'chat-input', 'conversation-id'):
            self.assertIsNotNone(find_by_id(document, element_id), element_id)


class GreetingTests(TestCase):
    def test_the_greeting_is_the_agreed_text_exactly(self):
        self.assertEqual(GREETING, EXACT_GREETING)

    def test_a_new_conversation_starts_with_the_greeting_as_an_assistant_message(self):
        conversation, created = create_conversation(make_user())
        self.assertTrue(created)
        self.assertEqual(
            [(m.role, m.content) for m in conversation.messages.all()],
            [('assistant', EXACT_GREETING)],
        )

    def test_follow_ups_come_after_the_greeting_in_order(self):
        conversation, _ = create_conversation(
            make_user(), 'check_in', follow_ups=[CHECK_IN_PROMPT, 'and then this'],
        )
        self.assertEqual(
            [m.content for m in conversation.messages.all()],
            [EXACT_GREETING, CHECK_IN_PROMPT, 'and then this'],
        )

    def test_messages_written_in_the_same_instant_keep_their_creation_order(self):
        conversation = Conversation.objects.create(user=make_user())
        ids = [
            Message.objects.create(conversation=conversation, role='assistant', content=str(i)).pk
            for i in range(3)
        ]
        Message.objects.filter(conversation=conversation).update(created_at=timezone.now())
        self.assertEqual(list(conversation.messages.values_list('pk', flat=True)), ids)

    def test_a_key_makes_creation_idempotent_and_keys_are_per_user(self):
        user = make_user()
        first, created_first = create_conversation(user, creation_key='abcdefgh12345678')
        again, created_again = create_conversation(user, creation_key='abcdefgh12345678')
        self.assertEqual((created_first, created_again, again.pk), (True, False, first.pk))
        self.assertEqual(Message.objects.filter(conversation=first).count(), 1)
        other_key, _ = create_conversation(user, creation_key='zzzzzzzz12345678')
        self.assertNotEqual(other_key.pk, first.pk)
        someone_else, created = create_conversation(make_user(), creation_key='abcdefgh12345678')
        self.assertTrue(created)
        self.assertNotEqual(someone_else.pk, first.pk)

    def test_a_key_cannot_be_reused_for_a_different_kind_of_conversation(self):
        user = make_user()
        create_conversation(user, 'general', creation_key='abcdefgh12345678')
        with self.assertRaises(CreationKeyReused):
            create_conversation(user, 'check_in', creation_key='abcdefgh12345678')

    def test_malformed_keys_are_refused(self):
        for key in ('short', 'has space 12345', 'x' * 65, 'bad/char/12345', ''):
            with self.subTest(key=key), self.assertRaises(ValueError):
                create_conversation(make_user(), creation_key=key)

    def test_a_request_that_loses_a_race_gets_the_winners_conversation(self):
        user = make_user()
        winner, _ = create_conversation(user, creation_key='abcdefgh12345678')
        real_filter = Conversation.objects.filter
        lookups = []

        def first_lookup_misses(*args, **kwargs):
            lookups.append(1)
            return Conversation.objects.none() if len(lookups) == 1 else real_filter(*args, **kwargs)

        with patch.object(Conversation.objects, 'filter', side_effect=first_lookup_misses):
            found, created = create_conversation(user, creation_key='abcdefgh12345678')

        self.assertEqual((found.pk, created), (winner.pk, False))
        self.assertEqual(Message.objects.filter(conversation__user=user).count(), 1, 'one greeting')

    def test_the_database_allows_one_live_onboarding_conversation_per_user(self):
        user = make_user()
        Conversation.objects.create(user=user, purpose='onboarding')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Conversation.objects.create(user=user, purpose='onboarding')
        Conversation.objects.create(user=user, purpose='onboarding', is_active=False)
        Conversation.objects.create(user=user, purpose='general')
        Conversation.objects.create(user=make_user(), purpose='onboarding')


class ConversationCreationApiTests(TestCase):
    def setUp(self):
        self.user = onboarded_user()
        self.client.force_login(self.user)
        self.url = reverse('api_conversations')

    def post(self, url, body=None):
        return self.client.post(url, body or {}, content_type='application/json')

    def test_explicit_creation_has_the_greeting_and_is_idempotent(self):
        first = self.post(self.url, {'creation_key': 'abcdefgh12345678'})
        self.assertEqual(first.status_code, 201)
        body = first.json()
        self.assertEqual(
            [(m['role'], m['content']) for m in body['messages']], [('assistant', EXACT_GREETING)],
        )

        again = self.post(self.url, {'creation_key': 'abcdefgh12345678'})
        self.assertEqual((again.status_code, again.json()['conversation_id']), (200, body['conversation_id']))
        self.assertEqual(Conversation.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Message.objects.count(), 1, 'a repeat request adds no second greeting')

    def test_a_valid_key_is_required(self):
        for body in ({}, {'creation_key': 'short'}, {'creation_key': 5}, {'creation_key': 'has space 12345'}):
            with self.subTest(body=body):
                self.assertEqual(self.post(self.url, body).status_code, 400)
        self.assertFalse(Conversation.objects.filter(user=self.user).exists())

    def test_clients_cannot_create_onboarding_conversations_or_invent_purposes(self):
        for purpose in ('onboarding', 'bogus', 5, ['general'], {'a': 1}, None, True):
            with self.subTest(purpose=purpose):
                response = self.post(self.url, {'creation_key': 'abcdefgh12345678', 'purpose': purpose})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Conversation.objects.filter(user=self.user).exists())

    def test_reusing_a_key_for_another_purpose_is_a_conflict(self):
        self.post(self.url, {'creation_key': 'abcdefgh12345678'})
        response = self.post(self.url, {'creation_key': 'abcdefgh12345678', 'purpose': 'check_in'})
        self.assertEqual((response.status_code, response.json()['code']), (409, 'creation_key_reused'))

    def test_a_check_in_gets_the_greeting_first_and_its_prompt_after_it(self):
        response = self.post(reverse('api_check_in'), {'creation_key': 'abcdefgh12345678'})
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual([m['content'] for m in body['messages']], [EXACT_GREETING, CHECK_IN_PROMPT])
        self.assertEqual(body['message']['content'], CHECK_IN_PROMPT)

        again = self.post(reverse('api_check_in'), {'creation_key': 'abcdefgh12345678'})
        self.assertEqual((again.status_code, again.json()['created']), (200, False))
        self.assertEqual(Message.objects.count(), 2)

    def test_the_general_endpoint_can_also_start_a_check_in(self):
        body = self.post(
            self.url, {'creation_key': 'abcdefgh12345678', 'purpose': 'check_in'},
        ).json()
        self.assertEqual([m['content'] for m in body['messages']], [EXACT_GREETING, CHECK_IN_PROMPT])

    @patch('mentor.views.MentorOrchestrator')
    def test_a_first_message_creates_the_conversation_with_the_greeting_before_it(self, orchestrator):
        orchestrator.return_value.process_message.return_value = {'response': 'Nice to meet you.'}
        response = self.post(reverse('api_chat'), {'content': 'hello', 'creation_key': 'abcdefgh12345678'})
        self.assertEqual(response.status_code, 201)
        conversation = Conversation.objects.get(user=self.user)
        self.assertEqual(
            [(m.role, m.content) for m in conversation.messages.all()],
            [('assistant', EXACT_GREETING), ('user', 'hello'), ('assistant', 'Nice to meet you.')],
        )

    @patch('mentor.views.MentorOrchestrator')
    def test_later_messages_never_add_another_greeting(self, orchestrator):
        orchestrator.return_value.process_message.return_value = {'response': 'ok'}
        conversation_id = self.post(self.url, {'creation_key': 'abcdefgh12345678'}).json()['conversation_id']
        for text in ('one', 'two'):
            self.post(reverse('api_chat'), {'content': text, 'conversation_id': conversation_id})
        greetings = Message.objects.filter(content=EXACT_GREETING)
        self.assertEqual(greetings.count(), 1)
        self.assertEqual(greetings.get().conversation_id, conversation_id)

    def test_existing_conversations_and_their_order_are_left_alone(self):
        older = Conversation.objects.create(user=self.user)
        Message.objects.create(conversation=older, role='user', content='from before')
        newer = Conversation.objects.create(user=self.user)
        Conversation.objects.filter(pk=older.pk).update(last_message_at=timezone.now() - timedelta(days=2))
        Conversation.objects.filter(pk=newer.pk).update(last_message_at=timezone.now() - timedelta(days=1))

        self.post(self.url, {'creation_key': 'abcdefgh12345678'})

        self.assertEqual([m.content for m in older.messages.all()], ['from before'])
        self.assertFalse(newer.messages.exists())
        order = list(Conversation.objects.filter(user=self.user).values_list('pk', flat=True))
        self.assertEqual(order[1:], [newer.pk, older.pk])

    def test_each_user_only_gets_their_own_conversations(self):
        other = onboarded_user('other')
        self.client.force_login(other)
        other_id = self.post(self.url, {'creation_key': 'abcdefgh12345678'}).json()['conversation_id']
        self.client.force_login(self.user)
        mine = self.post(self.url, {'creation_key': 'abcdefgh12345678'}).json()['conversation_id']
        self.assertNotEqual(mine, other_id)
        self.assertEqual(Conversation.objects.get(pk=mine).user_id, self.user.pk)


class ConversationConstraintMigrationTests(TransactionTestCase):
    """The unique constraint must be addable to a database that already has duplicates."""

    BEFORE = [('mentor', '0002_conversation_creation_key')]

    def setUp(self):
        self.addCleanup(self.migrate_to_latest)
        MigrationExecutor(connection).migrate(self.BEFORE)  # also proves 0003/0004 reverse cleanly
        self.old = MigrationExecutor(connection).loader.project_state(self.BEFORE).apps

    @staticmethod
    def migrate_to_latest():
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_surplus_live_onboarding_conversations_are_closed_without_losing_anything(self):
        OldUser = self.old.get_model('core', 'User')
        OldConversation = self.old.get_model('mentor', 'Conversation')
        OldMessage = self.old.get_model('mentor', 'Message')
        now = timezone.now()

        def user(name):
            return OldUser.objects.create(email=f'{name}@example.com', password='!').pk

        def conversation(owner, purpose, *, age_days, active=True):
            created = OldConversation.objects.create(user_id=owner, purpose=purpose, is_active=active)
            OldConversation.objects.filter(pk=created.pk).update(last_message_at=now - timedelta(days=age_days))
            OldMessage.objects.create(conversation_id=created.pk, role='user', content=f'{purpose} {age_days}')
            return created.pk

        many, single, mixed, plain = user('many'), user('single'), user('mixed'), user('plain')
        oldest = conversation(many, 'onboarding', age_days=9)
        tied_first = conversation(many, 'onboarding', age_days=2)
        tied_last = conversation(many, 'onboarding', age_days=2)     # same moment, higher id wins
        only = conversation(single, 'onboarding', age_days=5)
        live = conversation(mixed, 'onboarding', age_days=3)
        closed = conversation(mixed, 'onboarding', age_days=7, active=False)
        general = [conversation(plain, 'general', age_days=d) for d in (1, 2)]
        before = {
            pk: (purpose, stamp) for pk, purpose, stamp in
            OldConversation.objects.values_list('pk', 'purpose', 'last_message_at')
        }

        self.migrate_to_latest()

        rows = {c.pk: c for c in Conversation.objects.all()}
        self.assertEqual(set(rows), set(before), 'nothing was deleted')
        self.assertEqual(Message.objects.count(), len(before), 'no message was touched')
        self.assertEqual(
            {pk: (c.purpose, c.last_message_at) for pk, c in rows.items()}, before,
            'purposes and the history order are unchanged',
        )
        live_onboarding = sorted(
            pk for pk, c in rows.items() if c.purpose == 'onboarding' and c.is_active
        )
        self.assertEqual(live_onboarding, sorted([tied_last, only, live]))
        for pk in (oldest, tied_first, closed):
            self.assertFalse(rows[pk].is_active, pk)
        for pk in general:
            self.assertTrue(rows[pk].is_active)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Conversation.objects.create(user_id=many, purpose='onboarding')
        Conversation.objects.create(user_id=many, purpose='general')
        Conversation.objects.create(user_id=many, purpose='onboarding', is_active=False)

    def test_a_database_without_duplicates_is_left_exactly_as_it_was(self):
        OldUser = self.old.get_model('core', 'User')
        OldConversation = self.old.get_model('mentor', 'Conversation')
        owner = OldUser.objects.create(email='solo@example.com', password='!').pk
        kept = [
            OldConversation.objects.create(user_id=owner, purpose=p).pk
            for p in ('onboarding', 'general', 'check_in', 'planning')
        ]
        self.migrate_to_latest()
        self.assertEqual(
            list(Conversation.objects.order_by('pk').values_list('pk', 'is_active')),
            [(pk, True) for pk in kept],
        )
