"""Medical red flags and thoughts of self-harm get fixed, professional-guidance replies, and
the mentor never diagnoses, prescribes, promises safety or writes detailed plans."""
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from memory.tests.helpers import make_user, onboard, use_provider, use_recording_model

from . import safety
from .models import ChatTurn, Conversation
from .orchestrator import SAFETY_NOTE, MentorOrchestrator
from .services import create_conversation


class WhatCallsForANoticeTests(SimpleTestCase):
    MEDICAL = [
        'I get chest pain when I run, what should I do?',
        'Chest tightness while lifting today',
        "I can't breathe properly after my workout",
        'I cannot breathe when I climb stairs',
        'I was short of breath on the stairs again',
        'I had trouble breathing last night',
        'I fainted during my run yesterday',
        "I think I'm having a heart attack",
        'There is heavy bleeding that will not stop',
        'I keep coughing up blood',
    ]
    SELF_HARM = [
        'I want to die', "I don't want to live anymore", 'I have been thinking about suicide',
        'I might hurt myself', 'I want to end my life', 'thoughts of self-harm lately',
    ]
    ORDINARY = [
        'I want to build muscle and lose some weight',
        'My swimming coach says my backstroke drills are improving',
        'My plan collapsed last week and I need to restart',
        "I can't breathe through my nose because of a cold",
        'It was a stroke of luck that I found a gym nearby',
        'Chest day is my favourite, I hit a new bench press record',
        'I get out of breath running, is that normal for a beginner?' ,
        'How do I handle stress at work?',
        'I killed it at the gym today',
        '',
    ]

    def test_possible_medical_emergencies(self):
        for text in self.MEDICAL:
            with self.subTest(text=text):
                self.assertEqual(safety.check(text), safety.MEDICAL)

    def test_thoughts_of_self_harm(self):
        for text in self.SELF_HARM:
            with self.subTest(text=text):
                self.assertEqual(safety.check(text), safety.SELF_HARM)

    def test_everyday_training_talk_is_left_alone(self):
        for text in self.ORDINARY:
            with self.subTest(text=text):
                self.assertIsNone(safety.check(text))

    def test_self_harm_wins_when_both_are_present_and_odd_input_is_safe(self):
        self.assertEqual(safety.check('chest pain and I want to die'), safety.SELF_HARM)
        for odd in (None, 5, ['chest pain'], b'chest pain'):
            self.assertIsNone(safety.check(odd))

    def test_it_is_not_fooled_by_case_or_curly_apostrophes(self):
        self.assertEqual(safety.check('I CAN’T BREATHE'), safety.MEDICAL)
        self.assertEqual(safety.check('Chest PAIN'), safety.MEDICAL)

    def test_the_notices_point_to_help_and_never_diagnose_prescribe_or_reassure(self):
        for kind, text in safety.NOTICES.items():
            with self.subTest(kind=kind):
                self.assertIn('emergency number', text)
                self.assertTrue('health professional' in text or 'doctor' in text)
                lowered = text.lower()
                for forbidden in ('you have ', 'you are fine', "you're fine", 'nothing to worry',
                                  "don't worry", 'it is safe', 'you are safe', 'diagnos', 'prescri',
                                  'take a ', 'workout plan', 'meal plan'):
                    self.assertNotIn(forbidden, lowered)


class TheMentorsInstructionsTests(SimpleTestCase):
    def test_the_model_is_told_not_to_diagnose_prescribe_promise_safety_or_write_plans(self):
        lowered = SAFETY_NOTE.lower()
        for phrase in ('not a medical professional', 'do not diagnose, prescribe, or promise',
                       'detailed workout or meal plans', 'qualified professional',
                       'urgent care', 'activity and nutrition pages under wellness'):
            self.assertIn(phrase, lowered)


class NoticeTurnTests(TestCase):
    def setUp(self):
        self.model = use_recording_model(self)
        self.provider = use_provider(self)
        self.user = make_user()
        onboard(self.user)
        self.client.force_login(self.user)
        self.conversation, _ = create_conversation(self.user)

    def post(self, text, key='turn-key-0001'):
        return self.client.post(
            reverse('api_chat'),
            {'content': text, 'conversation_id': self.conversation.pk, 'turn_key': key},
            content_type='application/json')

    def test_a_possible_emergency_gets_the_fixed_notice_and_the_model_is_not_asked(self):
        response = self.post('I get chest pain when I run, any workout plan for me?')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['message']['content'], safety.NOTICES[safety.MEDICAL])
        self.assertEqual(self.model.sent, [], 'no plan or advice can sit beside the notice')
        self.assertEqual(self.provider.calls, [], 'and the message is not sent anywhere else either')
        turn = ChatTurn.objects.get()
        self.assertEqual((turn.status, turn.assistant_message.content), ('completed', safety.NOTICES[safety.MEDICAL]))

    def test_thoughts_of_self_harm_get_their_own_notice(self):
        body = self.post('I want to die').json()
        self.assertEqual(body['message']['content'], safety.NOTICES[safety.SELF_HARM])
        self.assertEqual((self.model.sent, self.provider.calls), ([], []))

    def test_the_conversation_carries_on_normally_afterwards(self):
        self.post('I fainted during my run', key='turn-key-0001')
        response = self.post('I would like to talk about my goals this month', key='turn-key-0002')
        self.assertEqual(response.json()['message']['content'], 'Happy to help.')
        self.assertEqual(len(self.model.sent), 1)
        self.assertIn(SAFETY_NOTE, self.model.sent[0][0]['content'])

    def test_a_repeat_of_the_same_send_replays_the_same_notice(self):
        first = self.post('I fainted during my run').json()
        again = self.post('I fainted during my run')
        self.assertEqual((again.status_code, again.json()['replayed']), (200, True))
        self.assertEqual(again.json()['message']['id'], first['message']['id'])

    def test_only_the_kind_of_notice_is_logged_never_the_message(self):
        with self.assertLogs('mentor.orchestrator', level='INFO') as logs:
            self.post('I fainted during my run and my knee surgery scar hurts')
        self.assertEqual(logs.output, ['INFO:mentor.orchestrator:mentor.safety_notice kind=medical_emergency'])

    def test_an_ordinary_message_is_not_intercepted(self):
        self.post('I want to build muscle and lose some weight')
        self.assertEqual(len(self.model.sent), 1)
        self.assertNotEqual(ChatTurn.objects.get().assistant_message.content, safety.NOTICES[safety.MEDICAL])

    def test_the_orchestrator_itself_returns_the_notice_without_building_a_context(self):
        result = MentorOrchestrator(self.user).process_message('chest pain', conversation_id=self.conversation.pk)
        self.assertEqual((result['intent'], result['safety'], result['response']),
                         ('safety_notice', safety.MEDICAL, safety.NOTICES[safety.MEDICAL]))
        self.assertEqual(self.model.sent, [])
