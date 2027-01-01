"""The logs: body measurements, and the weight used for each exercise."""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from importlib import import_module
from unittest import mock

from django.apps import apps
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from reportlab import rl_config

from onboarding.models import ProfileAnswer
from onboarding.services import ProfileService
from wellness import progress
from wellness.exercises import alternatives, key_of, usual_load
from wellness.models import ActivityEntry, BodyMeasurement, LiftEntry
from wellness.suggest.facts import Facts
from wellness.suggest.targets import daily_target

from .helpers import person
from .test_pages import PageTestCase

# What the person's own plan lists, and how the weight of each is usually counted. By hand.
PLAN = {
    'Barbell bench press': 'plates', 'incline dumbbell press': 'each', 'lat pulldown': 'machine', 'lateral raise': 'each',
    'rope triceps pushdown': 'machine', 'Back squat': 'plates', 'Hack squat': 'machine', 'leg press': 'machine',
    'lying leg curl': 'machine', 'standing calf raise': 'machine', 'cable crunch': 'machine', 'machine chest press': 'machine',
    'seated shoulder press': 'each', 'overhead cable triceps extension': 'machine', 'Pull-up': 'added', 'reverse pec deck': 'machine',
    'incline dumbbell curl': 'each', 'hanging knee raise': 'added', 'Romanian deadlift': 'plates', 'Bulgarian split squat': 'each',
    'leg extension': 'machine', 'EZ-bar curl': 'plates', 'Seated row with a band': 'band', 'Goblet squat': 'each', 'Plank': 'added',
}


class ExerciseNameTests(SimpleTestCase):
    def test_the_same_exercise_is_recognised_however_it_is_written(self):
        for one, other in (('Lat pulldown', 'lat  Pull-Downs'), ('EZ-bar curl', 'EZ bar curls'), ('Push-ups', 'push up'),
                           ('Pull-up (assisted if you need)', 'pull-ups'), ('बेंच प्रेस', 'बेंच  प्रेस')):
            with self.subTest(name=other):
                self.assertEqual(key_of(one), key_of(other))
        for one, other in (('Bench press', 'Incline bench press'), ('Leg press', 'Leg curl'), ('बेंच', 'बांच')):
            with self.subTest(names=(one, other)):
                self.assertNotEqual(key_of(one), key_of(other))
        self.assertTrue(key_of('!!!'))

    def test_a_choice_of_two_exercises_is_two_exercises(self):
        self.assertEqual(alternatives('Back squat or hack squat'), ['Back squat', 'Hack squat'])
        self.assertEqual(alternatives('Pull-up (assisted if you need) or lat pulldown'), ['Pull-up (assisted if you need)', 'Lat pulldown'])
        self.assertEqual(alternatives('Row (cable or machine)'), ['Row (cable or machine)'])
        self.assertEqual(alternatives('Floor press'), ['Floor press'], 'the letters inside a word do not count')

    def test_the_weight_is_counted_the_usual_way_to_begin_with(self):
        self.assertLessEqual(set(PLAN.values()), set(LiftEntry.Load.values))
        for name, load in PLAN.items():
            with self.subTest(exercise=name):
                self.assertEqual(usual_load(name), load)


class BodyMeasurementTests(PageTestCase):
    answers = {'body.weight_kg': 82.0}

    def log(self, **data):
        return self.post('body', {'date': date.today().isoformat(), 'units': 'metric', **data})

    def profile_weight(self):
        return ProfileAnswer.objects.get(user=self.user, field_id='body.weight_kg')

    def test_logging_a_weight_keeps_the_history_and_updates_the_profile(self):
        self.assertContains(self.page('body'), 'Your profile says 82.0 kg')
        response = self.log(weight=80.6, note='after a run')
        self.assertContains(response, 'Logged body weight 80.6 kg')
        self.assertContains(response, 'after a run')
        self.assertEqual(self.profile_weight().value, 80.6)
        self.assertContains(self.log(weight=80.2), 'Updated body weight 80.2 kg')
        self.assertEqual(BodyMeasurement.objects.count(), 1, 'one a day')
        self.assertEqual(self.profile_weight().value, 80.2)

    def test_weight_and_waist_can_be_logged_apart_on_the_same_day(self):
        response = self.log(waist=91.5)
        self.assertContains(response, 'Logged waist 91.5 cm')
        self.assertEqual(self.profile_weight().value, 82, 'a waist says nothing about the weight')
        self.log(weight=81, note='morning')
        entry = BodyMeasurement.objects.get()
        self.assertEqual((entry.weight_kg, entry.waist_cm, entry.note), (Decimal('81.0'), Decimal('91.5'), 'morning'))
        self.assertContains(self.log(weight=80.9, waist=91), 'Updated body weight 80.9 kg and waist 91.0 cm')
        self.assertEqual([m['label'] for m in self.page('body').context['measures']], ['Body weight', 'Waist'])

    def test_pounds_and_inches_are_converted_and_nonsense_is_refused(self):
        response = self.log(weight=176.4, waist=34.5, units='imperial')
        self.assertContains(response, 'body weight 176.4 lb and waist 34.5 in')
        entry = BodyMeasurement.objects.get()
        self.assertEqual((entry.weight_kg, entry.waist_cm), (Decimal('80.0'), Decimal('87.6')))
        for data, message in (
            ({'weight': 20}, 'between 25 and 400 kg'), ({'waist': 20}, 'between 40 and 250 cm'),
            ({'waist': 110, 'units': 'imperial'}, 'between 16 and 98 inches'),
            ({}, 'Enter your body weight, your waist or both.'), ({'note': 'hm'}, 'Enter your body weight, your waist or both.'),
            ({'weight': 80, 'date': (date.today() + timedelta(days=2)).isoformat()}, 'happened yet'),
        ):
            with self.subTest(data=data):
                self.assertContains(self.log(**data), message)
        self.assertEqual(BodyMeasurement.objects.count(), 1)

    def test_changes_are_against_the_last_time_the_same_thing_was_measured(self):
        for days, weight, waist in ((40, 84, 94), (30, 83, None), (10, 82, None), (1, None, 92), (0, 81.5, None)):
            progress.log_body(self.user, date.today() - timedelta(days=days), weight_kg=weight, waist_cm=waist)
        page = self.page('body')
        self.assertEqual(
            [(row['weight_change'], row['waist_change']) for row in page.context['rows']],
            [('\u22120.5 kg', None), (None, '\u22122.0 cm'), ('\u22121.0 kg', None), ('\u22121.0 kg', None), (None, None)],
        )
        weight, waist = page.context['measures']
        self.assertEqual([f['value'] for f in weight['figures']], ['\u22122.5 kg', '\u22121.5 kg', '81.5 kg'])
        self.assertEqual([f['value'] for f in waist['figures']], ['\u22122.0 cm', '\u22122.0 cm'])
        self.assertContains(page, 'aria-label="Waist from 94.0 cm')

    def test_an_older_date_does_not_undo_a_newer_correction_on_the_profile(self):
        for newest in (30, 0):  # also when the newest entry is from the day of the correction
            progress.log_body(self.user, date.today() - timedelta(days=newest), weight_kg=85)
            ProfileService(self.user).answer('body.weight_kg', 79)
            progress.log_body(self.user, date.today() - timedelta(days=60), weight_kg=88)
            self.assertEqual(self.profile_weight().value, 79)

    def test_removing_the_newest_weight_brings_back_the_one_before(self):
        progress.log_body(self.user, date.today() - timedelta(days=7), weight_kg=81)
        typo, _ = progress.log_body(self.user, date.today(), weight_kg=27)
        waist, _ = progress.log_body(self.user, date.today() - timedelta(days=3), waist_cm=90)
        self.assertEqual(self.profile_weight().value, 27)
        self.assertContains(self.post('body_remove', args=[typo.pk]), 'Removed.')
        self.assertEqual(self.profile_weight().value, 81)
        self.post('body_remove', args=[waist.pk])
        self.assertEqual(self.profile_weight().value, 81)
        self.post('body_remove', args=[BodyMeasurement.objects.get().pk])
        self.assertEqual(self.profile_weight().status, 'unknown', 'it was only ever from the log')

    def test_the_calorie_target_follows_the_latest_weight(self):
        before = daily_target(Facts.of(self.user)).kcal
        self.log(weight=70)
        self.assertLess(daily_target(Facts.of(self.user)).kcal, before)


class LiftTests(PageTestCase):
    """Logging the weight of each exercise, and following it."""

    EXERCISES = 'Barbell bench press 3\u00d75\u20138\nBack squat or hack squat 3x6-10\nPull-ups 3x8'

    def setUp(self):
        super().setUp()
        self.post('activity', {'days': [0], 'activity': 'strength_training', 'minutes': 60, 'title': 'Upper A',
                               'exercises': self.EXERCISES})
        self.session = ActivityEntry.objects.get()
        self.today = timezone.localdate(timezone=Facts.of(self.user).zone())
        self.monday = self.today - timedelta(days=self.today.weekday())

    def rows(self, *rows, **more):
        """The form as a browser sends it: a row for each planned exercise, then the free one."""
        planned = ['Barbell bench press', 'Back squat', 'Hack squat', 'Pull-ups']
        data = {'date': self.monday.isoformat(), 'unit': 'kg', 'lift-TOTAL_FORMS': 5, 'lift-INITIAL_FORMS': 4, **more}
        for i, name in enumerate([*planned, '']):
            given = rows[i] if i < len(rows) else {}
            for field, value in {'exercise': name, 'load': 'each', 'weight': '', 'reps': '', **given}.items():
                data[f'lift-{i}-{field}'] = value
        return data

    def log(self, *rows, route='activity_log', **more):
        return self.post(route, self.rows(*rows, **more), [self.session.pk] if route == 'activity_log' else None)

    def test_every_exercise_of_the_session_has_a_row_of_its_own(self):
        page = self.client.get(reverse('activity_log', args=[self.session.pk]))
        self.assertEqual(
            [(row['name'], row['dose'], row['form']['load'].value()) for row in page.context['rows']],
            [('Barbell bench press', '3\u00d75\u20138', 'plates'), ('Back squat', '3\u00d76\u201310', 'plates'),
             ('Hack squat', '3\u00d76\u201310', 'machine'), ('Pull-ups', '3\u00d78', 'added'), ('', '', 'each')],
        )
        self.assertContains(page, f'value="{self.monday.isoformat()}"', msg_prefix='the last Monday, for a Monday session')
        self.assertContains(self.page('activity'), reverse('activity_log', args=[self.session.pk]))

    def test_what_was_filled_in_is_saved_and_shown_next_to_the_exercise(self):
        response = self.log({'weight': '62.5', 'load': 'plates', 'reps': 8}, {}, {'weight': 100, 'load': 'machine'}, {'reps': 9, 'load': 'added'})
        self.assertContains(response, 'Logged 3 exercises for Monday')
        self.assertContains(response, '62.5 kg plates \u00d7 8')
        entry = LiftEntry.objects.get(exercise='Barbell bench press')
        self.assertEqual((entry.weight_kg, entry.load, entry.reps, entry.date), (Decimal('62.50'), 'plates', 8, self.monday))
        activity = self.page('activity')
        self.assertContains(activity, 'Last: 62.5 kg plates \u00d7 8')
        self.assertContains(activity, 'Last: Hack squat: 100 kg')
        self.assertContains(activity, 'Last: 9 reps')
        with mock.patch.object(rl_config, 'pageCompression', 0):
            pdf = self.client.get(reverse('activity_pdf')).content
        self.assertIn(b'last 62.5 kg plates', pdf)
        self.assertContains(self.page('wellness'), 'Barbell bench press')

    def test_logging_again_on_the_same_day_replaces_and_another_day_adds(self):
        self.log({'weight': 60, 'load': 'plates', 'reps': 8})
        self.log({'weight': 62.5, 'load': 'plates', 'reps': 6})
        self.assertEqual(LiftEntry.objects.get().weight_kg, Decimal('62.50'))
        response = self.log({'weight': 57.5, 'load': 'plates'}, date=(self.monday - timedelta(days=7)).isoformat())
        self.assertEqual(LiftEntry.objects.count(), 2)
        self.assertEqual(response.context['day']['date'].value(), self.monday - timedelta(days=7), 'it stays on the day they chose')
        self.assertContains(self.page('activity'), 'Last: 62.5 kg plates \u00d7 6')

    def test_a_day_in_the_address_that_cannot_be_logged_is_ignored(self):
        for day in ('rubbish', '2026-02-31', (self.today + timedelta(days=1)).isoformat()):
            with self.subTest(day=day):
                page = self.client.get(reverse('activity_log', args=[self.session.pk]), {'date': day})
                self.assertEqual(page.context['day']['date'].value(), self.monday)

    def test_the_history_survives_generating_and_changing_the_week(self):
        url, data = reverse('activity_log', args=[self.session.pk]), self.rows({'weight': 60, 'load': 'plates', 'reps': 8})
        self.session.delete()
        self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.post(url, data, follow=True)  # they had the page open all along
        self.assertEqual(response.redirect_chain[-1][0], reverse('lifts'))
        self.assertContains(response, 'Barbell bench press')
        self.post('activity', {'days': [3], 'activity': 'strength_training', 'minutes': 40, 'exercises': 'barbell Bench-press 4x5'})
        self.assertContains(self.page('activity'), 'Last: 60 kg plates \u00d7 8')

    def test_any_other_exercise_goes_in_the_free_row(self):
        self.log({}, {}, {}, {}, {'exercise': ' Hip   thrust ', 'weight': 90, 'load': 'total', 'reps': 10})
        self.assertEqual(LiftEntry.objects.get().exercise, 'Hip thrust')
        self.assertContains(self.page('lifts'), '90 kg total \u00d7 10')
        response = self.log({}, {}, {}, {}, {'exercise': 'Dips', 'reps': 12, 'load': 'added'}, route='lift_log')
        self.assertContains(response, 'Logged 1 exercise for')

    def test_one_mistake_keeps_everything_unsaved_and_on_the_page(self):
        good = {'weight': 60, 'load': 'plates', 'reps': 8}
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        cases = [
            ([good, {'weight': -5}], {}, 'greater than or equal to 0'), ([good, {'weight': 1001}], {}, 'Enter at most 1000 kg.'),
            ([good, {'weight': 2300}], {'unit': 'lb'}, 'Enter at most 2205 lb.'), ([good, {'reps': 0}], {}, 'greater than or equal to 1'),
            ([good, {'weight': 50, 'load': 'guess'}], {}, 'is not one of the available choices'),
            ([good, {}, {}, {}, {'weight': 50}], {}, 'Enter the name of the exercise.'),
            ([good, {}, {}, {}, {'exercise': 'Dips'}], {}, 'Enter the weight, the reps or both.'),
            ([good, {}, {}, {}, {'exercise': 'barbell bench-press', 'weight': 50}], {}, 'already filled in above'),
            ([good], {'date': tomorrow}, 'happened yet'), ([good], {'lift-TOTAL_FORMS': 101}, 'at most 100 forms'),
        ]
        for rows, more, message in cases:
            with self.subTest(message=message):
                response = self.log(*rows, **more)
                self.assertContains(response, message)
                self.assertContains(response, 'Nothing has been saved yet')
                self.assertContains(response, 'value="60"')
        self.assertFalse(LiftEntry.objects.exists())

    def test_an_empty_form_says_that_nothing_was_saved(self):
        self.assertContains(self.log(), 'Nothing was filled in, so nothing was saved.')
        self.assertFalse(LiftEntry.objects.exists())

    def test_progress_compares_only_weights_counted_the_same_way(self):
        for days, weight, load, reps in ((28, 50, 'plates', 8), (21, 20, 'each', 10), (14, 55, 'plates', 6), (7, 55, 'plates', 8)):
            progress.log_lifts(self.user, self.monday - timedelta(days=days), [
                {'exercise': 'Barbell bench press', 'weight_kg': weight, 'load': load, 'reps': reps}])
        lift = progress.lift(self.user, 'barbell bench press')
        self.assertEqual((lift.latest.reps, lift.previous.reps, lift.first.weight_kg, lift.best.reps), (8, 6, Decimal('50.00'), 8))
        page = self.client.get(reverse('lift'), {'name': 'barbell BENCH press'})
        self.assertEqual([c['value'] for c in page.context['cards']], ['55 kg plates \u00d7 8', '+2 reps', '+5 kg', '55 kg plates \u00d7 8'])
        self.assertEqual([row['change'] for row in page.context['rows']], ['+2 reps', '+5 kg', '', ''])
        self.assertEqual(len(page.context['chart']['points']), 3)
        self.assertContains(page, 'Only weights counted the same way')

    def test_body_weight_exercises_progress_by_repetitions(self):
        for days, reps in ((14, 6), (7, 11), (0, 9)):
            progress.log_lifts(self.user, self.monday - timedelta(days=days), [
                {'exercise': 'Pull-ups', 'weight_kg': None, 'load': 'added', 'reps': reps}])
        page = self.client.get(reverse('lift'), {'name': 'Pull-up'})
        self.assertEqual([c['value'] for c in page.context['cards']], ['9 reps', '\u22122 reps', '+3 reps', '11 reps'])
        self.assertContains(page, 'Pull-ups from 6 reps on')

    def test_someone_who_thinks_in_pounds_sees_the_pounds_they_typed(self):
        self.answer('communication.unit_system', 'imperial')
        self.assertEqual(self.client.get(reverse('activity_log', args=[self.session.pk])).context['day']['unit'].value(), 'lb')
        self.log({'weight': 135, 'load': 'total', 'reps': 5}, unit='lb')
        self.assertEqual(LiftEntry.objects.get().weight_kg, Decimal('61.23'))
        self.assertContains(self.page('activity'), 'Last: 135 lb total \u00d7 5')

    def test_the_way_someone_counts_is_remembered(self):
        self.log({'weight': 80, 'load': 'total', 'reps': 5})
        page = self.client.get(reverse('activity_log', args=[self.session.pk]))
        self.assertEqual(page.context['rows'][0]['form']['load'].value(), 'total')

    def test_an_entry_can_be_removed(self):
        for days in (7, 0):
            progress.log_lifts(self.user, self.monday - timedelta(days=days), [
                {'exercise': 'Leg press / sled', 'weight_kg': 100, 'load': 'machine', 'reps': 10}])
        newest, oldest = LiftEntry.objects.all()
        response = self.post('lift_remove', args=[newest.pk])
        self.assertContains(response, '<h1>Leg press / sled</h1>', html=True)
        response = self.post('lift_remove', args=[oldest.pk])
        self.assertEqual(response.redirect_chain[-1][0], reverse('lifts'))
        self.assertEqual(self.client.get(reverse('lift'), {'name': 'Leg press / sled'}).status_code, 404)

    def test_what_people_type_is_shown_as_text(self):
        self.log({}, {}, {}, {}, {'exercise': '<script>alert(1)</script>', 'weight': 5})
        for response in (self.page('lifts'), self.page('wellness'), self.client.get(reverse('lift'), {'name': '<script>alert(1)</script>'})):
            self.assertNotContains(response, '<script>alert(1)')
            self.assertContains(response, '&lt;script&gt;alert(1)')

    def test_a_strength_session_without_a_list_asks_for_one(self):
        self.post('activity', {'days': [2], 'activity': 'strength_training', 'minutes': 45, 'title': 'Leg day'})
        entry = ActivityEntry.objects.get(title='Leg day')
        page = self.page('activity')
        self.assertContains(page, 'List the exercises</a> to log the weights you use', count=1)
        self.assertNotContains(page, reverse('activity_log', args=[entry.pk]))
        self.assertContains(self.client.get(reverse('activity_log', args=[entry.pk])), "List this session's exercises")


class ErasureTests(TestCase):
    def test_declaring_under_18_erases_both_logs_for_that_person_only(self):
        user, other = person(), person(prefix='other')
        for who in (user, other):
            progress.log_body(who, date(2026, 1, 5), weight_kg=80, waist_cm=90)
            progress.log_lifts(who, date(2026, 1, 5), [{'exercise': 'Squat', 'weight_kg': 60, 'load': 'plates', 'reps': 5}])
        ProfileService(user).answer('eligibility.adult_confirmed', False)
        for model in (BodyMeasurement, LiftEntry):
            self.assertEqual([entry.user for entry in model.objects.all()], [other])


class OlderSessionsTests(TestCase):
    """Sessions generated before exercises were stored on their own had them in the text."""

    def test_their_exercises_are_moved_to_the_list_and_other_text_is_left_alone(self):
        user = person()
        old = ActivityEntry.objects.create(user=user, day=6, activity='strength_training', minutes=40, title='Full-body strength', details=(
            'Warm up with 5 easy minutes.\nGoblet squat: 3 \u00d7 8 to 12\nDead bug: 3 \u00d7 10 each side\nPlank: 2 \u00d7 30 seconds\n'
            'Rest for about a minute between sets, and finish with a few easy minutes.'))
        own_words = 'Coach said: 3 \u00d7 a week\nBench: 60 kg'
        own = ActivityEntry.objects.create(user=user, day=1, activity='strength_training', minutes=40, title='Gym', details=own_words)
        run = ActivityEntry.objects.create(user=user, day=2, activity='running', minutes=30, title='Strides', details='Strides: 3 \u00d7 10')

        import_module('wellness.migrations.0004_body_measurements_and_lifts').exercises_out_of_details(apps, None)

        for entry in (old, own, run):
            entry.refresh_from_db()
        self.assertEqual([(e['name'], e['sets'], e['reps']) for e in old.exercises],
                         [('Goblet squat', 3, '8\u201312'), ('Dead bug', 3, '10/side'), ('Plank', 2, '30 s')])
        self.assertEqual(old.details, 'Warm up with 5 easy minutes.\nRest for about a minute between sets, and finish with a few easy minutes.')
        self.assertEqual((own.exercises, own.details), ([], own_words))
        self.assertEqual(run.exercises, [])


class TheirDayTests(PageTestCase):
    def test_today_is_the_day_it_is_where_they_are(self):
        self.post('activity', {'days': [0], 'activity': 'strength_training', 'minutes': 40, 'exercises': 'Squat 3x5'})
        session = ActivityEntry.objects.get()
        now = datetime(2026, 1, 4, 20, 0, tzinfo=dt_timezone.utc)  # Sunday in UTC, already Monday in Kolkata
        with mock.patch('django.utils.timezone.now', return_value=now):
            log = self.client.get(reverse('activity_log', args=[session.pk]))
            body = self.client.get(reverse('body'))
        self.assertEqual(log.context['day']['date'].value(), date(2026, 1, 5))
        self.assertEqual(body.context['form']['date'].value(), date(2026, 1, 5))
