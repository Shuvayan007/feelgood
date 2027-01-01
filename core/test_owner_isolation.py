"""Every record belongs to one user, and every API and page proves it.

User A owns a record of each kind; user B (also onboarded, signed in) goes after them through
every route: lists, details, edits, deletes, nested creation, references and summaries.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from reportlab import rl_config

from finance.models import ExpenseCategory, FinancialRecord
from goals.models import Action, Goal, LifeDirection, Milestone
from habits.models import Habit, HabitLog
from memory.models import MemoryEntry
from mentor.models import Conversation, Message, Proposal
from onboarding.models import ProfileAnswer
from onboarding.tests.helpers import make_user, onboard
from wellness.models import ActivityEntry, BodyMeasurement, LiftEntry, MealEntry, WellnessRecord


class OwnerIsolationTestCase(TestCase):
    def setUp(self):
        self.alice = make_user('alice')
        self.bob = make_user('bob')
        onboard(self.alice)
        onboard(self.bob)
        today = date(2026, 1, 15)
        self.direction = LifeDirection.objects.create(user=self.alice, title='Be healthier')
        self.goal = Goal.objects.create(
            user=self.alice, title="Alice's goal", category='fitness', time_horizon='short',
            status='active', life_direction=self.direction,
        )
        self.milestone = Milestone.objects.create(goal=self.goal, title="Alice's milestone")
        self.action = Action.objects.create(
            milestone=self.milestone, title="Alice's action", action_type='one_time')
        self.habit = Habit.objects.create(
            user=self.alice, title="Alice's habit", frequency='daily', goal=self.goal)
        self.log = HabitLog.objects.create(habit=self.habit, logged_date=today)
        self.category = ExpenseCategory.objects.create(user=self.alice, name="Alice's groceries")
        self.record = FinancialRecord.objects.create(
            user=self.alice, category=self.category, record_type='expense', amount=Decimal('10.00'),
            recorded_date=today, description="Alice's receipt")
        self.wellness = WellnessRecord.objects.create(
            user=self.alice, goal=self.goal, record_type='workout', data={'minutes': 30},
            recorded_date=today, notes="Alice's notes")
        self.conversation = Conversation.objects.create(user=self.alice)
        self.message = Message.objects.create(
            conversation=self.conversation, role='user', content="Alice's private message")
        self.proposal = Proposal.objects.create(
            user=self.alice, proposal_type='new_goal', payload={'title': "Alice's proposal"})
        self.memory = MemoryEntry.objects.create(
            user=self.alice, memory_type='fact', content="Alice's memory")
        self.client.force_login(self.bob)

    def ids(self, response):
        body = response.json()
        rows = body['results'] if isinstance(body, dict) and 'results' in body else body
        return {row['id'] for row in rows}


class DetailRoutesTests(OwnerIsolationTestCase):
    def detail_urls(self):
        return {
            'goal': reverse('goals_api:goal-detail', args=[self.goal.pk]),
            'milestone': reverse('goals_api:milestone-detail', args=[self.goal.pk, self.milestone.pk]),
            'habit': reverse('habits_api:habit-detail', args=[self.habit.pk]),
            'financial record': reverse('finance_api:record-detail', args=[self.record.pk]),
            'wellness record': reverse('wellness_api:record-detail', args=[self.wellness.pk]),
        }

    def test_nobody_can_read_change_or_delete_someone_elses_record(self):
        for name, url in self.detail_urls().items():
            for method in ('get', 'put', 'patch', 'delete'):
                with self.subTest(record=name, method=method):
                    response = getattr(self.client, method)(
                        url, {'title': 'taken over', 'description': 'taken over'},
                        content_type='application/json') if method != 'get' else self.client.get(url)
                    self.assertEqual(response.status_code, 404)
        self.goal.refresh_from_db()
        self.assertEqual(self.goal.title, "Alice's goal")
        for model in (Goal, Milestone, Habit, FinancialRecord, WellnessRecord):
            self.assertTrue(model.objects.exists(), model.__name__)
        self.assertEqual(Habit.objects.get().title, "Alice's habit")

    def test_the_owner_can_still_use_them(self):
        self.client.force_login(self.alice)
        for name, url in self.detail_urls().items():
            with self.subTest(record=name):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_nested_things_are_reached_only_through_a_parent_you_own(self):
        cases = [
            ('post', reverse('goals_api:milestone-list', args=[self.goal.pk]), {'title': 'sneaky'}),
            ('post', reverse('goals_api:action-list', args=[self.milestone.pk]),
             {'title': 'sneaky', 'action_type': 'one_time'}),
            ('post', reverse('habits_api:habit-log', args=[self.habit.pk]),
             {'logged_date': '2026-01-16', 'count': 1}),
        ]
        for method, url, body in cases:
            with self.subTest(url=url):
                response = getattr(self.client, method)(url, body, content_type='application/json')
                self.assertEqual(response.status_code, 404)
        for url in (
            reverse('goals_api:milestone-list', args=[self.goal.pk]),
            reverse('goals_api:action-list', args=[self.milestone.pk]),
            reverse('habits_api:habit-history', args=[self.habit.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertIn(response.status_code, (200, 404))
                if response.status_code == 200:
                    self.assertEqual(self.ids(response), set())
        self.assertEqual((Milestone.objects.count(), Action.objects.count(), HabitLog.objects.count()), (1, 1, 1))


class ListRoutesTests(OwnerIsolationTestCase):
    def test_lists_show_only_the_callers_own_records(self):
        mine = {
            'goals_api:goal-list': Goal.objects.create(
                user=self.bob, title="Bob's goal", category='fitness', time_horizon='short'),
            'habits_api:habit-list': Habit.objects.create(user=self.bob, title='Run', frequency='daily'),
            'finance_api:record-list': FinancialRecord.objects.create(
                user=self.bob, record_type='income', amount=Decimal('5'), recorded_date=date(2026, 1, 1)),
            'finance_api:category-list': ExpenseCategory.objects.create(user=self.bob, name="Bob's"),
            'wellness_api:record-list': WellnessRecord.objects.create(
                user=self.bob, record_type='sleep', data={}, recorded_date=date(2026, 1, 1)),
        }
        for name, record in mine.items():
            with self.subTest(route=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.ids(response), {record.pk})

    def test_summaries_and_the_dashboard_count_only_the_callers_data(self):
        finance = self.client.get(reverse('finance_api:summary')).json()
        self.assertEqual(Decimal(str(finance['total_expenses'])), Decimal('0'))
        self.assertEqual(self.client.get(reverse('wellness_api:summary')).json()['summary'], [])
        dashboard = self.client.get(reverse('api_dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotIn("Alice", dashboard.content.decode())

    def test_mentor_proposals_and_conversations_are_the_callers_own(self):
        self.assertEqual(self.ids(self.client.get(reverse('api_proposals'))), set())
        self.assertEqual(self.ids(self.client.get(reverse('api_conversations'))), set())
        self.assertEqual(self.ids(self.client.get(reverse('memory_api:memory-list'))), set())


class MentorAndMemoryRoutesTests(OwnerIsolationTestCase):
    def test_someone_elses_conversation_cannot_be_read_deleted_or_written_to(self):
        cases = [
            ('get', reverse('api_conversation_messages', args=[self.conversation.pk]), None),
            ('delete', reverse('api_conversation_delete', args=[self.conversation.pk]), None),
            ('get', reverse('api_chat_turn', args=[self.conversation.pk, 'some-turn-key']), None),
            ('post', reverse('api_chat'), {'content': 'hello there', 'conversation_id': self.conversation.pk}),
            ('get', reverse('chat_conversation', args=[self.conversation.pk]), None),
        ]
        for method, url, body in cases:
            with self.subTest(method=method, url=url):
                client = getattr(self.client, method)
                response = client(url, body, content_type='application/json') if body else client(url)
                self.assertEqual(response.status_code, 404)
        self.assertEqual(self.conversation.messages.count(), 1)
        self.assertTrue(Conversation.objects.filter(pk=self.conversation.pk).exists())

    def test_someone_elses_proposal_cannot_be_approved_or_rejected(self):
        for name in ('api_proposal_approve', 'api_proposal_reject'):
            with self.subTest(route=name):
                self.assertEqual(self.client.post(reverse(name, args=[self.proposal.pk])).status_code, 404)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, 'pending')

    def test_someone_elses_memory_cannot_be_deleted(self):
        response = self.client.delete(reverse('memory_api:memory-delete', args=[self.memory.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(MemoryEntry.objects.filter(pk=self.memory.pk).exists())

    def test_the_chat_page_lists_only_the_callers_conversations(self):
        html = self.client.get(reverse('chat')).content.decode()
        self.assertNotIn(f'data-delete-conversation="{self.conversation.pk}"', html)
        self.assertNotIn("Alice's private message", html)

    def test_the_goal_page_of_someone_else_is_not_found(self):
        self.assertEqual(self.client.get(reverse('goal_detail', args=[self.goal.pk])).status_code, 404)


class WeekPagesTests(OwnerIsolationTestCase):
    def setUp(self):
        super().setUp()
        self.activity = ActivityEntry.objects.create(
            user=self.alice, day=0, activity='walking', title="Alice's walk", minutes=20)
        self.meal = MealEntry.objects.create(
            user=self.alice, day=0, slot='lunch', title="Alice's lunch", source='suggested')

    def test_someone_elses_entry_cannot_be_opened_changed_or_removed(self):
        for name, entry in (('activity_entry', self.activity), ('nutrition_entry', self.meal)):
            url = reverse(name, args=[entry.pk])
            for response in (
                self.client.get(url), self.client.post(url, {'action': 'remove'}),
                self.client.post(url, {'action': 'save', 'day': 1, 'title': 'taken over', 'activity': 'walking',
                                       'slot': 'lunch', 'minutes': 5}),
            ):
                with self.subTest(route=name):
                    self.assertEqual(response.status_code, 404)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.title, "Alice's walk")

    def test_pages_show_and_change_only_the_callers_own_week(self):
        for name in ('wellness', 'activity', 'nutrition', 'lifts', 'body'):
            with self.subTest(route=name):
                self.assertNotContains(self.client.get(reverse(name)), 'Alice')
        for name in ('activity_generate', 'nutrition_generate', 'activity_clear', 'nutrition_clear'):
            self.client.post(reverse(name))
        self.assertTrue(ActivityEntry.objects.filter(pk=self.activity.pk).exists())
        self.assertTrue(MealEntry.objects.filter(pk=self.meal.pk).exists())

    def test_a_download_holds_only_the_callers_own_week(self):
        for name in ('activity_pdf', 'nutrition_pdf'):
            with self.subTest(route=name), mock.patch.object(rl_config, 'pageCompression', 0):
                content = self.client.get(reverse(name)).content
                self.assertTrue(content.startswith(b'%PDF'))
                self.assertNotIn(b'Alice', content)

    def test_someone_elses_logs_cannot_be_seen_or_removed(self):
        measured = BodyMeasurement.objects.create(
            user=self.alice, date=date(2026, 1, 5), weight_kg=Decimal('64.5'), note="Alice's note")
        lifted = LiftEntry.objects.create(
            user=self.alice, date=date(2026, 1, 5), exercise="Alice's press", key='alicepres', weight_kg=40, load='each')
        for name in ('wellness', 'body', 'lifts'):
            self.assertNotContains(self.client.get(reverse(name)), 'Alice')
        self.assertEqual(self.client.get(reverse('lift'), {'name': "Alice's press"}).status_code, 404)
        for name, entry in (('body_remove', measured), ('lift_remove', lifted)):
            self.assertEqual(self.client.post(reverse(name, args=[entry.pk])).status_code, 404)
            self.assertTrue(type(entry).objects.filter(pk=entry.pk).exists())

    def test_someone_elses_session_gives_away_nothing_on_the_log_page(self):
        url = reverse('activity_log', args=[self.activity.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        # Logging from it is no different from logging without a session: it lands in one's own log.
        self.client.post(url, {
            'date': '2026-01-05', 'unit': 'kg', 'lift-TOTAL_FORMS': 1, 'lift-INITIAL_FORMS': 1,
            'lift-0-exercise': 'Squat', 'lift-0-load': 'plates', 'lift-0-weight': 50, 'lift-0-reps': 5})
        self.assertEqual([entry.user for entry in LiftEntry.objects.all()], [self.bob])


class ReferencesStayInsideOneUsersDataTests(OwnerIsolationTestCase):
    """A reference to someone else's record is refused exactly like one that does not exist, so
    nothing can be attached to another user's data and no id can be probed for."""

    MISSING = 999999

    def own_goal(self):
        return Goal.objects.create(
            user=self.bob, title="Bob's goal", category='fitness', time_horizon='short')

    def post(self, name, body, **kwargs):
        return self.client.post(reverse(name, **kwargs), body, content_type='application/json')

    def assert_refused_like_unknown(self, name, field, build, theirs):
        refused = self.post(name, build(theirs))
        unknown = self.post(name, build(self.MISSING))
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertEqual(
            refused.json()[field][0].replace(str(theirs), 'N'),
            unknown.json()[field][0].replace(str(self.MISSING), 'N'),
            'the refusal must not tell an existing id from a missing one',
        )

    def test_a_habit_cannot_be_attached_to_someone_elses_goal(self):
        self.assert_refused_like_unknown(
            'habits_api:habit-list', 'goal',
            lambda goal: {'title': 'x', 'frequency': 'daily', 'goal': goal}, self.goal.pk)
        self.assertFalse(Habit.objects.filter(user=self.bob).exists())

    def test_a_wellness_record_cannot_be_attached_to_someone_elses_goal(self):
        self.assert_refused_like_unknown(
            'wellness_api:record-list', 'goal',
            lambda goal: {'record_type': 'workout', 'data': {}, 'recorded_date': '2026-01-01', 'goal': goal},
            self.goal.pk)

    def test_a_financial_record_cannot_use_someone_elses_category(self):
        self.assert_refused_like_unknown(
            'finance_api:record-list', 'category',
            lambda category: {'record_type': 'expense', 'amount': '5.00', 'recorded_date': '2026-01-01',
                              'category': category},
            self.category.pk)
        self.assertFalse(FinancialRecord.objects.filter(user=self.bob).exists())

    def test_a_goal_cannot_sit_under_someone_elses_life_direction(self):
        self.assert_refused_like_unknown(
            'goals_api:goal-list', 'life_direction',
            lambda direction: {'title': 'x', 'category': 'fitness', 'time_horizon': 'short',
                               'life_direction': direction},
            self.direction.pk)

    def test_an_existing_record_cannot_be_re_pointed_at_someone_elses_either(self):
        mine = Habit.objects.create(user=self.bob, title='Run', frequency='daily')
        response = self.client.patch(
            reverse('habits_api:habit-detail', args=[mine.pk]), {'goal': self.goal.pk},
            content_type='application/json')
        self.assertEqual(response.status_code, 400)
        mine.refresh_from_db()
        self.assertIsNone(mine.goal_id)

    def test_a_reference_to_your_own_record_still_works_or_can_be_left_out(self):
        goal = self.own_goal()
        with_goal = self.post('habits_api:habit-list', {'title': 'x', 'frequency': 'daily', 'goal': goal.pk})
        without = self.post('habits_api:habit-list', {'title': 'y', 'frequency': 'daily'})
        cleared = self.post('habits_api:habit-list', {'title': 'z', 'frequency': 'daily', 'goal': None})
        self.assertEqual((with_goal.status_code, without.status_code, cleared.status_code), (201, 201, 201))
        self.assertEqual(with_goal.json()['goal'], goal.pk)

    def test_the_category_name_of_someone_else_can_never_be_read_back(self):
        response = self.post('finance_api:record-list', {
            'record_type': 'expense', 'amount': '5.00', 'recorded_date': '2026-01-01',
            'category': self.category.pk})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("Alice's groceries", response.content.decode())


class ProfileRoutesTests(OwnerIsolationTestCase):
    def test_the_profile_apis_return_and_change_only_the_callers_own_data(self):
        profile = self.client.get(reverse('api_profile')).json()
        self.assertEqual(profile['email'], self.bob.email)
        contract = self.client.get(reverse('api_profile_contract')).json()
        self.assertTrue(contract['onboarding']['complete'])

        before = list(ProfileAnswer.objects.filter(user=self.alice).values_list('field_id', 'status', 'value'))
        response = self.client.put(
            reverse('api_onboarding_answer', args=['communication.preferred_name']),
            {'status': 'confirmed', 'value': 'Bob'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(ProfileAnswer.objects.filter(user=self.alice).values_list('field_id', 'status', 'value')),
            before, "Alice's answers did not change")
        self.assertEqual(
            ProfileAnswer.objects.get(user=self.bob, field_id='communication.preferred_name').value, 'Bob')


class AuthenticationEverywhereTests(TestCase):
    def test_every_data_route_refuses_a_request_with_no_credentials(self):
        routes = [
            reverse('api_profile'), reverse('api_profile_contract'), reverse('api_dashboard'),
            reverse('goals_api:goal-list'), reverse('habits_api:habit-list'),
            reverse('finance_api:record-list'), reverse('finance_api:category-list'),
            reverse('finance_api:summary'), reverse('wellness_api:record-list'),
            reverse('wellness_api:summary'), reverse('api_conversations'),
            reverse('api_proposals'), reverse('memory_api:memory-list'),
            reverse('api_onboarding_state'), reverse('api_onboarding_conversation'),
        ]
        for url in routes:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 401)
        for url in (reverse('api_chat'), reverse('api_check_in')):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, {}, content_type='application/json').status_code, 401)
