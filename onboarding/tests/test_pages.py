"""The onboarding conversation lifecycle (API) and the server-rendered onboarding pages."""
import json
import re
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from mentor.models import Conversation, Message
from onboarding import conversation as conversation_module
from onboarding.chat import OnboardingChat
from onboarding.llm import ProviderError
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft
from onboarding.services import ProfileService

from .helpers import (
    adult, answer_required, make_user, onboard, resolve_optional, switch_to_v2, tool_call, use_model,
)

EXACT_GREETING = (
    "You are speaking with Feel Good, your AI personal mentor. I'm here to help you define "
    "meaningful goals and guide you toward achieving them through personalized, actionable "
    "steps. How can I assist you today?"
)
NO_PROVIDER = override_settings(AZURE_OPENAI_ENDPOINT='', AZURE_OPENAI_API_KEY='')

CONVERSATION = reverse('api_onboarding_conversation')
CHAT = reverse('api_onboarding_chat')


@NO_PROVIDER
class ConversationLifecycleTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def contents(self, conversation=None):
        conversation = conversation or Conversation.objects.get(user=self.user)
        return [m.content for m in conversation.messages.all()]

    def test_reading_never_creates_anything(self):
        for _ in range(3):
            body = self.api.get(CONVERSATION).json()
            self.assertIsNone(body['conversation_id'])
            self.assertEqual(body['messages'], [])
            self.assertEqual(body['ui']['kind'], 'eligibility')
        self.assertFalse(Conversation.objects.exists())

    def test_starting_creates_one_conversation_with_the_greeting_first_and_the_first_question_next(self):
        response = self.api.post(CONVERSATION)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertTrue(body['created'])
        contents = [m['content'] for m in body['messages']]
        self.assertEqual(len(contents), 2)
        self.assertEqual(contents[0], EXACT_GREETING)
        self.assertIn('Are you 18 or older?', contents[1])
        self.assertEqual({m['role'] for m in body['messages']}, {'assistant'})
        conversation = Conversation.objects.get(user=self.user)
        self.assertEqual((conversation.purpose, conversation.is_active), ('onboarding', True))
        self.assertEqual(OnboardingSession.objects.get(user=self.user).conversation_id, conversation.pk)

    def test_a_repeat_request_returns_the_same_conversation_without_another_greeting(self):
        first = self.api.post(CONVERSATION).json()
        for _ in range(3):
            again = self.api.post(CONVERSATION)
            self.assertEqual(again.status_code, 200)
            self.assertFalse(again.json()['created'])
            self.assertEqual(again.json()['conversation_id'], first['conversation_id'])
            self.assertEqual([m['id'] for m in again.json()['messages']], [m['id'] for m in first['messages']])
        self.assertEqual(Conversation.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Message.objects.filter(content=EXACT_GREETING).count(), 1)

    def test_refreshing_the_chat_page_neither_creates_nor_duplicates(self):
        self.client.force_login(self.user)
        self.client.post(reverse('onboarding_start'))
        for _ in range(3):
            self.assertEqual(self.client.get(reverse('onboarding_chat')).status_code, 200)
            self.assertEqual(self.client.get(CONVERSATION).status_code, 200)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 2)

    def test_a_conversation_in_progress_carries_on_after_a_questionnaire_upgrade(self):
        first = self.api.post(CONVERSATION).json()
        self.api.post(CHAT, {'action': 'eligibility', 'adult': True}, format='json')
        switch_to_v2(self)
        again = self.api.post(CONVERSATION)
        self.assertEqual(again.status_code, 200, 'resumed, not refused as "already attached"')
        self.assertEqual(again.json()['conversation_id'], first['conversation_id'])
        self.assertFalse(again.json()['created'])
        self.assertEqual(Conversation.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Message.objects.filter(content=EXACT_GREETING).count(), 1)
        self.client.force_login(self.user)
        self.assertRedirects(
            self.client.post(reverse('onboarding_start')), reverse('onboarding_chat'), fetch_redirect_response=False,
        )

    def test_two_requests_that_race_end_up_in_the_same_conversation(self):
        winner, _ = OnboardingChat.start(self.user)
        real = conversation_module.active_conversation
        lookups = []

        def first_lookup_is_stale(user):
            lookups.append(1)
            return None if len(lookups) == 1 else real(user)

        with mock.patch.object(conversation_module, 'active_conversation', side_effect=first_lookup_is_stale):
            loser, created = OnboardingChat.start(self.user)

        self.assertFalse(created)
        self.assertEqual(loser.conversation.pk, winner.conversation.pk)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 2, 'a single greeting and a single opening question')

    def test_each_user_has_their_own_conversation(self):
        other = APIClient()
        other.force_authenticate(make_user())
        mine = self.api.post(CONVERSATION).json()['conversation_id']
        theirs = other.post(CONVERSATION).json()['conversation_id']
        self.assertNotEqual(mine, theirs)
        self.assertEqual(self.api.get(CONVERSATION).json()['conversation_id'], mine)

    def test_someone_under_18_gets_the_explanation_and_no_conversation(self):
        ProfileService(self.user).answer('eligibility.adult_confirmed', False)
        response = self.api.post(CONVERSATION)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'ineligible'))
        self.assertIn('18', response.json()['detail'])
        self.assertFalse(Conversation.objects.exists())

    def test_a_finished_user_cannot_start_onboarding_again(self):
        onboard(self.user)
        response = self.api.post(CONVERSATION)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'state_conflict'))
        self.assertTrue(self.api.get(CONVERSATION).json()['complete'])

    def test_finishing_closes_the_conversation_but_keeps_its_place_in_the_history(self):
        chat, _ = OnboardingChat.start(self.user)
        before = Conversation.objects.get(pk=chat.conversation.pk).last_message_at
        service = adult(self.user)
        answer_required(service)
        resolve_optional(service)
        service.complete(service.review()['review_digest'])
        closed = Conversation.objects.get(pk=chat.conversation.pk)
        self.assertFalse(closed.is_active)
        self.assertEqual(closed.last_message_at, before)
        self.assertEqual(self.api.get(CONVERSATION).json()['conversation_id'], None)

    def test_deleting_the_conversation_keeps_progress_and_the_next_start_resumes(self):
        chat, _ = OnboardingChat.start(self.user)
        chat.handle({'action': 'eligibility', 'adult': True})
        chat.handle({'action': 'answer', 'field_id': 'communication.preferred_name', 'value': 'Asha'})
        chat.handle({'action': 'answer', 'field_id': 'communication.timezone', 'value': 'Asia/Kolkata'})
        # Something the person confirmed outside the chat (the profile page) is real progress.
        ProfileService(self.user).answer('communication.language', 'en-IN')
        self.assertEqual(self.api.delete(CONVERSATION).status_code, 204)
        self.assertFalse(Conversation.objects.exists())
        self.assertFalse(ProfileAnswerDraft.objects.exists(), 'its unconfirmed suggestions go with it')
        self.assertTrue(ProfileAnswer.objects.get(field_id='eligibility.adult_confirmed').value)
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.language').value, 'en-IN')

        body = self.api.post(CONVERSATION).json()
        self.assertEqual(body['messages'][0]['content'], EXACT_GREETING)
        self.assertIn('Welcome back', body['messages'][1]['content'])
        self.assertEqual(body['ui']['field_id'], 'communication.preferred_name')

    def test_a_fresh_start_after_deleting_an_early_chat_is_not_called_a_return(self):
        chat, _ = OnboardingChat.start(self.user)
        chat.handle({'action': 'eligibility', 'adult': True})
        chat.handle({'action': 'answer', 'field_id': 'communication.preferred_name', 'value': 'Asha'})
        self.api.delete(CONVERSATION)                       # only a suggestion existed; it is gone
        body = self.api.post(CONVERSATION).json()
        self.assertNotIn('Welcome back', body['messages'][1]['content'])
        self.assertEqual(body['ui']['field_id'], 'communication.preferred_name')


@NO_PROVIDER
class ChatEndpointTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.model = use_model(self)

    def start(self):
        self.api.post(CONVERSATION)

    def turn(self, **payload):
        return self.api.post(CHAT, payload, format='json')

    def test_a_turn_needs_a_conversation_that_was_started_explicitly(self):
        response = self.turn(action='eligibility', adult=True)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conversation_required'))
        self.assertFalse(Conversation.objects.exists(), 'a turn never creates the conversation')

    def test_a_turn_returns_both_new_messages_and_what_to_offer_next(self):
        self.start()
        body = self.turn(action='eligibility', adult=True).json()
        self.assertEqual([m['role'] for m in body['messages']], ['user', 'assistant'])
        self.assertEqual(body['messages'][0]['content'], "I'm 18 or older")
        self.assertEqual(body['ui']['kind'], 'question')
        self.assertFalse(body['complete'])
        self.assertEqual(body['conversation_id'], Conversation.objects.get().pk)

    def test_malformed_turns_get_a_clear_400(self):
        self.start()
        for payload in ({}, {'action': 'dance'}, {'action': 'message', 'text': ''},
                        {'action': 'message', 'text': 'x' * 1001}, {'action': 'eligibility'},
                        {'action': 'answer', 'field_id': 'communication.timezone'}):
            with self.subTest(payload=payload):
                response = self.turn(**payload)
                self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_turn'))
        self.assertEqual(self.api.post(CHAT, [1, 2], format='json').json()['code'], 'invalid_turn')

    def test_a_provider_failure_is_a_502_with_nothing_saved(self):
        self.start()
        self.turn(action='eligibility', adult=True)
        before = (Message.objects.count(), ProfileAnswerDraft.objects.count())
        self.model.reads = [ProviderError('Timeout')]
        response = self.turn(action='message', text='Call me Asha')
        self.assertEqual((response.status_code, response.json()['code']), (502, 'provider_unavailable'))
        self.assertEqual((Message.objects.count(), ProfileAnswerDraft.objects.count()), before)

    def test_free_text_goes_through_the_validated_path_end_to_end(self):
        self.start()
        self.turn(action='eligibility', adult=True)
        self.model.reads = [[tool_call('communication.preferred_name', 'Asha')]]
        body = self.turn(action='message', text='Call me Asha').json()
        self.assertEqual(body['saved'], ['communication.preferred_name'])
        self.assertEqual(ProfileAnswerDraft.objects.get().value, 'Asha')
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.preferred_name').exists())

    def test_a_stale_answer_is_a_409(self):
        self.start()
        self.turn(action='eligibility', adult=True)
        response = self.turn(action='answer', field_id='food.budget', value='tight')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_conflict'))

    def test_a_chat_deleted_while_a_reply_was_being_read_is_a_409_not_a_server_error(self):
        self.start()
        self.turn(action='eligibility', adult=True)
        real = OnboardingChat._read_reply

        def read_then_another_window_deletes_the_chat(chat, planner, step, text):
            result = real(chat, planner, step, text)
            self.assertEqual(self.api.delete(CONVERSATION).status_code, 204)
            return result

        self.model.reads = [[tool_call('communication.preferred_name', 'Asha')]]
        with mock.patch.object(OnboardingChat, '_read_reply', read_then_another_window_deletes_the_chat):
            response = self.turn(action='message', text='Call me Asha')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_conflict'))
        self.assertFalse(ProfileAnswerDraft.objects.exists())

    def test_skip_and_decline_name_the_question_and_a_stale_window_gets_a_409(self):
        self.start()
        body = self.turn(action='eligibility', adult=True).json()
        for payload in ({'action': 'skip'}, {'action': 'decline'}, {'action': 'skip_section'},
                        {'action': 'decline_section'}):
            with self.subTest(payload=payload):
                response = self.turn(**payload)
                self.assertEqual((response.status_code, response.json()['code']), (400, 'invalid_turn'))
        shown = body['ui']['field_id']
        before = ProfileAnswer.objects.count()
        for payload in ({'action': 'skip', 'field_id': 'food.budget'},
                        {'action': 'decline', 'field_id': 'food.budget'},
                        {'action': 'decline_section', 'section_id': 'health_safety'}):
            with self.subTest(payload=payload):
                response = self.turn(**payload)
                self.assertEqual((response.status_code, response.json()['code']), (409, 'turn_conflict'))
        self.assertEqual(ProfileAnswer.objects.count(), before)
        done = self.turn(action='skip', field_id=shown)
        self.assertEqual(done.status_code, 200)
        self.assertEqual(ProfileAnswer.objects.get(field_id=shown).status, 'skipped')

    def test_someone_under_18_cannot_continue_but_can_correct_the_mistake(self):
        self.start()
        self.turn(action='eligibility', adult=True)
        declared = self.turn(action='eligibility', adult=False)
        self.assertEqual(declared.status_code, 200)
        body = declared.json()
        self.assertEqual((body['ui']['kind'], body['conversation_id']), ('ineligible', None))
        self.assertIn('18', body['messages'][1]['content'])
        self.assertFalse(Conversation.objects.exists(), 'the chat holding their answers is deleted')
        self.assertFalse(Message.objects.exists())

        blocked = self.turn(action='message', text='hello')
        self.assertEqual((blocked.status_code, blocked.json()['code']), (403, 'ineligible'),
                         'ineligible, not "start a conversation first"')
        self.assertEqual(self.api.post(CONVERSATION).status_code, 403)
        self.assertFalse(Conversation.objects.exists())

        # The way back is the explicit correction on the introduction page.
        self.client.force_login(self.user)
        self.client.post(reverse('onboarding_eligibility'), {'adult': 'yes'})
        fresh = self.api.post(CONVERSATION)
        self.assertEqual(fresh.status_code, 201)
        self.assertEqual(fresh.json()['ui']['kind'], 'question')

    def test_nobody_can_reach_the_chat_of_a_finished_onboarding(self):
        self.start()
        onboard(self.user)
        response = self.turn(action='message', text='hi')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'state_conflict'))

    def test_session_users_need_a_csrf_token_to_post_a_turn(self):
        browser = APIClient(enforce_csrf_checks=True)
        browser.force_login(self.user)
        self.assertEqual(browser.post(CONVERSATION).status_code, 403)
        self.assertFalse(Conversation.objects.exists())

    def test_every_endpoint_is_user_scoped_by_construction(self):
        self.start()
        other = APIClient()
        other.force_authenticate(make_user())
        self.assertEqual(other.post(CHAT, {'action': 'eligibility', 'adult': True}, format='json').status_code, 409)
        self.assertFalse(ProfileAnswer.objects.exists())

    def test_responses_are_never_cached(self):
        self.start()
        self.assertEqual(self.api.get(CONVERSATION)['Cache-Control'], 'no-store')
        self.assertEqual(self.turn(action='eligibility', adult=True)['Cache-Control'], 'no-store')


class IntroductionTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_it_explains_the_topics_optional_questions_saving_and_the_need_to_finish(self):
        page = self.client.get(reverse('onboarding'))
        self.assertContains(page, "Let's get to know you")
        for title in ('About you', 'Goals and motivation', 'Schedule and environment',
                      'Activity baseline', 'Food context', 'Health and safety', 'Habits and barriers'):
            self.assertContains(page, title)
        self.assertContains(page, 'optional')
        self.assertContains(page, 'rather not say')
        self.assertContains(page, 'progress is saved')
        self.assertContains(page, 'Finish this first')
        self.assertContains(page, '<button type="submit" class="btn btn-primary ob-start">')

    def test_there_is_no_way_to_skip_to_the_dashboard(self):
        page = self.client.get(reverse('onboarding'))
        self.assertNotContains(page, 'Skip for now')
        self.assertNotContains(page, reverse('dashboard'))

    def test_it_does_not_imply_that_consent_has_been_given(self):
        text = self.client.get(reverse('onboarding')).content.decode().lower()
        for phrase in ('you agree', 'you consent', 'by continuing', 'by starting', 'terms', 'you accept',
                       'consent has been'):
            self.assertNotIn(phrase, text)
        self.assertIn('processed by an ai service', text)

    def test_the_profile_page_does_not_contradict_the_disclosure_with_a_never_shared_claim(self):
        # The profile page stays reachable during onboarding, so it must say the same thing.
        text = self.client.get(reverse('profile')).content.decode().lower()
        self.assertNotIn('never shared', text)
        self.assertIn('processed by an ai service', text)

    def test_it_shows_progress_and_offers_to_continue_once_started(self):
        adult(self.user)
        OnboardingChat.start(self.user)
        page = self.client.get(reverse('onboarding'))
        self.assertContains(page, 'Continue')
        self.assertContains(page, "already covered 1 of")

    def test_someone_under_18_gets_a_respectful_explanation_and_a_way_to_correct_a_mistake(self):
        ProfileService(self.user).answer('eligibility.adult_confirmed', False)
        page = self.client.get(reverse('onboarding'))
        self.assertContains(page, 'for adults aged 18 and over')
        self.assertContains(page, 'I chose that by mistake')
        self.assertNotContains(page, reverse('onboarding_start'))

        self.client.post(reverse('onboarding_eligibility'), {'adult': 'yes'})
        self.assertEqual(ProfileService(self.user).eligibility(), 'adult_confirmed')
        self.assertNotContains(self.client.get(reverse('onboarding')), 'I chose that by mistake')

    def test_the_correction_form_only_accepts_a_clear_yes_or_no(self):
        self.assertEqual(self.client.post(reverse('onboarding_eligibility'), {'adult': 'maybe'}).status_code, 400)
        self.assertEqual(self.client.post(reverse('onboarding_eligibility'), {}).status_code, 400)
        self.assertEqual(self.client.get(reverse('onboarding_eligibility')).status_code, 405)
        self.assertFalse(ProfileAnswer.objects.exists())

    def test_a_finished_user_is_sent_to_the_completion_page(self):
        onboard(self.user)
        self.assertRedirects(
            self.client.get(reverse('onboarding')), reverse('onboarding_done'), fetch_redirect_response=False,
        )
        self.client.post(reverse('onboarding_eligibility'), {'adult': 'no'})
        self.assertEqual(ProfileService(self.user).eligibility(), 'adult_confirmed', 'finished users are untouched')

    def test_login_is_required(self):
        self.client.logout()
        for name in ('onboarding', 'onboarding_chat', 'onboarding_review', 'onboarding_done'):
            self.assertEqual(self.client.get(reverse(name))['Location'].split('?')[0], '/login/', name)
        for name in ('onboarding_start', 'onboarding_confirm', 'onboarding_eligibility'):
            self.assertEqual(self.client.post(reverse(name))['Location'].split('?')[0], '/login/', name)


@NO_PROVIDER
class StartAndChatPageTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)

    def test_starting_is_a_post_that_creates_once_and_resumes_after(self):
        self.assertEqual(self.client.get(reverse('onboarding_start')).status_code, 405)
        self.assertFalse(Conversation.objects.exists())
        first = self.client.post(reverse('onboarding_start'))
        self.assertRedirects(first, reverse('onboarding_chat'), fetch_redirect_response=False)
        self.client.post(reverse('onboarding_start'))
        self.client.post(reverse('onboarding_start'))
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 2)

    def test_the_chat_page_never_creates_a_conversation(self):
        response = self.client.get(reverse('onboarding_chat'))
        self.assertRedirects(response, reverse('onboarding'), fetch_redirect_response=False)
        self.assertFalse(Conversation.objects.exists())

    def test_the_chat_page_shows_the_saved_conversation_and_the_state_for_the_script(self):
        self.client.post(reverse('onboarding_start'))
        page = self.client.get(reverse('onboarding_chat'))
        self.assertContains(page, EXACT_GREETING.replace("'", '&#x27;'))
        self.assertContains(page, 'Are you 18 or older?')
        for element_id in ('ob-root', 'ob-messages', 'ob-controls', 'ob-form', 'ob-input', 'ob-ui'):
            self.assertContains(page, f'id="{element_id}"')
        match = re.search(r'<script id="ob-ui" type="application/json">(.*?)</script>', page.content.decode(), re.S)
        ui = json.loads(match.group(1))
        self.assertEqual(ui['kind'], 'eligibility')
        self.assertEqual(ui['progress']['addressed'], 0)
        self.assertContains(page, reverse('api_onboarding_chat'))
        self.assertContains(page, reverse('onboarding_review'))
        self.assertNotContains(page, 'class="dismiss"', msg_prefix='no alert banners from the messages framework')

    def test_without_javascript_adulthood_can_be_confirmed_and_the_questions_answered_on_their_own_pages(self):
        self.client.post(reverse('onboarding_start'))
        page = self.client.get(reverse('onboarding_chat'))
        self.assertContains(page, 'id="ob-fallback"')
        self.assertContains(page, f'action="{reverse("onboarding_eligibility")}"')
        for value in ('yes', 'no'):
            self.assertContains(page, f'name="adult" value="{value}"')
        self.assertContains(page, 'confirm your age above')
        # Before the fix this person could not get past the first question at all.
        self.assertRedirects(
            self.client.get(reverse('onboarding_review')), reverse('onboarding'), fetch_redirect_response=False,
        )

        response = self.client.post(
            reverse('onboarding_eligibility'), {'adult': 'yes', 'next': reverse('onboarding_review')},
        )
        self.assertRedirects(response, reverse('onboarding_review'), fetch_redirect_response=False)
        answer = ProfileAnswer.objects.get(field_id='eligibility.adult_confirmed')
        self.assertEqual((answer.value, answer.source), (True, 'form'), 'recorded as the person\'s own form post')

        self.assertEqual(self.client.get(reverse('onboarding_review')).status_code, 200)
        url = reverse('onboarding_answer', args=['communication.timezone'])
        self.client.post(url, {'action': 'save', 'value': 'Asia/Kolkata'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.timezone').value, 'Asia/Kolkata')

        gone = self.client.get(reverse('onboarding_chat'))
        self.assertNotContains(gone, 'id="ob-fallback"')
        self.assertNotContains(gone, 'confirm your age above')

    def test_choosing_under_18_in_the_plain_form_goes_to_the_explanation(self):
        self.client.post(reverse('onboarding_start'))
        response = self.client.post(
            reverse('onboarding_eligibility'), {'adult': 'no', 'next': reverse('onboarding_review')},
        )
        self.assertRedirects(response, reverse('onboarding'), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse('onboarding')), 'for adults aged 18 and over')
        self.assertFalse(Conversation.objects.exists())

    def test_the_plain_form_only_returns_to_a_local_page(self):
        for target, expected in (('https://evil.example/', reverse('onboarding')),
                                 ('//evil.example/', reverse('onboarding')),
                                 ('x', reverse('onboarding'))):
            with self.subTest(next=target):
                self.client.force_login(make_user())
                response = self.client.post(reverse('onboarding_eligibility'), {'adult': 'yes', 'next': target})
                self.assertEqual(response['Location'], expected)

    def test_someone_under_18_is_not_taken_into_the_conversation(self):
        self.client.post(reverse('onboarding_start'))
        OnboardingChat(self.user, Conversation.objects.get()).handle({'action': 'eligibility', 'adult': False})
        self.assertRedirects(
            self.client.get(reverse('onboarding_chat')), reverse('onboarding'), fetch_redirect_response=False,
        )
        self.client.post(reverse('onboarding_start'))
        self.assertFalse(Conversation.objects.exists(), 'their chat was deleted and none is started for them')
        self.assertFalse(Message.objects.exists())

    def test_a_finished_user_is_sent_to_the_completion_page(self):
        self.client.post(reverse('onboarding_start'))
        onboard(self.user)
        self.assertRedirects(
            self.client.get(reverse('onboarding_chat')), reverse('onboarding_done'), fetch_redirect_response=False,
        )
        self.assertRedirects(
            self.client.post(reverse('onboarding_start')), reverse('onboarding_done'), fetch_redirect_response=False,
        )


@NO_PROVIDER
class ReviewAndCompletionPageTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.service = adult(self.user)

    def digest(self, page):
        return re.search(r'name="review_digest" value="([0-9a-f]{64})"', page.content.decode()).group(1)

    def test_it_needs_confirmed_adulthood(self):
        other = make_user()
        self.client.force_login(other)
        self.assertRedirects(
            self.client.get(reverse('onboarding_review')), reverse('onboarding'), fetch_redirect_response=False,
        )

    def test_it_lists_everything_in_plain_language_with_missing_answers_marked(self):
        self.service.answer('communication.timezone', 'Asia/Kolkata')
        self.service.answer('goals.focus_areas', ['build_muscle', 'eat_healthier'])
        self.service.skip('communication.language')
        self.service.decline('health.injuries')
        page = self.client.get(reverse('onboarding_review'))
        self.assertContains(page, 'Asia/Kolkata')
        self.assertContains(page, '1. Build muscle')
        self.assertContains(page, 'Skipped')
        self.assertContains(page, 'Preferred not to say')
        self.assertContains(page, 'Not answered yet')
        self.assertRegex(page.content.decode(), r'Answer\s*</a>')
        self.assertNotContains(page, 'Are you 18 or older')
        self.assertNotContains(page, 'Is there any movement you find difficult',
                               msg_prefix='volunteered topics are not listed as missing')

    def test_confirming_is_disabled_until_every_question_is_addressed(self):
        page = self.client.get(reverse('onboarding_review'))
        self.assertContains(page, 'disabled aria-disabled="true"')
        answer_required(self.service)
        resolve_optional(self.service)
        page = self.client.get(reverse('onboarding_review'))
        self.assertNotContains(page, 'disabled aria-disabled="true"')

    def test_suggestions_are_shown_as_waiting_for_confirmation(self):
        chat, _ = OnboardingChat.start(self.user)
        chat.handle({'action': 'answer', 'field_id': 'communication.preferred_name', 'value': 'Asha'})
        page = self.client.get(reverse('onboarding_review'))
        self.assertContains(page, 'To confirm')
        self.assertContains(page, 'Asha')
        self.assertContains(page, 'from your onboarding chat')

    def test_confirming_promotes_suggestions_completes_and_unlocks_the_rest(self):
        chat, _ = OnboardingChat.start(self.user)
        chat.handle({'action': 'answer', 'field_id': 'communication.preferred_name', 'value': 'Asha'})
        answer_required(self.service)
        resolve_optional(self.service)
        self.service.propose_draft('communication.preferred_name', 'Asha', conversation=chat.conversation,
                                   replace_resolved=True)
        page = self.client.get(reverse('onboarding_review'))
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)

        response = self.client.post(reverse('onboarding_confirm'), {'review_digest': self.digest(page)})

        self.assertRedirects(response, reverse('onboarding_done'), fetch_redirect_response=False)
        self.assertTrue(self.service.is_onboarded())
        self.assertEqual(ProfileAnswer.objects.get(field_id='communication.preferred_name').value, 'Asha')
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        self.assertFalse(Conversation.objects.get(pk=chat.conversation.pk).is_active)

    def test_a_wrong_or_missing_digest_confirms_nothing(self):
        answer_required(self.service)
        resolve_optional(self.service)
        for data in ({'review_digest': 'f' * 64}, {'review_digest': ''}, {}, {'review_digest': 'é' * 64}):
            with self.subTest(data=data):
                response = self.client.post(reverse('onboarding_confirm'), data, follow=True)
                self.assertEqual(response.redirect_chain[-1][0], reverse('onboarding_review'))
                self.assertFalse(self.service.is_onboarded())

    def test_answers_that_changed_since_the_review_are_not_confirmed(self):
        answer_required(self.service)
        resolve_optional(self.service)
        digest = self.digest(self.client.get(reverse('onboarding_review')))
        self.service.answer('food.budget', 'tight')
        response = self.client.post(reverse('onboarding_confirm'), {'review_digest': digest}, follow=True)
        self.assertContains(response, 'changed since you reviewed')
        self.assertFalse(self.service.is_onboarded())

    def test_unanswered_questions_block_confirmation_even_with_a_valid_looking_digest(self):
        page = self.client.get(reverse('onboarding_review'))
        response = self.client.post(
            reverse('onboarding_confirm'), {'review_digest': self.digest(page)}, follow=True,
        )
        self.assertContains(response, 'still need')
        self.assertFalse(self.service.is_onboarded())

    def test_the_completion_page_only_opens_after_server_side_validation(self):
        self.assertRedirects(
            self.client.get(reverse('onboarding_done')), reverse('onboarding'), fetch_redirect_response=False,
        )
        onboard(make_user())  # someone else finishing changes nothing for this user
        self.assertEqual(self.client.get(reverse('onboarding_done')).status_code, 302)

    def test_the_completion_page_explains_missing_safety_information(self):
        onboard(self.user)
        page = self.client.get(reverse('onboarding_done'))
        self.assertContains(page, "You're all set")
        self.assertContains(page, 'health and safety details are missing')
        self.assertContains(page, 'more general or')
        self.assertContains(page, "isn't a medical check or clearance")
        self.assertContains(page, reverse('onboarding_review'))

    def test_the_missing_topics_are_named_the_way_a_person_would_say_them(self):
        onboard(self.user)
        page = self.client.get(reverse('onboarding_done'))
        for label in ('Food allergies and intolerances', 'Injuries and movement limitations',
                      'Health conditions and medication',
                      "Your clinician&#x27;s advice about exercise or food"):
            self.assertContains(page, label)
        self.assertNotContains(page, 'the user reported', msg_prefix='no developer wording')

    def test_topics_the_user_did_cover_are_not_listed_as_missing(self):
        service = adult(self.user)
        answer_required(service)
        resolve_optional(service)
        service.answer('food.allergies', [])
        service.answer('food.intolerances', [])
        service.complete(service.review()['review_digest'])
        page = self.client.get(reverse('onboarding_done'))
        self.assertNotContains(page, 'Food allergies and intolerances')
        self.assertContains(page, 'Injuries and movement limitations')

    def test_review_stays_available_after_completion_for_corrections(self):
        onboard(self.user)
        page = self.client.get(reverse('onboarding_review'))
        self.assertContains(page, 'Change')
        self.assertNotContains(page, 'Confirm and finish')
        self.assertContains(page, reverse('profile'))


@NO_PROVIDER
class AnswerPageTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.client.force_login(self.user)
        self.service = adult(self.user)

    def url(self, field_id):
        return reverse('onboarding_answer', args=[field_id])

    def test_saving_records_the_answer_and_returns_to_the_review(self):
        response = self.client.post(self.url('food.budget'), {'action': 'save', 'value': 'tight'})
        self.assertRedirects(response, reverse('onboarding_review'), fetch_redirect_response=False)
        answer = ProfileAnswer.objects.get(field_id='food.budget')
        self.assertEqual((answer.value, answer.source, answer.status), ('tight', 'form', 'confirmed'))

    def test_invalid_input_is_explained_and_changes_nothing(self):
        response = self.client.post(self.url('communication.timezone'), {'action': 'save', 'value': 'Mars/Base'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'IANA timezone')
        self.assertFalse(ProfileAnswer.objects.filter(field_id='communication.timezone').exists())
        response = self.client.post(self.url('food.budget'), {'action': 'save'})
        self.assertContains(response, 'Choose one of the options')

    def test_skip_decline_and_remove(self):
        self.client.post(self.url('food.budget'), {'action': 'skip'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').status, 'skipped')
        self.client.post(self.url('food.budget'), {'action': 'decline'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').status, 'declined')
        self.client.post(self.url('food.budget'), {'action': 'save', 'value': 'tight'})
        self.client.post(self.url('food.budget'), {'action': 'clear'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').status, 'unknown')

    def test_required_questions_cannot_be_skipped_here_either(self):
        page = self.client.get(self.url('activity.current_level'))
        self.assertNotContains(page, 'value="skip"')
        self.assertContains(page, "can't be skipped")
        response = self.client.post(self.url('activity.current_level'), {'action': 'skip'})
        self.assertContains(response, 'required')
        self.assertFalse(ProfileAnswer.objects.filter(field_id='activity.current_level').exists())

    def test_a_suggestion_can_be_accepted_or_discarded(self):
        chat, _ = OnboardingChat.start(self.user)
        self.service.propose_draft('food.budget', 'tight', conversation=chat.conversation)
        page = self.client.get(self.url('food.budget'))
        self.assertContains(page, 'Use the suggestion')
        self.client.post(self.url('food.budget'), {'action': 'accept'})
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').source, 'chat')
        self.service.propose_draft('food.budget', 'flexible', conversation=chat.conversation)
        self.client.post(self.url('food.budget'), {'action': 'discard'})
        self.assertFalse(ProfileAnswerDraft.objects.exists())
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').value, 'tight')

    def test_the_page_shows_the_current_answer_and_where_it_came_from(self):
        self.service.answer('food.budget', 'tight')
        page = self.client.get(self.url('food.budget'))
        self.assertContains(page, 'Confirmed')
        self.assertContains(page, 'entered by you')
        self.assertContains(page, 'value="tight" checked')

    def test_after_onboarding_edits_are_recorded_as_profile_edits_and_return_to_the_profile(self):
        onboard(self.user)
        response = self.client.post(self.url('food.budget'), {'action': 'save', 'value': 'flexible'})
        self.assertRedirects(response, reverse('profile'), fetch_redirect_response=False)
        self.assertEqual(ProfileAnswer.objects.get(field_id='food.budget').source, 'profile_edit')

    def test_the_return_address_must_be_local(self):
        for target, expected in (('/onboarding/chat/', '/onboarding/chat/'),
                                 ('https://evil.example/', reverse('onboarding_review')),
                                 ('//evil.example/', reverse('onboarding_review')),
                                 ('x', reverse('onboarding_review')),
                                 ('foo bar', reverse('onboarding_review')),
                                 ('?x=1', reverse('onboarding_review'))):
            with self.subTest(next=target):
                response = self.client.post(self.url('food.budget'), {'action': 'skip', 'next': target})
                self.assertEqual(response['Location'], expected)

    def test_unknown_questions_and_the_eligibility_question_are_not_found_here(self):
        self.assertEqual(self.client.get(self.url('nope.nothing')).status_code, 404)
        self.assertEqual(self.client.get(self.url('eligibility.adult_confirmed')).status_code, 404)

    def test_unknown_actions_are_refused(self):
        self.assertEqual(self.client.post(self.url('food.budget'), {'action': 'explode'}).status_code, 400)

    def test_adulthood_is_needed_before_anything_can_be_answered(self):
        self.client.force_login(make_user())
        self.assertRedirects(
            self.client.get(self.url('food.budget')), reverse('onboarding'), fetch_redirect_response=False,
        )
        self.client.post(self.url('food.budget'), {'action': 'save', 'value': 'tight'})
        self.assertEqual(ProfileAnswer.objects.filter(field_id='food.budget').count(), 0)
