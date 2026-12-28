from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from mentor.models import Conversation, Message
from onboarding.chat import OnboardingChat
from onboarding.models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft

from .helpers import adult, make_user, onboard, use_model

SECRET_ALLERGY = 'secret-allergen-xyz'
VISIBLE_NAME = 'Visible-Name-Value'
TRANSCRIPT_ANSWER = 'Zephyrine-Quokka'
GENERAL_CHAT_TEXT = 'Could you suggest a stretching routine?'


class AdminTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_superuser(email='root@example.com', password=None)
        self.client.force_login(self.staff)
        self.user = make_user()
        service = adult(self.user)
        service.answer('food.allergies', [SECRET_ALLERGY])
        service.answer('communication.preferred_name', VISIBLE_NAME)
        service.propose_draft('body.weight_kg', 73.7, source='legacy_profile')
        service.propose_draft('communication.language', 'en-IN', source='legacy_profile')

    def page(self, name, *args):
        return self.client.get(reverse(f'admin:{name}', args=args))

    def test_changelists_never_show_answer_values(self):
        for name in ('onboarding_profileanswer_changelist', 'onboarding_profileanswerdraft_changelist',
                     'onboarding_onboardingsession_changelist'):
            response = self.page(name)
            self.assertEqual(response.status_code, 200, name)
            self.assertNotContains(response, SECRET_ALLERGY)
            self.assertNotContains(response, VISIBLE_NAME)

    def test_sensitive_values_are_hidden_on_the_detail_pages_but_others_are_shown(self):
        allergy = ProfileAnswer.objects.get(field_id='food.allergies')
        name = ProfileAnswer.objects.get(field_id='communication.preferred_name')
        hidden = self.page('onboarding_profileanswer_change', allergy.pk)
        self.assertContains(hidden, '[hidden: sensitive]')
        self.assertNotContains(hidden, SECRET_ALLERGY)
        self.assertContains(self.page('onboarding_profileanswer_change', name.pk), VISIBLE_NAME)

        weight = ProfileAnswerDraft.objects.get(field_id='body.weight_kg')
        language = ProfileAnswerDraft.objects.get(field_id='communication.language')
        shown = self.page('onboarding_profileanswerdraft_change', weight.pk)
        self.assertContains(shown, '[hidden: sensitive]')
        # A value that cannot occur by chance in the page (ids, dates and the CSRF token never
        # contain a decimal point followed by this digit), unlike a bare "71".
        self.assertNotContains(shown, '73.7')
        self.assertContains(self.page('onboarding_profileanswerdraft_change', language.pk), 'en-IN')

    def test_answers_drafts_and_sessions_cannot_be_added_or_edited_by_hand(self):
        answer = ProfileAnswer.objects.first()
        draft = ProfileAnswerDraft.objects.first()
        session = OnboardingSession.objects.first()
        for add in ('onboarding_profileanswer_add', 'onboarding_profileanswerdraft_add',
                    'onboarding_onboardingsession_add'):
            self.assertEqual(self.page(add).status_code, 403, add)
        for name, obj in (('profileanswer', answer), ('profileanswerdraft', draft),
                          ('onboardingsession', session)):
            url = reverse(f'admin:onboarding_{name}_change', args=[obj.pk])
            before = type(obj).objects.get(pk=obj.pk).__dict__.copy()
            self.assertEqual(self.client.post(url, {'status': 'declined'}).status_code, 403)
            after = type(obj).objects.get(pk=obj.pk).__dict__
            self.assertEqual({k: v for k, v in before.items() if k != '_state'},
                             {k: v for k, v in after.items() if k != '_state'})

    def test_staff_can_still_delete_answers_to_honour_an_erasure_request(self):
        answer = ProfileAnswer.objects.get(field_id='food.allergies')
        response = self.client.post(
            reverse('admin:onboarding_profileanswer_delete', args=[answer.pk]), {'post': 'yes'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(ProfileAnswer.objects.filter(pk=answer.pk).exists())

    def test_the_profile_admin_shows_the_derived_state_and_mirrors_are_read_only(self):
        done = make_user()
        onboard(done)
        changelist = self.page('core_userprofile_changelist')
        self.assertContains(changelist, 'completed')
        self.assertContains(changelist, 'in progress')
        profile = self.user.profile
        change = self.page('core_userprofile_change', profile.pk)
        self.assertEqual(change.status_code, 200)
        self.assertNotContains(change, 'name="display_name"')
        self.assertNotContains(change, 'name="timezone"')
        self.assertNotContains(change, 'name="legacy_onboarding_completed"')
        response = self.client.post(
            reverse('admin:core_userprofile_change', args=[profile.pk]), {'display_name': 'Hacked'},
        )
        profile.refresh_from_db()
        self.assertNotEqual(profile.display_name, 'Hacked')
        self.assertIn(response.status_code, (200, 302))


@override_settings(AZURE_OPENAI_ENDPOINT='', AZURE_OPENAI_API_KEY='')
class TranscriptAdminTests(TestCase):
    """The onboarding conversation holds the answers word for word, so the admin treats it like
    the answers: who and when, never what."""

    def setUp(self):
        use_model(self)
        self.staff = get_user_model().objects.create_superuser(email='root@example.com', password=None)
        self.client.force_login(self.staff)
        self.user = make_user()
        chat, _ = OnboardingChat.start(self.user)
        chat.handle({'action': 'eligibility', 'adult': True})
        chat.handle({'action': 'answer', 'field_id': 'communication.preferred_name', 'value': TRANSCRIPT_ANSWER})
        self.onboarding = Conversation.objects.get(user=self.user, purpose=Conversation.Purpose.ONBOARDING)
        self.said = Message.objects.filter(
            conversation=self.onboarding, role=Message.Role.USER, content__contains=TRANSCRIPT_ANSWER,
        ).get()
        general = Conversation.objects.create(user=self.user, purpose=Conversation.Purpose.GENERAL)
        self.general = Message.objects.create(conversation=general, role=Message.Role.USER, content=GENERAL_CHAT_TEXT)

    def page(self, name, *args):
        return self.client.get(reverse(f'admin:mentor_message_{name}', args=args))

    def test_the_message_list_hides_onboarding_text_but_not_other_chats(self):
        response = self.page('changelist')
        self.assertContains(response, '[hidden: onboarding conversation]')
        self.assertNotContains(response, TRANSCRIPT_ANSWER)
        self.assertContains(response, GENERAL_CHAT_TEXT)

    def test_an_onboarding_message_page_shows_no_text_and_cannot_change_it(self):
        response = self.page('change', self.said.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '[hidden: onboarding conversation]')
        self.assertNotContains(response, TRANSCRIPT_ANSWER)
        for field in ('content', 'tool_calls', 'tool_results'):
            self.assertNotContains(response, f'name="{field}"')
        self.client.post(
            reverse('admin:mentor_message_change', args=[self.said.pk]),
            {'conversation': self.onboarding.pk, 'role': 'user', 'content': 'overwritten'},
        )
        self.said.refresh_from_db()
        self.assertIn(TRANSCRIPT_ANSWER, self.said.content)

    def test_other_chats_are_shown_as_before(self):
        response = self.page('change', self.general.pk)
        self.assertContains(response, GENERAL_CHAT_TEXT)

    def test_no_page_that_names_a_message_quotes_it(self):
        for page in (self.page('delete', self.said.pk), self.page('history', self.said.pk)):
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, TRANSCRIPT_ANSWER)
        self.assertNotIn(TRANSCRIPT_ANSWER, str(self.said))
        self.assertNotIn(GENERAL_CHAT_TEXT, str(self.general))
