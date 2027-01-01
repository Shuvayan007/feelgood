"""Reading exercise lines, the nutrition numbers, and when a calorie target is given."""
from django.test import SimpleTestCase

from wellness.exercises import as_text, parse
from wellness.suggest.food_library import INGREDIENTS, MEALS
from wellness.suggest.nutrients import PER_100G, PORTIONS, describe, macros, scaled, split
from wellness.suggest.targets import HEIGHT, WEIGHT, NoTarget, Target, daily_target

from .helpers import facts

# One line of each kind, as someone would paste them from their own plan.
PLAN = """\
Barbell bench press 3×5–8
chest-supported row 3×6–10
Bulgarian split squat 3×8–12/leg
- Plank 2x30 sec
1. Pull-ups 3 sets of 6 to 10 reps
5x5 back squat
Run 5 x 400m
Stretch
"""


class ExerciseLineTests(SimpleTestCase):
    def test_lines_are_read_as_names_sets_and_repetitions(self):
        self.assertEqual([(e['name'], e['sets'], e['reps']) for e in parse(PLAN)], [
            ('Barbell bench press', 3, '5–8'), ('chest-supported row', 3, '6–10'),
            ('Bulgarian split squat', 3, '8–12/leg'), ('Plank', 2, '30 s'), ('Pull-ups', 3, '6–10'),
            ('back squat', 5, '5'), ('Run', 5, '400m'), ('Stretch', None, ''),
        ])

    def test_what_was_read_reads_the_same_again(self):
        self.assertEqual(parse(as_text(parse(PLAN))), parse(PLAN))

    def test_lines_that_cannot_be_used_are_named(self):
        for text, message in (('x\n3x10', 'Line 2'), ('Squat 40x3', 'between 1 and 20'), ('a' * 81, 'under 80'),
                              ('\n'.join(['Squat'] * 31), 'At most 30')):
            with self.subTest(text=text[:20]), self.assertRaisesMessage(ValueError, message):
                parse(text)


class NutrientTests(SimpleTestCase):
    def test_every_ingredient_has_plausible_values(self):
        self.assertEqual(set(PER_100G), set(INGREDIENTS))
        for name, (kcal, protein, carbs, fat) in PER_100G.items():
            with self.subTest(ingredient=name):
                self.assertLessEqual(protein + carbs + fat, 101)
                # Energy from the macros, give or take the fibre and rounding.
                from_macros = 4 * protein + 4 * carbs + 9 * fat
                self.assertLessEqual(kcal, from_macros + 20)
                self.assertGreaterEqual(kcal, 0.65 * from_macros - 15)

    def test_every_meal_has_an_amount_of_each_of_its_ingredients(self):
        self.assertEqual(set(PORTIONS), set(MEALS))
        ranges = {'breakfast': (180, 750), 'main': (250, 800), 'snack': (15, 350)}
        for key, meal in MEALS.items():
            with self.subTest(meal=key):
                self.assertEqual(set(PORTIONS[key]), set(meal.ingredients))
                kcal = macros(PORTIONS[key]).kcal
                self.assertTrue(any(low <= kcal <= high for low, high in (ranges[k] for k in meal.kinds)), kcal)

    def test_a_bigger_serving_grows_the_food_and_not_the_flavouring(self):
        portion = scaled(PORTIONS['scrambled_eggs'], 1.4)
        self.assertEqual((portion['eggs'], portion['bread'], portion['oil'], portion['tomato']), (150, 105, 7, 60))
        text = describe(portion)
        self.assertIn('3 eggs', text)
        self.assertIn('3 slices of wholegrain bread', text)

    def test_the_shares_always_add_up(self):
        self.assertEqual(sum(split(33, 33, 14.6)), 100)
        self.assertEqual(split(0, 0, 0), (0, 0, 0))


class TargetTests(SimpleTestCase):
    person = {'body.weight_kg': 70, 'body.height_cm': 170, 'activity.current_level': 'moderately_active',
              'goals.focus_areas': ['general_fitness']}

    def target(self, **answers):
        return daily_target(facts({**self.person, **{k.replace('__', '.'): v for k, v in answers.items()}}))

    def test_it_follows_weight_activity_and_the_goal(self):
        steady = self.target()
        self.assertEqual(steady.kcal, 2400)
        self.assertEqual(steady.kcal, 50 * round(34 * 70 / 50))
        self.assertGreater(self.target(goals__focus_areas=['build_muscle']).kcal, steady.kcal)
        self.assertEqual(self.target(goals__focus_areas=['lose_body_fat']).kcal, 1900)
        muscle = self.target(goals__focus_areas=['build_muscle'])
        self.assertEqual(muscle.protein, round(1.6 * 70))
        self.assertAlmostEqual(4 * muscle.protein + 4 * muscle.carbs + 9 * muscle.fat, muscle.kcal, delta=10)

    def test_a_deficit_needs_a_height_known_health_and_room_to_lose(self):
        lose = {'goals__focus_areas': ['lose_body_fat']}
        cases = (
            ({'body__height_cm': None}, HEIGHT), ({'body__weight_kg': 52}, ''), ({'health__conditions': None}, 'health.conditions'),
            ({'health__conditions': ['high_blood_pressure']}, ''),
        )
        for answers, fix in cases:
            with self.subTest(answers=answers):
                target = self.target(**lose, **answers)
                self.assertEqual([note[1] for note in target.notes], [fix])
                self.assertIn('to hold your weight', target.basis)
        # A small, inactive person is not taken below the floor, or below what they need.
        small = self.target(**lose, body__weight_kg=50, body__height_cm=150, activity__current_level='sedentary')
        self.assertEqual(small.kcal, 1450)

    def test_no_target_where_food_is_part_of_looking_after_health(self):
        for answers in ({'health__conditions': ['diabetes_or_blood_sugar']}, {'health__conditions': ['kidney']},
                        {'health__conditions': ['disordered_eating_history']}, {'health__pregnancy_considerations': 'pregnant'},
                        {'health__medication_categories': ['blood_thinners']},
                        {'health__clinician_dietary_advice': ['low_sodium']}):
            with self.subTest(answers=answers):
                target = self.target(**answers)
                self.assertIsInstance(target, NoTarget)
                self.assertEqual(target.fix, '')

    def test_without_a_weight_it_asks_for_one(self):
        target = self.target(body__weight_kg=None)
        self.assertEqual((type(target), target.fix), (NoTarget, WEIGHT))
        self.assertIsInstance(self.target(), Target)
