"""The libraries are data that people's safety rests on, so the data itself is tested: what a meal
is called against what it is made of, and what an exercise is against what it is tagged as."""
import re

from django.test import SimpleTestCase

from onboarding.catalog import get_catalog
from wellness.models import ActivityEntry, MealEntry
from wellness.suggest import activity_library, rules
from wellness.suggest.activity import KIND_OF
from wellness.suggest.activity_library import ALL_MOVES, ALL_SESSIONS, ITEMS
from wellness.suggest.food_library import ALL_MEALS, INGREDIENTS, MEALS, find_foods, groups_for
from wellness.suggest.nutrition import SLOTS
from wellness.suggest.rules import NutritionLimits

from .helpers import options

# The way people write them, and an ingredient that must then be left out. Written by hand on
# purpose: it does not come from the word lists it checks.
ALLERGIES = [
    ('Peanuts', 'peanut_butter'), ('groundnut', 'peanut_butter'), ('all nuts', 'peanut_butter'), ('nuts', 'almonds'),
    ('tree nuts', 'walnuts'), ('cashews', 'almonds'), ('almond', 'walnuts'), ('Badam', 'almonds'),
    ("cow's milk", 'paneer'), ('milk', 'curd'), ('dairy products', 'cheese'), ('lactose', 'milk'), ('ghee', 'buttermilk'),
    ('paneer', 'milk'), ('yoghurt', 'curd'), ('egg', 'eggs'), ('eggs', 'eggs'), ('egg whites', 'eggs'),
    ('wheat', 'bread'), ('gluten', 'pasta'), ('Gluten-free', 'couscous'), ('atta', 'wheat_flour'), ('rava', 'semolina'),
    ('gluten', 'soy_sauce'), ('soy', 'tofu'), ('soya', 'soya_chunks'), ('soybeans', 'edamame'), ('tofu', 'soy_milk'),
    ('fish', 'salmon'), ('fish', 'tuna'), ('salmon', 'white_fish'), ('seafood', 'prawns'), ('seafood', 'white_fish'),
    ('shellfish', 'prawns'), ('shrimps', 'prawns'), ('crab', 'prawns'), ('sesame seeds', 'tahini'), ('til', 'tahini'),
    ('hummus', 'tahini'), ('mustard', 'mustard_seeds'), ('chickpeas', 'gram_flour'), ('chana', 'chickpeas'), ('dal', 'toor_dal'),
    ('lentils', 'lentils'), ('rajma', 'kidney_beans'), ('peas', 'peas'), ('beans', 'black_beans'), ('corn', 'corn'),
    ('tomatoes', 'tomato'), ('potatoes', 'potato'), ('brinjal', 'aubergine'), ('egg plant', 'aubergine'), ('capsicum', 'bell_pepper'),
    ('nightshades', 'tomato'), ('onions', 'onion'), ('garlic', 'garlic'), ('mushrooms', 'mushroom'), ('coconut', 'coconut_milk'),
    ('banana', 'banana'), ('strawberries', 'berries'), ('citrus', 'lemon'), ('oranges', 'orange'), ('oats', 'oats'),
    ('rice', 'flattened_rice'), ('chilli', 'chilli'), ('coriander', 'coriander_leaves'), ('coriander', 'spices'),
    ('olives', 'oil'), ('avocados', 'avocado'), ('shell fish', 'prawns'), ('yeast', 'bread'), ('yeast', 'wrap'),
    # General words mean everything they can mean.
    ('dry fruits', 'almonds'), ('Dry fruit', 'walnuts'), ('dry fruits', 'raisins'), ('dry fruits', 'dates'),
    ('dry fruits', 'peanut_butter'), ('mewa', 'almonds'), ('dried fruit', 'raisins'), ('seeds', 'pumpkin_seeds'),
    ('seeds', 'chia_seeds'), ('seeds', 'tahini'), ('seeds', 'mustard_seeds'), ('sea food', 'salmon'), ('sea food', 'prawns'),
    ('spices', 'spices'), ('spices', 'cinnamon'), ('spices', 'black_pepper'), ('spices', 'chilli'), ('spices', 'mustard_seeds'),
    ('garam masala', 'cinnamon'), ('garam masala', 'black_pepper'), ('herbs', 'herbs'), ('herbs', 'coriander_leaves'),
    ('herbs', 'curry_leaves'), ('squash', 'pumpkin'), ('squash', 'courgette'), ('meat', 'chicken'), ('pepper', 'black_pepper'),
    ('pepper', 'bell_pepper'), ('pepper', 'chilli'),
]


class FoodLibraryTests(SimpleTestCase):
    def test_every_meal_is_complete_and_made_of_known_ingredients(self):
        self.assertEqual(len(MEALS), len(ALL_MEALS), 'every key is used once')
        for meal in ALL_MEALS:
            with self.subTest(meal=meal.key):
                self.assertTrue(meal.ingredients)
                self.assertEqual(set(meal.ingredients) - set(INGREDIENTS), set())
                self.assertEqual(len(set(meal.ingredients)), len(meal.ingredients), 'nothing is listed twice')
                self.assertTrue(meal.kinds and meal.kinds <= {'breakfast', 'main', 'snack'})
                self.assertLessEqual(meal.flags, {'protein', 'veg', 'energy', 'salty', 'sweet', 'rich'})
                self.assertIn(meal.cost, (1, 2, 3))
                self.assertLessEqual(len(meal.title), MealEntry.MAX_TITLE)

    def test_a_food_named_in_the_title_is_in_the_ingredients(self):
        checked = 0
        for meal in ALL_MEALS:
            for groups in find_foods(meal.title)[0]:
                with self.subTest(meal=meal.title, food=sorted(groups)):
                    self.assertTrue(groups & meal.contains)
                    checked += 1
        self.assertGreater(checked, 150, 'the titles were understood, so this checked something')

    def test_an_allergy_written_as_an_ingredients_own_name_leaves_it_out(self):
        for key, ingredient in INGREDIENTS.items():
            with self.subTest(ingredient=key):
                self.assertIn(ingredient.groups[0], groups_for(ingredient.name.split('(')[0]))

    def test_allergies_the_way_people_write_them_leave_the_right_foods_out(self):
        for label, ingredient in ALLERGIES:
            with self.subTest(allergy=label, food=ingredient):
                limits = NutritionLimits(strict=groups_for(label))
                self.assertTrue(limits.strict, 'understood')
                served = [m.key for m in ALL_MEALS if ingredient in m.ingredients and limits.allows(m)]
                self.assertEqual(served, [])

    def test_an_allergy_also_leaves_out_what_often_carries_traces(self):
        nuts = NutritionLimits(strict=groups_for('tree nuts'))
        self.assertFalse(nuts.allows(MEALS['peanut_toast']), 'nut butters share equipment')
        self.assertFalse(nuts.allows(MEALS['lentil_soup_bread']), 'packaged bread')
        self.assertTrue(NutritionLimits(avoid=groups_for('tree nuts')).allows(MEALS['lentil_soup_bread']),
                        'an intolerance leaves out the food, not its traces')

    def test_what_is_not_fully_understood_is_reported_as_not_understood(self):
        for label in ('penicillin', 'xanthan gum', 'oily food', 'peanuts and glorp', '', '12', 'all food',
                      '\u092e\u0942\u0902\u0917\u092b\u0932\u0940'):
            with self.subTest(label=label):
                self.assertEqual(groups_for(label), frozenset())

    def test_foods_no_meal_uses_are_still_understood(self):
        for label in ('kiwi', 'pineapple', 'celery', 'lupin', 'jackfruit', 'pork', 'alcohol'):
            with self.subTest(label=label):
                groups = groups_for(label)
                self.assertTrue(groups)
                self.assertFalse(any(groups & meal.contains for meal in ALL_MEALS))

    def test_likes_and_dislikes_are_read_literally(self):
        cases = [
            ('milk', 'banana_oats', True), ('milk', 'palak_paneer_roti', False), ('paneer', 'palak_paneer_roti', True),
            ('paneer', 'curd_rice', False), ('fish', 'salmon_rice', True), ('fish', 'tuna_bean_salad', True),
            ('dal', 'khichdi', True), ('beans', 'rajma_rice', True), ('beans', 'dal_rice_spinach', False),
            ('Fresh spinach', 'dal_rice_spinach', True), ('mushrooms', 'mushroom_pea_rice', True), ('snails', 'curd_rice', False),
            ('lentils', 'khichdi', True), ('dry fruits', 'nuts_raisins', True), ('dry fruits', 'fruit_salad', False),
            ('olives', 'khichdi', False), ('seeds', 'khichdi', False),
        ]
        for label, meal, expected in cases:
            with self.subTest(food=label, meal=meal):
                self.assertEqual(MEALS[meal].has(label), expected)

    def test_there_is_enough_to_choose_from_for_every_diet_and_every_common_allergy(self):
        common = ('milk', 'egg', 'peanuts', 'tree nuts', 'gluten', 'soy', 'fish', 'shellfish', 'sesame')
        for diet, avoids in rules.DIET_AVOIDS.items():
            for allergy in (None, *common):
                limits = NutritionLimits(avoid=avoids, strict=groups_for(allergy) if allergy else frozenset())
                count = {
                    kind: sum(kind in m.kinds and limits.allows(m) for m in ALL_MEALS)
                    for kind in ('breakfast', 'main', 'snack')
                }
                with self.subTest(diet=diet, allergy=allergy, count=count):
                    self.assertGreaterEqual(count['breakfast'], 5)
                    self.assertGreaterEqual(count['main'], 10)
                    self.assertGreaterEqual(count['snack'], 5)


class ActivityLibraryTests(SimpleTestCase):
    def test_every_item_is_well_formed_and_reachable(self):
        self.assertEqual(len(ITEMS), len(ALL_SESSIONS) + len(ALL_MOVES), 'every key is used once')
        # A typo in a place or a piece of equipment would make an item impossible to suggest.
        places = set(options('environment.locations'))
        equipment = set(options('environment.equipment'))
        for item in ITEMS.values():
            with self.subTest(item=item.key):
                self.assertLessEqual(item.loads, set(rules.AREA_NAMES))
                self.assertIn(item.effort, ActivityEntry.Effort.values)
                self.assertIn(item.skill, range(4))
        for session in ALL_SESSIONS:
            with self.subTest(session=session.key):
                self.assertIn(session.activity, ActivityEntry.Activity.values)
                self.assertIn(session.kind, ('cardio', 'mobility'))
                self.assertLessEqual(session.where, places | equipment)
                self.assertTrue(session.how)
        for move in ALL_MOVES:
            with self.subTest(move=move.key):
                self.assertIn(move.pattern, ('squat', 'hinge', 'push', 'pull', 'core', 'arms', 'legs'))
                self.assertIn(move.dose, ('reps', 'each', 'hold'))
                for choice in move.equipment:
                    self.assertLessEqual(choice, equipment | {'gym'})

    def test_the_tags_match_what_the_words_say(self):
        for item in ITEMS.values():
            text = f'{item.name} {getattr(item, "how", "")}'.lower()
            with self.subTest(item=item.key):
                if any(re.search(rf'\b{word}', text) for word in ('run', 'jog', 'jump', 'high knees')):
                    self.assertTrue(item.impact)
                if any(word in text for word in ('barbell', 'kettlebell', 'deadlift', 'leg press')):
                    self.assertTrue(item.heavy)
                if any(word in text for word in ('squat', 'lunge', 'step-up', 'ride', 'pedal', 'walk')):
                    self.assertLessEqual({'hip', 'knee', 'ankle_or_foot'}, item.loads)
                if 'push-up' in text or 'plank' in text or 'arm' in text.split():
                    self.assertIn('shoulder', item.loads)
                if 'punch' in text:
                    self.assertLessEqual({'shoulder', 'elbow'}, item.loads)
                if any(word in text for word in ('on the spot', 'leg swings', 'step-up', 'side steps', 'calf raise')):
                    self.assertTrue(item.balance)
                if any(word in text for word in ('plank', 'push-up', 'pull-up', 'wall sit')) and not any(
                        easier in text for easier in ('knees', 'wall push-up', 'table')):
                    self.assertTrue(item.heavy, 'a lot of your own weight')
                if 'sturdy chair' in text or 'seated' in item.name.lower() and 'cable' not in item.name.lower():
                    self.assertTrue(item.seated)

    def test_what_an_exercise_is_done_with_and_how_is_tagged(self):
        in_the_hands = {'dumbbells', 'kettlebells', 'barbell_and_plates', 'pull_up_bar'}
        for move in ALL_MOVES:
            needs = set().union(*move.equipment)
            with self.subTest(move=move.key):
                if needs & in_the_hands or needs and move.pattern in ('push', 'pull', 'arms'):
                    self.assertIn('wrist_or_hand', move.loads, 'it has to be held')
                if move.pattern == 'squat':
                    self.assertLessEqual({'hip', 'knee', 'ankle_or_foot'}, move.loads)
                if move.pattern in ('push', 'pull'):
                    self.assertIn('shoulder', move.loads)
                if move.pattern == 'core' and not move.fallback:
                    self.assertIn('lower_back', move.loads)

    def test_efforts_mean_the_same_as_in_the_model(self):
        effort = ActivityEntry.Effort
        self.assertEqual(
            (activity_library.GENTLE, activity_library.MODERATE, activity_library.HARD),
            (effort.GENTLE, effort.MODERATE, effort.HARD),
        )


class QuestionnaireParityTests(SimpleTestCase):
    """A new option in the questionnaire has to be given a meaning here, not fall through."""

    def test_the_entry_choices_cover_the_questionnaire(self):
        self.assertEqual(set(ActivityEntry.Activity.values) - {'other'}, set(options('activity.preferred_activities')))
        self.assertEqual(set(KIND_OF), set(options('activity.preferred_activities')))
        self.assertEqual(MealEntry.Slot.values, options('food.meal_slots'))
        self.assertEqual(list(SLOTS), options('food.meal_slots'))
        self.assertEqual(set(ActivityEntry.Time.values), set(options('schedule.preferred_times')) - {'flexible'})

    def test_every_answer_about_health_has_a_rule(self):
        self.assertEqual(set(rules.CONDITION_CARE), set(options('health.conditions')))
        self.assertEqual(set(rules.MEDICINE_CARE), set(options('health.medication_categories')))
        self.assertEqual(
            set(rules.ADVICE_CARE) | {'supervised_only', 'other_restriction'},
            set(options('health.clinician_activity_advice')),
        )
        self.assertEqual(
            set(rules.MOBILITY_AREAS) | rules.SEATED | {'balance_difficulty'},
            set(options('activity.mobility_limitations')),
        )
        areas = {value for value, _ in get_catalog().field('health.injuries').type.areas}
        self.assertEqual(set(rules.AREA_NAMES) | {'other'}, areas)
        self.assertEqual(set(rules.DIET_AVOIDS) | {'other'}, set(options('food.dietary_pattern')))
        self.assertLessEqual(
            set(rules.DIET_ADVICE_AVOIDS) | rules.DIET_ADVICE_WELCOMES, set(options('health.clinician_dietary_advice')),
        )
        self.assertLessEqual(
            set(rules.CULTURE_AVOIDS) | {'fasting_days', 'other'}, set(options('food.cultural_preferences')),
        )
