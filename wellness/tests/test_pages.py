"""The Nutrition and Activity pages, from the forms to what is stored."""
from datetime import date, datetime, timezone as dt_timezone
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from onboarding.services import ProfileService
from wellness import services
from wellness.models import ActivityEntry, LiftEntry, MealEntry, WellnessRecord
from wellness.suggest.food_library import MEALS

from .helpers import facts, person

RUN = {'days': [0, 2, 4], 'activity': 'running', 'minutes': 30, 'title': 'River loop', 'effort': 2,
       'time_of_day': 'morning', 'details': 'Easy pace\r\nAbout 4 km'}
LUNCH = {'days': [1], 'slot': 'lunch', 'title': 'Dal, rice and salad'}


class PageTestCase(TestCase):
    answers = {}

    def setUp(self):
        # Suggestions are made on this server. Nothing on these pages may reach the provider.
        patcher = mock.patch('core.llm.complete', side_effect=AssertionError('called the language model'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = person(self.answers)
        self.client.force_login(self.user)

    def page(self, name):
        response = self.client.get(reverse(name))
        self.assertEqual(response.status_code, 200)
        return response

    def post(self, name, data=None, args=None):
        """Post a form and follow it to the page it leads to."""
        return self.client.post(reverse(name, args=args), data or {}, follow=True)

    def answer(self, field_id, value):
        ProfileService(self.user).answer(field_id, value)


class AddingTests(PageTestCase):
    def test_an_activity_goes_on_every_day_that_was_ticked(self):
        response = self.post('activity', RUN)
        self.assertContains(response, 'Added to Monday, Wednesday and Friday.')
        entries = ActivityEntry.objects.filter(user=self.user)
        self.assertEqual([entry.day for entry in entries], [0, 2, 4])
        entry = entries[0]
        self.assertEqual(
            (entry.activity, entry.title, entry.minutes, entry.effort, entry.time_of_day, entry.details, entry.source),
            ('running', 'River loop', 30, 2, 'morning', 'Easy pace\nAbout 4 km', 'added'),
        )
        self.assertContains(response, 'River loop', count=3 * 4)  # in the overview, the title and its two buttons
        self.assertContains(response, '1 h 30 min')

    def test_only_the_essentials_are_needed(self):
        self.post('activity', {'days': [6], 'activity': 'walking', 'minutes': 20})
        entry = ActivityEntry.objects.get()
        self.assertEqual((entry.title, entry.effort, entry.time_of_day, entry.details), ('Walking', None, '', ''))
        self.post('nutrition', LUNCH)
        meal = MealEntry.objects.get()
        self.assertEqual((meal.day, meal.slot, meal.title, meal.minutes), (1, 'lunch', 'Dal, rice and salad', None))

    def test_sending_the_same_form_twice_adds_nothing_the_second_time(self):
        self.post('activity', RUN)
        response = self.post('activity', {**RUN, 'days': [0, 1]})
        self.assertContains(response, 'Added to Tuesday.')
        self.assertContains(response, 'Already on Monday')
        self.assertEqual(ActivityEntry.objects.count(), 4)

    def test_what_is_wrong_is_said_next_to_the_field_and_nothing_is_saved(self):
        cases = [
            ('activity', {'activity': 'walking', 'minutes': 20}, 'Choose at least one day.'),
            ('activity', {'days': [0], 'minutes': 20}, 'Choose an activity.'),
            ('activity', {'days': [0], 'activity': 'walking'}, 'Enter how many minutes.'),
            ('activity', {'days': [0], 'activity': 'walking', 'minutes': 0}, 'greater than or equal to 1'),
            ('activity', {'days': [0], 'activity': 'walking', 'minutes': 900}, 'less than or equal to 720'),
            ('activity', {'days': [7], 'activity': 'walking', 'minutes': 20}, 'is not one of the available choices'),
            ('activity', {'days': [0], 'activity': 'flying', 'minutes': 20}, 'is not one of the available choices'),
            ('nutrition', {'days': [0], 'slot': 'lunch', 'title': '   '}, 'Enter what you eat.'),
            ('nutrition', {'days': [0], 'title': 'Soup'}, 'Choose a meal.'),
            ('nutrition', {**LUNCH, 'title': 'x' * 121}, 'at most 120 characters'),
            ('nutrition', {}, 'Choose at least one day.'),
        ]
        for name, data, message in cases:
            with self.subTest(message=message, data=data):
                response = self.post(name, data)
                self.assertContains(response, message)
                self.assertContains(response, '<details class="week-add" open>', msg_prefix='the form stays open')
        self.assertFalse(ActivityEntry.objects.exists() or MealEntry.objects.exists())

    def test_a_field_is_tied_to_its_message(self):
        response = self.post('activity', {'days': [0], 'activity': 'walking'})
        self.assertContains(response, 'aria-describedby="id_minutes_error"')
        self.assertContains(response, 'id="id_minutes_error"')

    def test_what_people_type_is_shown_as_text(self):
        response = self.post('nutrition', {**LUNCH, 'title': '<script>alert(1)</script>', 'details': '<b>bold</b>'})
        self.assertNotContains(response, '<script>alert(1)')
        self.assertContains(response, '&lt;script&gt;alert(1)')
        self.assertContains(response, '&lt;b&gt;bold')


class EditingTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.post('activity', {**RUN, 'days': [0]})
        self.entry = ActivityEntry.objects.get()

    def test_the_form_starts_from_what_is_there(self):
        response = self.client.get(reverse('activity_entry', args=[self.entry.pk]))
        self.assertContains(response, 'value="River loop"')
        self.assertContains(response, '<option value="running" selected>')

    def test_an_entry_can_be_moved_and_changed(self):
        response = self.post('activity_entry', {
            'action': 'save', 'day': 3, 'activity': 'walking', 'minutes': 45, 'title': 'Evening stroll'}, [self.entry.pk])
        self.assertContains(response, 'Saved.')
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.day, self.entry.activity, self.entry.minutes, self.entry.title, self.entry.effort),
                         (3, 'walking', 45, 'Evening stroll', None))

    def test_a_mistake_keeps_the_entry_as_it_was(self):
        response = self.post('activity_entry', {'action': 'save', 'day': 3, 'activity': 'walking', 'minutes': ''}, [self.entry.pk])
        self.assertContains(response, 'Enter how many minutes.')
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.day, self.entry.activity), (0, 'running'))

    def test_an_entry_can_be_removed(self):
        self.assertContains(self.post('activity_entry', {'action': 'remove'}, [self.entry.pk]), 'Removed.')
        self.assertFalse(ActivityEntry.objects.exists())

    def test_anything_else_is_refused(self):
        response = self.client.post(reverse('activity_entry', args=[self.entry.pk]), {'action': 'explode'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(reverse('nutrition_entry', args=[self.entry.pk])).status_code, 404, 'it is not a meal')


class GeneratingTests(PageTestCase):
    def suggested(self, model):
        return model.objects.filter(user=self.user, source='suggested')

    def test_a_week_of_activity_and_a_week_of_meals(self):
        response = self.post('activity_generate')
        self.assertContains(response, 'Your week is ready: we suggested 3 sessions.')
        self.assertEqual({entry.day for entry in self.suggested(ActivityEntry)}, {0, 2, 4}, 'the days they said they have time')
        response = self.post('nutrition_generate')
        self.assertContains(response, 'we suggested 21 meals.')
        meals = self.suggested(MealEntry)
        self.assertEqual({(meal.day, meal.slot) for meal in meals},
                         {(day, slot) for day in range(7) for slot in ('breakfast', 'lunch', 'dinner')})
        self.assertTrue(all(meal.details.startswith('For one: ') and meal.calories for meal in meals))
        self.assertContains(response, 'Vegetarian')  # what it was based on

    def test_generating_again_replaces_suggestions_and_nothing_else(self):
        self.post('nutrition', LUNCH)
        self.post('nutrition_generate')
        self.assertEqual(self.suggested(MealEntry).count(), 20, 'not over their own lunch on Tuesday')
        edited = self.suggested(MealEntry).filter(day=5, slot='dinner').get()
        self.post('nutrition_entry', {'action': 'save', 'day': 5, 'slot': 'dinner', 'title': 'Pizza night'}, [edited.pk])
        before = set(self.suggested(MealEntry).values_list('pk', flat=True))

        self.post('nutrition_generate')

        self.assertEqual(self.suggested(MealEntry).count(), 19)
        self.assertFalse(before & set(self.suggested(MealEntry).values_list('pk', flat=True)), 'all new')
        self.assertEqual(
            set(MealEntry.objects.filter(user=self.user, source='added').values_list('title', flat=True)),
            {'Dal, rice and salad', 'Pizza night'},
        )

    def test_when_their_own_entries_fill_the_week_nothing_is_replaced(self):
        self.post('activity_generate')
        before = set(ActivityEntry.objects.values_list('pk', flat=True))
        self.post('activity', {**RUN, 'days': [0, 1, 2, 3, 4]})
        response = self.post('activity_generate')
        self.assertContains(response, 'What you added already fills your week')
        self.assertLessEqual(before, set(ActivityEntry.objects.values_list('pk', flat=True)))

    def test_suggestions_can_be_removed_in_one_go(self):
        self.post('nutrition', LUNCH)
        self.post('nutrition_generate')
        self.assertContains(self.post('nutrition_clear'), 'Suggestions removed. What you added is still here.')
        self.assertEqual(MealEntry.objects.get().title, 'Dal, rice and salad')

    def test_the_two_halves_do_not_touch_each_other(self):
        self.post('activity_generate')
        self.post('nutrition_generate')
        self.post('nutrition_clear')
        self.assertEqual(self.suggested(ActivityEntry).count(), 3)

    def test_slots_nothing_fits_are_named(self):
        self.answer('food.cooking_resources', [])
        self.answer('food.allergies', ['tomato', 'cucumber', 'lettuce'])
        response = self.post('nutrition_generate')
        self.assertContains(response, 'We had nothing that fits for: lunch, dinner.')
        self.assertEqual(set(self.suggested(MealEntry).values_list('slot', flat=True)), {'breakfast'})

    def test_no_time_in_the_week_is_explained_with_a_way_to_change_it(self):
        self.answer('schedule.weekly_availability', {day: 0 for day in ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')})
        page = self.page('activity')
        self.assertContains(page, 'nowhere to put anything')
        self.assertContains(page, reverse('onboarding_answer', args=['schedule.weekly_availability']))
        self.post('activity_generate')
        self.assertFalse(ActivityEntry.objects.exists())


class AskingFirstTests(PageTestCase):
    """Someone who skipped the questions about allergies and health, as many people will."""

    answers = {'food.allergies': None, 'health.injuries': None, 'health.conditions': None}

    def test_no_food_is_suggested_until_allergies_are_known(self):
        question = f'{reverse("onboarding_answer", args=["food.allergies"])}?next=%2Fwellness%2Fnutrition%2F'
        page = self.page('nutrition')
        self.assertContains(page, 'we need to know about food allergies')
        self.assertContains(page, question)
        self.assertNotContains(page, reverse('nutrition_generate'))
        self.post('nutrition_generate')  # going around the page changes nothing
        self.assertFalse(MealEntry.objects.exists())
        self.post('nutrition', LUNCH)
        self.assertEqual(MealEntry.objects.count(), 1, 'their own meals are always welcome')

        # Follow the link, say "none", and come straight back to a page that can generate.
        self.assertEqual(self.client.get(question).status_code, 200)
        back = self.client.post(question, {'action': 'save', 'none': 'on', 'next': reverse('nutrition')}, follow=True)
        self.assertEqual(back.redirect_chain[-1][0], reverse('nutrition'))
        self.assertContains(back, reverse('nutrition_generate'))
        self.post('nutrition_generate')
        self.assertEqual(MealEntry.objects.filter(source='suggested').count(), 20)

    def test_activity_is_suggested_mildly_and_says_what_is_not_known(self):
        page = self.page('activity')
        self.assertContains(page, 'Low-impact and no harder than moderate')
        for question in ('health.injuries', 'health.conditions'):
            self.assertContains(page, reverse('onboarding_answer', args=[question]))
        self.post('activity_generate')
        self.assertTrue(all(entry.effort < 3 for entry in ActivityEntry.objects.all()))


class WhenTheProfileChangesTests(PageTestCase):
    """A week was generated, and then the person tells us something that matters for it."""

    WARNING = "No longer fits what you've told us"

    def entries_with(self, group):
        return [meal for meal in MealEntry.objects.filter(source='suggested')
                if any(group in MEALS[key].contains for key in meal.built_from)]

    def test_a_new_allergy_shows_on_the_meals_already_there(self):
        self.answer('food.liked_foods', ['paneer', 'curd'])
        self.post('nutrition_generate')
        self.assertNotContains(self.page('nutrition'), self.WARNING)
        affected = self.entries_with('dairy')
        self.assertTrue(affected)

        self.answer('food.allergies', ['milk'])

        page = self.page('nutrition')
        outdated = {row['id'] for day in page.context['days'] for row in day['rows'] if not row['fits']}
        self.assertLessEqual({meal.pk for meal in affected}, outdated)
        self.assertContains(page, self.WARNING, count=len(outdated))
        self.assertContains(page, 'generate your week again')
        self.post('nutrition_generate')
        self.assertNotContains(self.page('nutrition'), self.WARNING)
        self.assertEqual(self.entries_with('dairy'), [])

    def test_a_new_injury_shows_on_the_sessions_already_there(self):
        self.post('activity_generate')
        self.answer('health.injuries', [{'area': area, 'status': 'current'} for area in ('knee', 'hip', 'shoulder')])
        self.assertContains(self.page('activity'), self.WARNING)
        self.post('activity_generate')
        self.assertNotContains(self.page('activity'), self.WARNING)

    def test_a_reason_to_stop_covers_everything_suggested_before(self):
        self.post('nutrition_generate')
        self.post('nutrition', LUNCH)
        self.answer('health.conditions', ['kidney'])
        page = self.page('nutrition')
        self.assertContains(page, self.WARNING, count=21)
        self.assertContains(page, 'Remove all suggestions')
        self.assertNotContains(page, reverse('nutrition_generate'))

    def test_moving_a_suggestion_does_not_hide_that_it_no_longer_fits(self):
        self.answer('food.liked_foods', ['paneer', 'curd'])
        self.post('nutrition_generate')
        meal = self.entries_with('dairy')[0]
        same_words = {'slot': meal.slot, 'title': meal.title, 'details': meal.details.replace('\n', '\r\n'), 'minutes': meal.minutes or ''}
        self.post('nutrition_entry', {'action': 'save', 'day': (meal.day + 1) % 7, **same_words}, [meal.pk])
        meal.refresh_from_db()
        self.assertEqual((meal.source, bool(meal.built_from)), ('added', True))
        self.answer('food.allergies', ['milk'])
        rows = {row['id']: row['fits'] for day in self.page('nutrition').context['days'] for row in day['rows']}
        self.assertFalse(rows[meal.pk])

    def test_the_persons_own_words_are_not_second_guessed(self):
        self.post('nutrition', {**LUNCH, 'title': 'Paneer and curd'})
        self.answer('food.allergies', ['milk'])
        self.assertNotContains(self.page('nutrition'), self.WARNING)

    def test_declaring_under_18_erases_what_was_made_from_the_answers(self):
        self.post('nutrition', LUNCH)
        self.post('nutrition_generate')
        self.post('activity_generate')
        ProfileService(self.user).answer('eligibility.adult_confirmed', False)
        self.assertFalse(ActivityEntry.objects.exists())
        self.assertEqual(MealEntry.objects.get().title, 'Dal, rice and salad', 'only what we made from their answers')


class OverviewTests(PageTestCase):
    def test_it_shows_both_halves_with_what_is_on_today(self):
        now = datetime(2026, 1, 4, 20, 0, tzinfo=dt_timezone.utc)  # Sunday in UTC, already Monday in Kolkata
        self.post('activity', {'days': [0], 'activity': 'walking', 'minutes': 20, 'title': 'Monday walk'})
        self.post('activity', {'days': [6], 'activity': 'walking', 'minutes': 20, 'title': 'Sunday walk'})
        with mock.patch('django.utils.timezone.now', return_value=now):
            page = self.page('wellness')
        self.assertContains(page, 'Today is Monday')
        self.assertContains(page, 'Monday walk')
        self.assertNotContains(page, 'Sunday walk')
        self.assertContains(page, '2 sessions in the week')
        self.assertContains(page, 'Set up Nutrition')

    def test_an_unusable_timezone_falls_back_instead_of_failing(self):
        self.assertIn(facts({'communication.timezone': 'Mars/Olympus'}).today(), range(7))

    def test_records_logged_through_the_api_are_still_shown(self):
        self.assertNotContains(self.page('wellness'), 'Logged records')
        WellnessRecord.objects.create(
            user=self.user, record_type='sleep', data={'hours': 7}, recorded_date='2026-01-03', notes='Slept well')
        page = self.page('wellness')
        self.assertContains(page, 'Logged records')
        self.assertContains(page, 'Slept well')
        self.assertContains(page, 'hours: 7')

    def test_the_navigation_leads_everywhere(self):
        page = self.page('dashboard')
        for name in ('wellness', 'nutrition', 'activity', 'body'):
            self.assertContains(page, f'href="{reverse(name)}"')
        # Exercise weights is part of Activity, not a section of the sidebar or the tabs.
        self.assertNotContains(page, '>Exercise weights</a>')
        self.assertNotContains(self.page('activity'), '>Exercise weights</a>')

    def test_the_wellness_group_opens_on_its_own_pages_only(self):
        self.assertNotContains(self.page('dashboard'), 'aria-expanded="true"')
        for name in ('wellness', 'nutrition', 'activity', 'body', 'lifts'):
            with self.subTest(route=name):
                self.assertContains(self.page(name), 'aria-expanded="true"')

    def test_exercise_weights_shows_on_activitys_half_not_its_own(self):
        LiftEntry.objects.create(
            user=self.user, date=date(2026, 1, 5), exercise='Squat', key='squat', weight_kg=60, load='plates', reps=5)
        page = self.page('wellness')
        self.assertContains(page, 'Squat')
        self.assertNotContains(page, 'id="lifts-title"')
        self.assertContains(self.page('activity'), f'href="{reverse("lifts")}"')


class AccessTests(PageTestCase):
    def test_changes_are_only_made_by_posting(self):
        for name in ('activity_generate', 'activity_clear', 'nutrition_generate', 'nutrition_clear'):
            with self.subTest(route=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 405)
        for name in ('body_remove', 'lift_remove'):
            with self.subTest(route=name):
                self.assertEqual(self.client.get(reverse(name, args=[1])).status_code, 405)

    def test_a_request_from_another_site_is_refused(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(reverse('activity'), RUN).status_code, 403)
        self.assertEqual(strict.post(reverse('activity_generate')).status_code, 403)
        self.assertFalse(ActivityEntry.objects.exists())

    def test_signing_in_comes_first(self):
        self.client.logout()
        for name in ('wellness', 'activity', 'nutrition', 'lifts', 'lift_log', 'body'):
            self.assertRedirects(self.client.get(reverse(name)), f'/login/?next={reverse(name)}', fetch_redirect_response=False)


class NotFinishedOnboardingTests(TestCase):
    def test_with_the_gate_switched_off_people_can_add_but_not_generate(self):
        user = get_user_model().objects.create_user(email='new@example.com', password=None)
        self.client.force_login(user)
        with self.settings(ONBOARDING_GATE_ENABLED=False):
            for name in ('activity', 'nutrition'):
                page = self.client.get(reverse(name))
                self.assertContains(page, 'Finish getting started first')
                self.client.post(reverse(f'{name}_generate'))
            self.client.post(reverse('activity'), RUN)
        self.assertEqual((ActivityEntry.objects.count(), MealEntry.objects.count()), (3, 0))


class ServiceTests(TestCase):
    def test_a_failure_while_generating_leaves_the_week_as_it_was(self):
        user = person()
        services.generate(user, services.NUTRITION)
        before = set(MealEntry.objects.values_list('pk', flat=True))
        with mock.patch.object(MealEntry.objects.__class__, 'bulk_create', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                services.generate(user, services.NUTRITION)
        self.assertEqual(set(MealEntry.objects.values_list('pk', flat=True)), before)


class ComingSoonTests(PageTestCase):
    def test_the_finance_and_habits_pages_say_coming_soon(self):
        for name, title in (('finance', 'Finance'), ('habits', 'Habits')):
            with self.subTest(page=name):
                page = self.page(name)
                self.assertContains(page, 'Coming Soon!')
                self.assertContains(page, f'<h1>{title}</h1>')
                self.assertNotContains(page, '<form')

    def test_everything_behind_them_still_works(self):
        habit = self.client.post('/api/habits/', {'title': 'Read', 'frequency': 'daily'}, content_type='application/json')
        self.assertEqual(habit.status_code, 201)
        logged = self.client.post(f'/api/habits/{habit.json()["id"]}/log/', {'logged_date': '2026-01-05'}, content_type='application/json')
        self.assertEqual(logged.status_code, 201)
        record = self.client.post('/api/finance/records/', {
            'record_type': 'expense', 'amount': '12.50', 'recorded_date': '2026-01-05'}, content_type='application/json')
        self.assertEqual(record.status_code, 201)
        self.assertContains(self.page('habits'), 'Coming Soon!')
