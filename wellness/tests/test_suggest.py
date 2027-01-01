"""Weeks that get suggested. The rules are tested on their own; here random people get random
weeks, and each week is checked against what that person said, without using the rule code."""
import random
from collections import Counter
from unittest import mock

from django.test import SimpleTestCase

from onboarding.catalog.types import DAYS
from wellness.suggest import activity, nutrition
from wellness.suggest.activity_library import GYM_EQUIPMENT, HARD, ITEMS, Move, Session
from wellness.suggest.food_library import INGREDIENTS, MEALS
from wellness.suggest.rules import activity_limits, nutrition_limits

from .helpers import facts, options

FULL_WEEK = {day: 60 for day in DAYS}
# Which muscles each kind of exercise works, and what the test's own sessions train. By hand.
MUSCLES = {'squat': 'legs', 'hinge': 'legs', 'legs': 'legs', 'push': 'push', 'pull': 'pull'}
NAMED = {'Upper A': {'push', 'pull'}, 'Push day': {'push'}, 'Legs': {'legs'}, 'Gym': {'push', 'pull', 'legs'}}
# Someone who trains like the plan the splits were modelled on.
LIFTER = {
    'schedule.weekly_availability': {day: 90 for day in DAYS}, 'activity.current_level': 'very_active',
    'activity.training_history': 'experienced', 'activity.sessions_per_week_now': 7, 'activity.rest_days_per_week': 1,
    'goals.focus_areas': ['build_muscle', 'improve_endurance'], 'environment.locations': ['gym', 'outdoors'],
    'activity.preferred_activities': ['strength_training', 'running'],
}


def activity_week(answers=None, own=None, seed=1):
    known = facts({'schedule.weekly_availability': FULL_WEEK, **(answers or {})})
    return activity.build_week(known, activity_limits(known), own or {}, random.Random(seed))


def meal_week(answers=None, own=(), seed=1):
    known = facts(answers)
    return nutrition.build_week(known, nutrition_limits(known), dict.fromkeys(own), random.Random(seed))


def some(rng, field_id, most=3):
    """A random answer to a list question; now and then "none" or no answer at all."""
    roll = rng.random()
    return None if roll < 0.15 else [] if roll < 0.35 else rng.sample(options(field_id), rng.randint(1, most))


def one(rng, field_id):
    return None if rng.random() < 0.2 else rng.choice(options(field_id))


def made_of(entry) -> set[str]:
    """The ingredients of a meal, from the library or composed by the heavy model ("rice:75")."""
    return {
        food for source in entry['built_from']
        for food in (MEALS[source].ingredients if ':' not in source else [source.split(':')[0]])
    }


class ActivityChecks:
    """A random person, and what has to hold for any week that is suggested to them."""

    most_sets, longest_lifting = 3, 60

    def random_answers(self, rng):
        liked = some(rng, 'activity.preferred_activities', 5)
        injuries = None if rng.random() < 0.1 else [
            {'area': area, 'status': rng.choice(['current', 'recovering', 'recurring', 'past'])}
            for area in rng.sample(['neck', 'shoulder', 'elbow', 'wrist_or_hand', 'upper_back', 'lower_back', 'hip',
                                    'knee', 'ankle_or_foot', 'other'], rng.choice([0, 0, 1, 1, 2, 4]))
        ]
        answers = {
            'schedule.weekly_availability': {day: rng.choice([0, 0, 5, 12, 20, 30, 45, 60, 120]) for day in DAYS},
            'schedule.weekly_hours_budget': rng.choice([None, None, 0.5, 2, 5, 20]),
            'schedule.preferred_times': some(rng, 'schedule.preferred_times'),
            'goals.focus_areas': rng.sample(options('goals.focus_areas'), rng.randint(1, 3)),
            'activity.current_level': rng.choice(options('activity.current_level')),
            'activity.training_history': one(rng, 'activity.training_history'),
            'activity.sessions_per_week_now': rng.choice([None, 0, 1, 3, 6, 14]),
            'activity.rest_days_per_week': rng.choice([None, 0, 2, 5, 7]),
            'activity.recovery': one(rng, 'activity.recovery'), 'habits.sleep_quality': one(rng, 'habits.sleep_quality'),
            'body.age_range': one(rng, 'body.age_range'), 'activity.preferred_activities': liked,
            'activity.disliked_activities': [
                a for a in (some(rng, 'activity.disliked_activities', 4) or []) if a not in (liked or [])],
            'activity.mobility_limitations': some(rng, 'activity.mobility_limitations', 2) if rng.random() < 0.3 else None,
            'environment.locations': some(rng, 'environment.locations') or None,
            'environment.equipment': some(rng, 'environment.equipment', 5),
            'environment.practical_constraints': some(rng, 'environment.practical_constraints'),
            'health.injuries': injuries,
            'health.conditions': some(rng, 'health.conditions', 2), 'health.medication_categories': some(rng, 'health.medication_categories', 2),
            'health.clinician_activity_advice': some(rng, 'health.clinician_activity_advice', 2),
        }
        if rng.random() < 0.5:
            # Most random people have something to report, and then nothing demanding is ever
            # suggested. Half are fit and well, so that the hard and heavy items are checked too.
            answers.update({
                'health.injuries': [i for i in injuries or [] if i['status'] == 'past'][:1], 'health.conditions': [],
                'health.medication_categories': [], 'health.clinician_activity_advice': [], 'activity.mobility_limitations': None,
                'activity.current_level': rng.choice(['moderately_active', 'very_active']),
                'activity.training_history': rng.choice(['some_experience', 'experienced']),
                'activity.sessions_per_week_now': rng.choice([None, 6]), 'activity.rest_days_per_week': None,
                'activity.recovery': None, 'habits.sleep_quality': None,
            })
            if rng.random() < 0.5:  # and some of those go to a gym to lift
                answers.update({'environment.locations': ['gym', 'outdoors'], 'goals.focus_areas': ['build_muscle']})
        return answers

    def check(self, answers, own, week):
        def items(question):
            return answers.get(question) or []

        diary = answers['schedule.weekly_availability']
        used = [ITEMS[key] for entry in week for key in entry['built_from']]
        sessions = [item for item in used if isinstance(item, Session)]
        moves = [item for item in used if isinstance(item, Move)]

        days = [entry['day'] for entry in week]
        for day, count in Counter(days).items():
            if count > 1:  # only ever a run and, later, lifting
                both = [entry for entry in week if entry['day'] == day]
                self.assertEqual(sorted(activity.KIND_OF[e['activity']] for e in both), ['cardio', 'strength'])
                self.assertIn('running', [e['activity'] for e in both])
        self.assertFalse(set(days) & set(own), "never on a day of the person's own")
        self.assertLessEqual(len(set(days) | set(own)), max(6, len(own)), 'at least one day off')
        for entry in week:
            self.assertGreaterEqual(entry['minutes'], 10)
        for day in set(days):
            self.assertLessEqual(
                sum(e['minutes'] for e in week if e['day'] == day), diary[DAYS[day]], 'fits in the time they have')
        if answers['schedule.weekly_hours_budget'] is not None and week:
            total = sum(e['minutes'] for e in week) + sum(mine.minutes for mine in own.values())
            self.assertLessEqual(total, answers['schedule.weekly_hours_budget'] * 60)

        hurt = {i['area'] for i in items('health.injuries') if i['status'] != 'past'}
        past = {i['area'] for i in items('health.injuries') if i['status'] == 'past'}
        limits = {'limited_knee_mobility': {'knee'}, 'limited_hip_mobility': {'hip'}, 'limited_back_mobility': {'upper_back', 'lower_back'},
                  'limited_neck_or_shoulder_mobility': {'neck', 'shoulder'}, 'limited_wrist_or_hand_use': {'wrist_or_hand'},
                  'limited_ankle_or_foot_mobility': {'ankle_or_foot'}}
        for limitation in items('activity.mobility_limitations'):
            hurt |= limits.get(limitation, set())
        advice, conditions = items('health.clinician_activity_advice'), items('health.conditions')
        medicines = items('health.medication_categories')
        unknown = any(answers[q] is None for q in (
            'health.injuries', 'health.conditions', 'health.medication_categories', 'health.clinician_activity_advice'))
        for item in used:
            self.assertFalse(item.loads & hurt, f'{item.key} loads an injured area')
            if item.loads & past:
                self.assertFalse(item.impact or item.heavy, item.key)
            if unknown or 'avoid_high_impact' in advice:
                self.assertFalse(item.impact, item.key)
            if unknown or 'avoid_heavy_lifting' in advice or 'high_blood_pressure' in conditions:
                self.assertFalse(item.heavy, item.key)
            if {'low_intensity_only', 'heart_rate_limit'} & set(advice) or 'heart_or_circulatory' in conditions or 'heart' in medicines:
                self.assertEqual(item.effort, 1, item.key)
            if {'uses_mobility_aid', 'prefers_seated_exercise'} & set(items('activity.mobility_limitations')):
                self.assertTrue(item.seated, item.key)
            if 'balance_difficulty' in items('activity.mobility_limitations'):
                self.assertFalse(item.balance, item.key)
            if 'blood_thinners' in medicines:
                self.assertFalse(item.contact, item.key)

        places = set(items('environment.locations')) or {'home', 'outdoors'}
        have = places | set(items('environment.equipment')) | (GYM_EQUIPMENT if 'gym' in places else set())
        disliked = set(items('activity.disliked_activities'))
        self.assertFalse(disliked & {entry['activity'] for entry in week})
        for entry in week:
            self.assertLessEqual(
                entry['minutes'], getattr(ITEMS[entry['built_from'][0]], 'longest', self.longest_lifting), entry['title'])
        for session in sessions:
            self.assertTrue(not session.where or session.where & have, f'{session.key}: nowhere to do it')
            if session.only_if_liked:
                self.assertIn(session.activity, items('activity.preferred_activities'))
        for move in moves:
            self.assertTrue(all(choice & have for choice in move.equipment), f'{move.key}: no equipment for it')
        hard_cardio = {e['day'] for e in week if e['effort'] == HARD and activity.KIND_OF[e['activity']] != 'strength'}
        hard = hard_cardio | {day for day, mine in own.items() if mine.hard}
        self.assertFalse({(day + 1) % 7 for day in hard_cardio} & hard, 'no two hard days in a row')
        self.assertFalse({(day - 1) % 7 for day in hard_cardio} & hard, 'no two hard days in a row')

        lifting = {}
        for entry in week:
            used_here = [ITEMS[key] for key in entry['built_from']]
            if not isinstance(used_here[0], Move):
                continue
            lifting[entry['day']] = {MUSCLES[m.pattern] for m in used_here if m.pattern in MUSCLES}
            names = ' / '.join(e['name'] for e in entry['exercises']).casefold()
            for move in used_here:
                self.assertIn(move.name.casefold(), names, 'every exercise is listed')
            for exercise in entry['exercises']:
                self.assertIn(exercise['sets'], range(1, self.most_sets + 1))
                self.assertTrue(exercise['reps'])
        worked = {day: set().union(*(NAMED[t] for t in mine.titles)) if mine.titles else {'push', 'pull', 'legs'}
                  for day, mine in own.items() if 'strength' in mine.kinds}
        worked.update(lifting)
        for day, muscles in lifting.items():
            for next_to in ((day - 1) % 7, (day + 1) % 7):
                self.assertFalse(muscles & worked.get(next_to, set()), 'muscles get a day in between')

    def random_week_of_their_own(self, rng):
        own = {}
        for day in rng.sample(range(7), rng.choice([0, 0, 1, 3, 7])):
            kind = rng.choice(activity.KINDS)
            titles = (rng.choice(list(NAMED)),) if kind == 'strength' and rng.random() < 0.7 else ()
            own[day] = activity.Own(rng.choice([15, 45, 90]), frozenset({kind}), rng.random() < 0.3, titles)
        return own


class RandomPeopleActivityTests(ActivityChecks, SimpleTestCase):
    def test_every_week_respects_what_the_person_said(self):
        built, suggested, names = Counter(), set(), set()
        for seed in range(1500):
            rng = random.Random(seed)
            answers, own = self.random_answers(rng), self.random_week_of_their_own(rng)
            known = facts(answers)
            limits = activity_limits(known)
            if limits.stops:
                built['stopped'] += 1
                continue
            week = activity.build_week(known, limits, own, rng)
            built['week' if week else 'nothing'] += 1
            suggested |= {key for entry in week for key in entry['built_from']}
            names |= {entry['title'] for entry in week}
            with self.subTest(seed=seed):
                self.check(answers, own, week)
        self.assertGreater(built['week'], 700, built)
        self.assertGreater(built['stopped'], 100, built)
        tags = {tag for key in suggested for tag in ('impact', 'heavy', 'contact', 'balance', 'seated') if getattr(ITEMS[key], tag)}
        self.assertEqual(len(tags), 5, 'demanding items came up, so the checks above were real')
        self.assertLessEqual({'Upper A', 'Push', 'Pull'}, names, 'split weeks came up too')


class ActivityWeekTests(SimpleTestCase):
    def test_everything_in_the_library_can_be_suggested_to_someone(self):
        well_equipped = {
            'environment.equipment': options('environment.equipment'), 'environment.locations': options('environment.locations'),
            'activity.preferred_activities': options('activity.preferred_activities'),
        }
        people = [
            {**well_equipped, 'activity.current_level': level, 'activity.training_history': history, 'goals.focus_areas': [focus]}
            for level, history in (('very_active', 'experienced'), ('moderately_active', 'some_experience'), ('lightly_active', 'new_to_exercise'))
            for focus in ('get_stronger', 'improve_endurance', 'improve_mobility')
        ]
        people += [
            {'health.injuries': [{'area': area, 'status': 'current'} for area in areas], 'goals.focus_areas': [focus]}
            for areas in (['knee', 'ankle_or_foot'], ['knee', 'ankle_or_foot', 'hip', 'lower_back'], ['shoulder', 'elbow', 'neck'], ['neck', 'lower_back'])
            for focus in ('get_stronger', 'improve_endurance', 'improve_mobility')
        ]
        people += [{'activity.mobility_limitations': ['uses_mobility_aid']}, {'environment.locations': ['home']}]
        people += [{  # three full-body days at home with bands
            'environment.equipment': ['resistance_bands'], 'environment.locations': ['home'], 'goals.focus_areas': ['build_muscle'],
            'activity.current_level': 'moderately_active', 'activity.training_history': history,
        } for history in ('new_to_exercise', 'some_experience')]
        # Lifters with a full gym, with a few things at home, and with a sore shoulder.
        people += [
            {**LIFTER, 'environment.equipment': equipment, 'environment.locations': places, **more}
            for equipment, places in (([], ['gym']), (['dumbbells', 'bench'], ['home']), (['resistance_bands', 'dumbbells', 'bench'], ['home']))
            for more in ({}, {'health.injuries': [{'area': 'shoulder', 'status': 'current'}]})
        ]
        suggested = {
            key for answers in people for seed in range(40)
            for entry in activity_week(answers, seed=seed) for key in entry['built_from']
        }
        self.assertEqual(set(ITEMS) - suggested, set())

    def test_a_week_is_complete_enough_to_follow(self):
        week = activity_week({'environment.equipment': ['dumbbells'], 'schedule.preferred_times': ['evening']})
        self.assertGreaterEqual(len(week), 3)
        self.assertEqual({entry['time_of_day'] for entry in week}, {'evening'})
        strength = next(entry for entry in week if entry['activity'] == 'strength_training')
        self.assertGreaterEqual(len(strength['built_from']), 4)
        names = [exercise['name'] for exercise in strength['exercises']]
        self.assertEqual(len(names), len(set(names)), 'no exercise twice')
        self.assertTrue(all(entry['details'] for entry in week))

    def test_an_experienced_lifter_who_runs_gets_a_split_week_with_runs_and_a_rest_day(self):
        for seed in range(12):
            week = activity_week(LIFTER, seed=seed)
            lifting = [e for e in week if e['activity'] == 'strength_training']
            self.assertEqual(
                [e['title'].split(' \u2014 ')[0] for e in lifting], ['Upper A', 'Lower A', 'Push', 'Pull', 'Lower B'])
            runs = [e for e in week if e['activity'] == 'running']
            self.assertEqual([e['title'] for e in sorted(runs, key=lambda e: e['minutes'])], ['Short easy run', 'Longer easy run'])
            self.assertEqual(len({e['day'] for e in week}), 6, 'one day off')
            both = {e['day'] for e in runs} & {e['day'] for e in lifting}
            self.assertEqual(len(both), 1, 'a run in the morning and lifting later')
            self.assertEqual([e['time_of_day'] for e in week if e['day'] in both], ['morning', 'evening'])
            for session in lifting:
                self.assertIn(len(session['exercises']), (5, 6))
            upper = lifting[0]['exercises']
            self.assertEqual((upper[0]['sets'], upper[0]['reps']), (3, '5\u20138'), 'heavy compound work first')

    def test_a_run_and_lifting_share_a_day_only_when_it_has_time_for_both(self):
        # Their own upper body session rules out the Pull that would go with the run on the days next to it.
        own = {0: activity.Own(60, frozenset({'strength'}), titles=('Upper A',))}
        for long_day in range(1, 7):
            diary = {day: 90 if i == long_day else 60 for i, day in enumerate(DAYS)}
            sessions = Counter(e['day'] for e in activity_week({**LIFTER, 'schedule.weekly_availability': diary}, own))
            self.assertEqual({day for day, count in sessions.items() if count > 1}, {long_day} - {1, 6})

    def test_muscle_as_any_goal_gets_a_split_unless_endurance_comes_first(self):
        # Losing fat first and building muscle second, training five days with two off.
        cutting = {**LIFTER, 'activity.current_level': 'moderately_active', 'activity.sessions_per_week_now': 5,
                   'activity.rest_days_per_week': 2, 'activity.preferred_activities': ['walking'],
                   'goals.focus_areas': ['lose_body_fat', 'build_muscle']}
        week = activity_week(cutting)
        self.assertEqual(
            [e['title'].split(' \u2014 ')[0] for e in week if e['exercises']], ['Upper A', 'Lower A', 'Upper B', 'Lower B'])
        self.assertEqual(len(week), 5)
        endurance = activity_week({**cutting, 'goals.focus_areas': ['improve_endurance', 'build_muscle']})
        self.assertFalse({'Upper A', 'Push', 'Pull'} & {e['title'] for e in endurance})

    def test_without_heavy_weights_there_are_no_low_rep_ranges(self):
        for answer in ({'health.clinician_activity_advice': ['avoid_heavy_lifting']},
                       {'health.clinician_activity_advice': ['low_intensity_only']}, {'health.conditions': None}):
            with self.subTest(answer=answer):
                lifting = [e for e in activity_week({**LIFTER, **answer}) if e['exercises']]
                self.assertTrue(lifting)
                for session in lifting:
                    lowest = [int(x['reps'].split('\u2013')[0]) for x in session['exercises'] if ' s' not in x['reps']]
                    self.assertTrue(all(reps >= 10 for reps in lowest), session['exercises'])
                    self.assertNotIn('add a little weight', session['details'])

    def test_their_own_split_sessions_are_not_suggested_again(self):
        own = {
            0: activity.Own(60, frozenset({'strength'}), titles=('Upper A',)),
            2: activity.Own(60, frozenset({'strength'}), titles=('Lower A',)),
        }
        titles = {e['title'].split(' \u2014 ')[0] for seed in range(8) for e in activity_week(LIFTER, own, seed)}
        self.assertFalse(titles & {'Upper A', 'Lower A'})
        self.assertLessEqual({'Push', 'Pull', 'Lower B'}, titles)

    def test_short_days_get_shorter_sessions(self):
        week = activity_week({**LIFTER, 'schedule.weekly_availability': {day: 25 for day in DAYS}}, seed=3)
        lifting = [e for e in week if e['activity'] == 'strength_training']
        self.assertTrue(lifting)
        for session in lifting:
            self.assertLessEqual(session['minutes'], 25)
            self.assertLessEqual(sum(x['sets'] for x in session['exercises']), 9)

    def test_what_someone_wants_shapes_the_week(self):
        def strength_share(focus):
            weeks = [activity_week({'goals.focus_areas': [focus], 'activity.current_level': 'very_active'}, seed=s) for s in range(10)]
            kinds = Counter(activity.KIND_OF[e['activity']] for week in weeks for e in week)
            return kinds['strength'] / sum(kinds.values())

        self.assertGreater(strength_share('build_muscle'), strength_share('improve_endurance'))

    def test_what_they_enjoy_comes_up_more(self):
        def runs(answers):
            weeks = [activity_week({'activity.current_level': 'moderately_active', 'activity.training_history': 'some_experience',
                                    'goals.focus_areas': ['improve_endurance'], **answers}, seed=s) for s in range(20)]
            return sum(e['activity'] == 'running' for week in weeks for e in week)

        liked = runs({'activity.preferred_activities': ['running']})
        self.assertGreater(liked, 20, 'at least one a week')
        for answers in ({}, {'activity.preferred_activities': ['walking']}, {'activity.disliked_activities': ['running']}):
            self.assertEqual(runs(answers), 0, 'running is for people who said they like it')

    def test_what_they_already_do_counts_and_is_built_around(self):
        level = {'activity.current_level': 'lightly_active'}
        self.assertEqual(len(activity_week(level)), 4)
        own = {0: activity.Own(30, frozenset({'cardio'})), 2: activity.Own(30, frozenset({'cardio'}))}
        week = activity_week(level, own)
        self.assertEqual(len(week), 2)
        self.assertIn('strength', {activity.KIND_OF[e['activity']] for e in week}, 'what is missing, not more of the same')
        self.assertEqual(activity_week(level, {day: activity.Own(30, frozenset({'cardio'})) for day in range(4)}), [])

    def test_someone_starting_out_is_not_given_too_much(self):
        beginner = {'activity.current_level': 'sedentary', 'activity.sessions_per_week_now': 0,
                    'activity.training_history': 'new_to_exercise'}
        for seed in range(20):
            week = activity_week(beginner, seed=seed)
            self.assertEqual(len(week), 2)
            self.assertTrue(all(e['minutes'] <= 20 and e['effort'] < HARD for e in week))
            self.assertTrue(all(ITEMS[key].skill == 0 for e in week for key in e['built_from']))

    def test_someone_who_can_stand_is_not_given_seated_stand_ins(self):
        cardio = {e['title'] for seed in range(20) for e in activity_week({'environment.locations': ['home']}, seed=seed)
                  if isinstance(ITEMS[e['built_from'][0]], Session) and ITEMS[e['built_from'][0]].kind == 'cardio'}
        self.assertEqual(cardio, {'Marching on the spot'})

    def test_someone_experienced_is_not_given_the_beginners_version(self):
        experienced = {'activity.current_level': 'very_active', 'activity.training_history': 'experienced'}
        for equipment in ([], ['dumbbells', 'bench']):
            used = {key for seed in range(20) for e in activity_week({**experienced, 'environment.equipment': equipment}, seed=seed)
                    for key in e['built_from']}
            self.assertFalse(used & {'wall_push_up', 'incline_push_up', 'knee_push_up', 'knee_plank', 'chair_stand', 'easy_walk'})
        gentle = activity_week({**experienced, 'health.clinician_activity_advice': ['low_intensity_only']})
        self.assertTrue(gentle and all(e['effort'] == 1 for e in gentle), 'unless that is what their limits leave')

    def test_poor_sleep_or_tiredness_makes_a_lighter_week(self):
        level = {'activity.current_level': 'very_active', 'activity.training_history': 'experienced'}
        usual = activity_week(level)
        for answer in ({'habits.sleep_quality': 'poor'}, {'activity.recovery': 'often_tired'}, {'habits.stress_level': 'very_high'}):
            with self.subTest(answer=answer):
                week = activity_week({**level, **answer})
                self.assertLess(len(week), len(usual))
                self.assertTrue(all(e['effort'] < HARD for e in week))

    def test_strength_days_are_kept_apart(self):
        def strength_days(answers, own=None, seed=1):
            week = activity_week({'activity.current_level': 'moderately_active', 'goals.focus_areas': ['get_stronger'], **answers}, own, seed)
            return len(week), [e['day'] for e in week if isinstance(ITEMS[e['built_from'][0]], Move)]

        def free(**minutes):
            return {'schedule.weekly_availability': {day: minutes.get(day, 0) for day in DAYS}}

        def runs_on(*days):
            return {day: activity.Own(35, frozenset({'cardio'})) for day in days}

        for seed in range(20):
            _, days = strength_days({}, seed=seed)
            self.assertGreaterEqual(len(days), 2)
            # Friday and Saturday have the most time, but Tuesday leaves a day in between.
            _, days = strength_days(free(tue=30, fri=45, sat=60), runs_on(0, 2, 6), seed)
            self.assertEqual(days, [1, 4])
            # Sunday and Monday have the most time, and they are next to each other as well.
            _, days = strength_days(free(mon=45, thu=30, sun=60), runs_on(1, 2, 4), seed)
            self.assertEqual(days, [3, 6])
            # With no other day to go to, one of the two becomes something else.
            self.assertEqual(strength_days(free(fri=45, sat=60), runs_on(0, 2), seed), (2, [4]))
            self.assertEqual(strength_days(free(mon=45, sun=60), runs_on(2, 4), seed), (2, [0]), 'the week repeats')

    def test_no_time_is_said_plainly(self):
        self.assertEqual(activity.time_stops(facts()), ())
        nothing = {day: 5 for day in DAYS}
        self.assertEqual([s.fix for s in activity.time_stops(facts({'schedule.weekly_availability': nothing}))], ['schedule.weekly_availability'])
        self.assertEqual([s.fix for s in activity.time_stops(facts({'schedule.weekly_hours_budget': 0}))], ['schedule.weekly_hours_budget'])

    def test_asked_again_it_comes_up_with_something_else(self):
        weeks = {str(activity_week(seed=seed)) for seed in range(8)}
        self.assertGreater(len(weeks), 4)


class MealChecks:
    """A random person, and what has to hold for any meals that are suggested to them."""

    # What people write, and every ingredient that contains it (or, for the second list, often
    # carries traces of it). By hand, so it does not depend on the groups in the library.
    CONTAINS = {
        'peanuts': (['peanut_butter'], ['bread', 'gram_flour', 'roasted_chana', 'almonds', 'walnuts', 'tahini', 'pumpkin_seeds',
                                        'chia_seeds', 'fox_nuts', 'dates', 'raisins']),
        'milk': (['milk', 'curd', 'paneer', 'cheese', 'buttermilk'], ['bread', 'wrap']),
        'eggs': (['eggs'], ['bread', 'pasta']),
        'gluten': (['wheat_flour', 'bread', 'wrap', 'pasta', 'semolina', 'broken_wheat', 'couscous', 'soy_sauce'],
                   ['rice_noodles', 'oats', 'ragi', 'gram_flour', 'roasted_chana', 'soya_chunks']),
        'soya': (['tofu', 'soya_chunks', 'edamame', 'soy_milk', 'soy_sauce'], ['rice_noodles', 'bread', 'wrap', 'pasta', 'peanut_butter']),
        'cashew nuts': (['almonds', 'walnuts'], ['bread', 'peanut_butter', 'coconut', 'coconut_milk', 'tahini', 'pumpkin_seeds',
                                                 'soy_milk', 'dates', 'raisins']),
        'sesame': (['tahini'], ['bread', 'pumpkin_seeds', 'chia_seeds']),
        'fish': (['white_fish', 'salmon', 'tuna'], ['prawns']),
        'prawns': (['prawns'], ['white_fish', 'salmon', 'tuna']),
        'dry fruits': (['almonds', 'walnuts', 'peanut_butter', 'coconut', 'coconut_milk', 'raisins', 'dates'],
                       ['bread', 'soy_milk', 'gram_flour', 'roasted_chana', 'tahini', 'pumpkin_seeds', 'chia_seeds', 'fox_nuts']),
        'spices': (['spices', 'cinnamon', 'chilli', 'black_pepper', 'mustard_seeds', 'ginger'], []),
        'mustard': (['mustard_seeds'], ['pasta', 'spices']),
        'tomato': (['tomato'], []),
    }
    ANIMALS = {
        'vegan': {'milk', 'curd', 'paneer', 'cheese', 'buttermilk', 'eggs', 'white_fish', 'salmon', 'tuna', 'prawns', 'chicken'},
        'vegetarian': {'eggs', 'white_fish', 'salmon', 'tuna', 'prawns', 'chicken'},
        'eggetarian': {'white_fish', 'salmon', 'tuna', 'prawns', 'chicken'},
        'pescatarian': {'chicken'}, 'omnivore': set(), 'flexitarian': set(),
    }
    # Not to be eaten raw, or dry. By hand.
    HAS_TO_BE_COOKED = {
        'chicken', 'eggs', 'white_fish', 'salmon', 'prawns', 'rice', 'rice_noodles', 'pasta', 'wheat_flour', 'gram_flour',
        'semolina', 'broken_wheat', 'couscous', 'quinoa', 'lentils', 'toor_dal', 'moong_dal', 'urad_dal', 'kidney_beans',
        'potato', 'sweet_potato', 'soya_chunks', 'moong_sprouts', 'aubergine', 'okra', 'green_beans',
    }

    def random_person(self, rng):
        allergies = rng.sample(list(self.CONTAINS), rng.choice([0, 0, 1, 2, 3]))
        intolerances = rng.sample(list(self.CONTAINS), rng.choice([0, 0, 1, 2]))
        pattern = rng.choice(options('food.dietary_pattern'))
        answers = {
            'food.allergies': allergies, 'food.intolerances': intolerances, 'food.dietary_pattern': pattern,
            'food.disliked_foods': rng.sample(['spinach', 'mushrooms', 'okra', 'paneer', 'bananas'], rng.choice([0, 1, 2])),
            'food.liked_foods': rng.sample(['chickpeas', 'rice', 'dal', 'eggs'], rng.choice([0, 1, 2])),
            'food.meal_slots': some(rng, 'food.meal_slots', 6) or None,
            'food.cooking_resources': some(rng, 'food.cooking_resources'),
            'food.cooking_time': one(rng, 'food.cooking_time'), 'food.budget': one(rng, 'food.budget'),
            'food.cultural_preferences': rng.choice([None, [], ['no_onion_or_garlic'], ['halal'], ['kosher']]),
            'health.conditions': rng.choice([None, [], ['high_blood_pressure']]),
        }
        own = {(rng.randrange(7), slot) for slot in rng.sample(options('food.meal_slots'), rng.choice([0, 1, 3]))}
        return answers, own

    def check(self, answers, own, week, gaps):
        ingredients = set().union(*map(made_of, week))
        for allergy in answers['food.allergies']:
            contains, traces = self.CONTAINS[allergy]
            self.assertFalse(ingredients & {*contains, *traces}, f'allergic to {allergy}')
        for intolerance in answers['food.intolerances']:
            self.assertFalse(ingredients & set(self.CONTAINS[intolerance][0]), f'cannot have {intolerance}')
        self.assertFalse(ingredients & self.ANIMALS.get(answers['food.dietary_pattern'], self.ANIMALS['vegan']))
        for disliked, ingredient in (('spinach', 'spinach'), ('mushrooms', 'mushroom'), ('okra', 'okra'), ('paneer', 'paneer'), ('bananas', 'banana')):
            if disliked in answers['food.disliked_foods']:
                self.assertNotIn(ingredient, ingredients)
        customs = answers['food.cultural_preferences'] or []
        if 'no_onion_or_garlic' in customs:
            self.assertFalse(ingredients & {'onion', 'garlic'})
        if 'kosher' in customs:
            for entry in week:
                self.assertFalse('chicken' in made_of(entry) and made_of(entry) & set(self.CONTAINS['milk'][0]))
        kitchen = answers['food.cooking_resources']
        if kitchen is not None and not set(kitchen) - {'no_cooking_facilities', 'blender'}:
            self.assertFalse(ingredients & self.HAS_TO_BE_COOKED, 'nothing to cook with')
        if answers['health.conditions'] != []:
            self.assertFalse(ingredients & {'soy_sauce', 'cheese'}, 'plain food only')

        slots = answers['food.meal_slots'] or ['breakfast', 'lunch', 'dinner']
        filled = [(e['day'], e['slot']) for e in week]
        self.assertEqual(len(filled), len(set(filled)))
        self.assertFalse(set(filled) & own, "never over the person's own")
        to_fill = {(day, slot) for day in range(7) for slot in slots} - own
        self.assertLessEqual(set(filled), to_fill)
        self.assertEqual({slot for _, slot in to_fill - set(filled)}, set(gaps), 'what is not covered is reported')
        for entry in week:
            for ingredient in made_of(entry):
                name = 'egg' if ingredient == 'eggs' else INGREDIENTS[ingredient].name
                self.assertIn(name, entry['details'], 'everything in it is on the page')


class RandomPeopleMealTests(MealChecks, SimpleTestCase):
    def test_every_week_respects_what_the_person_said(self):
        served = 0
        for seed in range(500):
            rng = random.Random(seed)
            answers, own = self.random_person(rng)
            known = facts(answers)
            limits = nutrition_limits(known)
            self.assertEqual(limits.stops, ())
            week, gaps = nutrition.build_week(known, limits, dict.fromkeys(own), rng)
            served += len(week)
            with self.subTest(seed=seed):
                self.check(answers, own, week, gaps)
        self.assertGreater(served, 5000)


class MealWeekTests(SimpleTestCase):
    def test_every_meal_in_the_library_can_be_suggested_to_someone(self):
        served = {
            entry['built_from'][0]
            for pattern in ('omnivore', 'vegetarian', 'vegan') for seed in range(40)
            for entry in meal_week({
                'food.dietary_pattern': pattern, 'food.cooking_resources': ['full_kitchen'], 'food.budget': 'flexible',
                'food.meal_slots': options('food.meal_slots'),
            }, seed=seed)[0]
        }
        self.assertEqual(set(MEALS) - served, set())

    def test_meals_vary(self):
        for seed in range(20):
            week, gaps = meal_week(seed=seed)
            self.assertEqual((len(week), gaps), (21, []))
            by_day = {day: [e['title'] for e in week if e['day'] == day] for day in range(7)}
            for day in range(7):
                self.assertEqual(len(set(by_day[day])), 3, 'nothing twice in a day')
                self.assertFalse(set(by_day[day]) & set(by_day.get(day - 1, [])), 'nothing two days running')
            self.assertLessEqual(max(Counter(e['title'] for e in week).values()), 3)

    def test_with_only_two_to_choose_from_lunch_and_dinner_still_differ(self):
        few = [MEALS[key] for key in ('paneer_salad', 'poha_salad', 'curd_bowl')]
        with mock.patch.object(nutrition, 'ALL_MEALS', few):
            week, _ = meal_week()
        for day in range(7):
            self.assertEqual(len({e['title'] for e in week if e['day'] == day and e['slot'] in ('lunch', 'dinner')}), 2)

    def test_people_without_a_kitchen_get_a_varied_week_too(self):
        for diet in ('vegetarian', 'vegan'):
            for allergies in ([], ['nuts'], ['dry fruits']):
                week, gaps = meal_week({
                    'food.dietary_pattern': diet, 'food.allergies': allergies, 'food.cooking_resources': ['no_cooking_facilities'],
                })
                with self.subTest(diet=diet, allergies=allergies):
                    self.assertEqual((len(week), gaps), (21, []))
                    self.assertEqual(len({(e['day'], e['title']) for e in week}), 21, 'nothing twice in a day')
                    self.assertGreaterEqual(len({e['title'] for e in week if e['slot'] != 'breakfast'}), 4)

    def test_liked_foods_come_up_more(self):
        def with_paneer(answers):
            weeks = [meal_week(answers, seed=seed)[0] for seed in range(15)]
            return sum('paneer' in MEALS[e['built_from'][0]].ingredients for week in weeks for e in week)

        self.assertGreater(with_paneer({'food.liked_foods': ['paneer']}), 1.4 * with_paneer({}))

    def test_time_and_budget_are_respected_when_there_is_enough_to_choose_from(self):
        week, _ = meal_week({'food.cooking_time': '15_to_30_min', 'food.budget': 'tight'})
        for entry in week:
            meal = MEALS[entry['built_from'][0]]
            self.assertLessEqual((meal.minutes, meal.cost), (30, 2))

    def test_someone_who_eats_mostly_plants_gets_mostly_plants(self):
        def with_meat(pattern):
            weeks = [meal_week({'food.dietary_pattern': pattern}, seed=seed)[0] for seed in range(15)]
            return sum(bool({'poultry', 'fish', 'shellfish'} & MEALS[e['built_from'][0]].contains) for week in weeks for e in week)

        self.assertLess(with_meat('flexitarian'), 0.6 * with_meat('omnivore'))

    def test_a_meal_nothing_fits_is_reported_and_the_rest_still_planned(self):
        # Every main without cooking has tomato, cucumber or lettuce in it.
        week, gaps = meal_week({
            'food.cooking_resources': ['no_cooking_facilities'], 'food.allergies': ['tomato', 'cucumber', 'lettuce'],
        })
        self.assertEqual(gaps, ['lunch', 'dinner'])
        self.assertEqual({e['slot'] for e in week}, {'breakfast'})
