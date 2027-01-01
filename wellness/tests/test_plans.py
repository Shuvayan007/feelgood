"""Plans with exercises, calories and macros, and the PDF downloads."""
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.urls import reverse
from reportlab import rl_config

from wellness.models import ActivityEntry, MealEntry
from wellness.suggest.targets import Target, daily_target
from wellness.suggest.facts import Facts

from .test_pages import LUNCH, PageTestCase

UPPER = 'Barbell bench press 3×5–8\nchest-supported row 3x6-10\nlat pulldown 3 × 8 to 12'


class ExercisesTests(PageTestCase):
    def add(self, **more):
        return self.post('activity', {
            'days': [0], 'activity': 'strength_training', 'minutes': 60, 'title': 'Upper A',
            'exercises': UPPER, **more,
        })

    def test_exercises_typed_one_per_line_are_listed_with_their_sets_and_reps(self):
        response = self.add()
        entry = ActivityEntry.objects.get()
        self.assertEqual(entry.exercises[1], {'name': 'chest-supported row', 'sets': 3, 'reps': '6–10'})
        self.assertContains(response, '<span>Barbell bench press</span> <strong>3×5–8</strong>', html=False)
        self.assertContains(response, 'Week at a glance')
        edit = self.client.get(reverse('activity_entry', args=[entry.pk]))
        self.assertContains(edit, 'lat pulldown 3×8–12')

    def test_a_line_that_cannot_be_used_is_explained_and_nothing_is_saved(self):
        response = self.add(exercises='Bench press 3x8\n3x10')
        self.assertContains(response, 'Line 2: add the name of the exercise.')
        self.assertFalse(ActivityEntry.objects.exists())

    def test_saving_an_unchanged_suggestion_keeps_what_it_was_built_from(self):
        self.answer('environment.locations', ['gym'])
        self.post('activity_generate')
        entry = next(e for e in ActivityEntry.objects.all() if e.exercises)
        form = self.client.get(reverse('activity_entry', args=[entry.pk])).context['form']
        data = {name: form[name].value() for name in form.fields}
        data = {name: '' if value is None else value for name, value in data.items()}
        self.post('activity_entry', {'action': 'save', **data}, [entry.pk])
        entry.refresh_from_db()
        self.assertEqual((entry.source, bool(entry.built_from)), ('added', True))


class NumbersTests(PageTestCase):
    answers = {'body.weight_kg': 70, 'body.height_cm': 170, 'activity.current_level': 'moderately_active',
               'goals.focus_areas': ['build_muscle']}

    def test_generated_meals_carry_calories_and_macros_close_to_the_target(self):
        target = daily_target(Facts.of(self.user))
        self.assertIsInstance(target, Target)
        response = self.post('nutrition_generate')
        days = {}
        for meal in MealEntry.objects.all():
            self.assertIsNotNone(meal.protein_g)
            days[meal.day] = days.get(meal.day, 0) + meal.calories
        for total in days.values():
            self.assertLess(abs(total - target.kcal), 0.15 * target.kcal)
        self.assertContains(response, 'Your daily target')
        self.assertContains(response, f'{target.kcal:,} kcal a day')
        self.assertContains(response, 'Day total:', count=7)

    def test_their_own_meals_count_when_they_give_numbers(self):
        self.post('nutrition', {**LUNCH, 'calories': 650, 'protein_g': 30, 'carbs_g': 90, 'fat_g': 15})
        self.post('nutrition', {**LUNCH, 'days': [2], 'protein_g': 20, 'carbs_g': 50, 'fat_g': 10})
        self.assertEqual(MealEntry.objects.get(day=2).calories, 4 * 20 + 4 * 50 + 9 * 10, 'worked out from the macros')
        page = self.post('nutrition', {**LUNCH, 'days': [3]})
        totals = {day['name']: day['totals'] for day in page.context['days']}
        self.assertEqual(totals['Tuesday']['kcal'], 650)
        self.assertIsNone(totals['Thursday'])
        self.assertContains(page, '650 kcal · P 30 g · C 90 g · F 15 g')

    def test_a_suggestion_turned_into_another_meal_loses_the_old_numbers(self):
        self.post('nutrition_generate')
        meal = MealEntry.objects.filter(slot='dinner').first()
        keep = {name: getattr(meal, name) for name in ('calories', 'protein_g', 'carbs_g', 'fat_g')}
        self.post('nutrition_entry', {'action': 'save', 'day': meal.day, 'slot': meal.slot, 'title': 'Pizza', **keep}, [meal.pk])
        meal.refresh_from_db()
        self.assertEqual((meal.title, meal.calories, meal.fat_g), ('Pizza', None, None))


class DownloadTests(PageTestCase):
    answers = {'body.weight_kg': 70, 'communication.preferred_name': 'Asha <3'}

    def download(self, part):
        with mock.patch.object(rl_config, 'pageCompression', 0):
            response = self.client.get(reverse(f'{part}_pdf'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertRegex(response['Content-Disposition'], rf'^attachment; filename="{part}-plan-\d{{4}}-\d\d-\d\d.pdf"$')
        self.assertTrue(response.content.startswith(b'%PDF') and response.content.rstrip().endswith(b'%%EOF'))
        return response.content

    def test_the_activity_week_as_a_plan(self):
        self.post('activity', {'days': [0], 'activity': 'strength_training', 'minutes': 60, 'title': 'Upper <A> & more',
                               'exercises': UPPER, 'details': 'Felt <strong> today'})
        content = self.download('activity')
        for text in (b'Activity plan', b'Session', b'Upper <', b'& more', b'Barbell bench press', b'Rest', b'Asha <'):
            self.assertIn(text, content)

    def test_the_nutrition_week_with_numbers_and_the_target(self):
        self.post('nutrition_generate')
        self.post('nutrition', {**LUNCH, 'title': 'दाल चावल', 'days': [0]})
        content = self.download('nutrition')
        for text in (b'Nutrition plan', b'Daily target', b'This week averages', b'Total', b'Monday', b'Sunday'):
            self.assertIn(text, content)

    def test_suggestions_that_no_longer_fit_are_marked(self):
        self.answer('food.liked_foods', ['paneer', 'curd'])
        sore = [{'area': area, 'status': 'current'} for area in ('knee', 'hip', 'shoulder')]
        for part, question, answer in (('nutrition', 'food.allergies', ['milk']), ('activity', 'health.injuries', sore)):
            with self.subTest(part=part):
                self.post(f'{part}_generate')
                self.answer(question, answer)
                outdated = sum(not row['fits'] for day in self.page(part).context['days'] for row in day['rows'])
                self.assertGreater(outdated, 0)
                self.assertEqual(self.download(part).count(b'No longer fits what you told us'), outdated)

    def test_an_empty_week_downloads_too(self):
        self.download('activity')
        self.download('nutrition')

    def test_a_note_longer_than_a_page_still_downloads_in_full(self):
        note = '\n'.join(f'line {i}' for i in range(160))
        self.post('activity', {'days': [0], 'activity': 'other', 'minutes': 30, 'title': 'Notes', 'details': note})
        self.post('nutrition', {**LUNCH, 'details': note})
        for part in ('activity', 'nutrition'):
            with self.subTest(part=part):
                content = self.download(part)
                self.assertTrue(all(f'(line {i})'.encode() in content for i in range(160)))

    def test_rows_that_fit_on_a_page_are_not_cut_in_two(self):
        exercises = '\n'.join(f'Exercise {i} 3x8' for i in range(12))
        self.post('activity', {'days': [0, 1, 2, 3, 4, 5, 6], 'activity': 'strength_training', 'minutes': 60,
                               'title': 'Everything', 'exercises': exercises})
        pages = self.download('activity').split(b'endstream')
        starts, ends = ([page.count(text) for page in pages] for text in (b'(Exercise 0 )', b'(Exercise 11 )'))
        self.assertEqual(sum(starts), 7)
        self.assertEqual(starts, ends, 'a session starts and ends on the same page')

    def test_the_date_in_the_file_is_theirs(self):
        now = datetime(2026, 1, 4, 20, 0, tzinfo=dt_timezone.utc)  # already Monday the 5th in Kolkata
        with mock.patch('django.utils.timezone.now', return_value=now):
            response = self.client.get(reverse('nutrition_pdf'))
        self.assertIn('nutrition-plan-2026-01-05.pdf', response['Content-Disposition'])
