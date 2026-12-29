"""What people told us about their health, and what may then be suggested."""
from django.test import SimpleTestCase

from wellness.suggest.activity_library import GENTLE, HARD, ITEMS, MODERATE
from wellness.suggest.food_library import MEALS
from wellness.suggest.rules import FINISH_ONBOARDING, activity_limits, nutrition_limits

from .helpers import facts, options


def activity(answers=None, **kwargs):
    return activity_limits(facts(answers, **kwargs))


def nutrition(answers=None, **kwargs):
    return nutrition_limits(facts(answers, **kwargs))


def said(limits) -> str:
    return ' '.join([*limits.notes, *(stop.text for stop in limits.stops)])


class ActivityRulesTests(SimpleTestCase):
    def allowed(self, limits, *keys):
        return [key for key in keys if limits.allows(ITEMS[key])]

    def test_with_nothing_to_report_nothing_is_ruled_out(self):
        limits = activity()
        self.assertEqual((limits.stops, limits.notes, limits.unknown), ((), (), ()))
        self.assertTrue(all(limits.allows(item) for item in ITEMS.values()))

    def test_nothing_is_suggested_before_onboarding_is_finished(self):
        for limits in (activity(ready=False), nutrition(ready=False)):
            self.assertEqual([stop.fix for stop in limits.stops], [FINISH_ONBOARDING])

    def test_not_knowing_is_never_taken_as_nothing_to_report(self):
        for question in ('health.injuries', 'health.conditions', 'health.medication_categories',
                         'health.clinician_activity_advice'):
            for how, limits in (
                ('not answered', activity({question: None})), ('out of date', activity(stale=[question])),
            ):
                with self.subTest(question=question, how=how):
                    self.assertEqual([u.field_id for u in limits.unknown], [question])
                    self.assertEqual(limits.effort, MODERATE)
                    self.assertEqual(self.allowed(limits, 'easy_run', 'goblet_squat', 'team_sport', 'brisk_walk'), ['brisk_walk'])

    def test_a_current_injury_rules_out_everything_that_loads_the_area(self):
        for status in ('current', 'recovering', 'recurring'):
            with self.subTest(status=status):
                limits = activity({'health.injuries': [{'area': 'knee', 'status': status}]})
                self.assertFalse([k for k, item in ITEMS.items() if 'knee' in item.loads and limits.allows(item)])
                self.assertTrue(limits.allows(ITEMS['wall_push_up']), 'other areas are not affected')
                self.assertIn('knees', said(limits))

    def test_a_past_injury_keeps_impact_and_heavy_weights_off_the_area(self):
        limits = activity({'health.injuries': [{'area': 'knee', 'status': 'past'}]})
        self.assertEqual(
            self.allowed(limits, 'easy_run', 'goblet_squat', 'easy_walk', 'bodyweight_squat', 'floor_press'),
            ['easy_walk', 'bodyweight_squat', 'floor_press'],
        )

    def test_an_out_of_date_injury_still_counts_and_is_asked_about(self):
        limits = activity({'health.injuries': [{'area': 'shoulder', 'status': 'current'}]}, stale=['health.injuries'])
        self.assertFalse(limits.allows(ITEMS['wall_push_up']))
        self.assertEqual([u.field_id for u in limits.unknown], ['health.injuries'])

    def test_an_injury_we_cannot_place_means_gentle_only(self):
        limits = activity({'health.injuries': [{'area': 'other', 'status': 'current'}]})
        self.assertEqual((limits.effort, limits.impact, limits.heavy), (GENTLE, False, False))

    def test_pain_mentioned_without_saying_where_is_treated_as_an_unknown_injury(self):
        limits = activity({'habits.barriers': ['pain_or_injury']})
        self.assertEqual([u.field_id for u in limits.unknown], ['health.injuries'])
        self.assertFalse(limits.impact)
        located = activity({
            'habits.barriers': ['pain_or_injury'], 'health.injuries': [{'area': 'elbow', 'status': 'current'}],
        })
        self.assertEqual(located.unknown, ())

    def test_movement_limitations(self):
        limits = activity({'activity.mobility_limitations': ['limited_back_mobility']})
        self.assertEqual(self.allowed(limits, 'glute_bridge', 'lat_pulldown', 'easy_walk'), ['easy_walk'])
        for choice in ('uses_mobility_aid', 'prefers_seated_exercise'):
            limits = activity({'activity.mobility_limitations': [choice]})
            self.assertTrue(all(item.seated for item in ITEMS.values() if limits.allows(item)))
        limits = activity({'activity.mobility_limitations': ['balance_difficulty']})
        self.assertEqual(self.allowed(limits, 'step_up', 'gentle_yoga', 'chair_stand'), ['chair_stand'])

    def test_the_conditions_and_medicines_that_matter_most(self):
        cases = [
            ('health.conditions', 'heart_or_circulatory', GENTLE, False), ('health.medication_categories', 'heart', GENTLE, False),
            ('health.conditions', 'other', GENTLE, False), ('health.conditions', 'high_blood_pressure', MODERATE, False),
            ('health.medication_categories', 'blood_pressure', MODERATE, False),
            ('health.conditions', 'breathing_or_asthma', MODERATE, True), ('health.conditions', 'digestive', HARD, True),
        ]
        for question, answer, effort, heavy in cases:
            with self.subTest(answer=answer):
                limits = activity({question: [answer]})
                self.assertEqual((limits.effort, limits.heavy), (effort, heavy))
        thinners = activity({'health.medication_categories': ['blood_thinners']})
        self.assertEqual(self.allowed(thinners, 'martial_arts', 'bike_ride', 'steady_bike'), ['steady_bike'], 'blows and falls')
        self.assertIn('bike rides', said(thinners))

    def test_the_strictest_of_several_answers_wins(self):
        limits = activity({
            'health.conditions': ['digestive', 'breathing_or_asthma'], 'health.medication_categories': ['heart'],
            'health.clinician_activity_advice': ['avoid_high_impact'],
        })
        self.assertEqual((limits.effort, limits.impact, limits.heavy), (GENTLE, False, False))

    def test_a_clinicians_advice_is_the_limit(self):
        limits = activity({'health.clinician_activity_advice': ['avoid_high_impact']})
        self.assertEqual(self.allowed(limits, 'easy_run', 'back_squat'), ['back_squat'])
        limits = activity({'health.clinician_activity_advice': ['avoid_heavy_lifting']})
        self.assertEqual(self.allowed(limits, 'easy_run', 'back_squat', 'pull_up', 'plank', 'knee_plank'), ['easy_run', 'knee_plank'])
        for advice in ('low_intensity_only', 'heart_rate_limit'):
            self.assertEqual(activity({'health.clinician_activity_advice': [advice]}).effort, GENTLE)
        self.assertTrue(activity({'health.clinician_activity_advice': ['avoid_heat']}).cool)

    def test_advice_we_cannot_check_a_plan_against_stops_suggestions(self):
        for advice in ('supervised_only', 'other_restriction', 'something_added_later'):
            with self.subTest(advice=advice):
                self.assertTrue(activity({'health.clinician_activity_advice': [advice]}).stops)

    def test_pregnancy_and_after_a_birth_are_left_to_professionals(self):
        for answer in options('health.pregnancy_considerations'):
            expected = answer != 'not_applicable'
            with self.subTest(answer=answer):
                self.assertEqual(bool(activity({'health.pregnancy_considerations': answer}).stops), expected)
                self.assertEqual(bool(nutrition({'health.pregnancy_considerations': answer}).stops), expected)

    def test_answers_this_code_has_never_seen_get_the_careful_treatment(self):
        for question in ('health.conditions', 'health.medication_categories', 'activity.mobility_limitations'):
            with self.subTest(question=question):
                self.assertEqual(activity({question: ['something_added_later']}).effort, GENTLE)

    def test_a_condition_is_never_named_on_the_page(self):
        for condition in options('health.conditions'):
            text = said(activity({'health.conditions': [condition]})) + said(nutrition({'health.conditions': [condition]}))
            for word in ('heart', 'diabetes', 'kidney', 'eating', 'asthma', 'thyroid', 'blood'):
                self.assertNotIn(word, text.lower().replace('looking after', ''), condition)


class NutritionRulesTests(SimpleTestCase):
    def test_food_allergies_have_to_be_known_first(self):
        for how, limits in (
            ('not answered', nutrition({'food.allergies': None})), ('out of date', nutrition(stale=['food.allergies'])),
            ('out of date with some listed', nutrition({'food.allergies': ['peanuts']}, stale=['food.allergies'])),
        ):
            with self.subTest(how=how):
                self.assertEqual([stop.fix for stop in limits.stops], ['food.allergies'])

    def test_an_allergy_we_do_not_understand_stops_suggestions_and_says_which(self):
        limits = nutrition({'food.allergies': ['peanuts', 'xyzzy gum']})
        self.assertEqual([stop.fix for stop in limits.stops], ['food.allergies'])
        self.assertIn('xyzzy gum', limits.stops[0].text)
        self.assertNotIn('peanuts', limits.stops[0].text)

    def test_an_intolerance_we_do_not_understand_is_pointed_out(self):
        limits = nutrition({'food.intolerances': ['oily food', 'milk']})
        self.assertEqual(limits.stops, ())
        self.assertIn('oily food', said(limits))
        self.assertFalse(limits.allows(MEALS['curd_rice']))

    def test_allergies_leave_out_traces_and_intolerances_do_not(self):
        bread = MEALS['lentil_soup_bread']
        self.assertFalse(nutrition({'food.allergies': ['sesame']}).allows(bread))
        self.assertTrue(nutrition({'food.intolerances': ['sesame'], 'food.dietary_pattern': 'vegan'}).allows(bread))

    def test_advice_we_can_check_is_applied_strictly(self):
        limits = nutrition({'health.clinician_dietary_advice': ['gluten_free', 'high_protein']})
        self.assertEqual(limits.stops, ())
        self.assertFalse(limits.allows(MEALS['chana_roti']))
        self.assertFalse(limits.allows(MEALS['savoury_oats']), 'oats often carry traces of wheat')
        self.assertTrue(limits.allows(MEALS['khichdi']))
        self.assertFalse(nutrition({'health.clinician_dietary_advice': ['dairy_free']}).allows(MEALS['curd_rice']))

    def test_advice_we_cannot_check_stops_suggestions(self):
        for advice in set(options('health.clinician_dietary_advice')) - {'gluten_free', 'dairy_free', 'high_protein'}:
            with self.subTest(advice=advice):
                self.assertTrue(nutrition({'health.clinician_dietary_advice': [advice]}).stops)

    def test_when_food_is_part_of_the_treatment_meals_are_left_to_professionals(self):
        for question, answer in (
            ('health.conditions', 'diabetes_or_blood_sugar'), ('health.conditions', 'kidney'),
            ('health.conditions', 'disordered_eating_history'), ('health.medication_categories', 'diabetes_or_insulin'),
            ('health.medication_categories', 'blood_thinners'),
        ):
            with self.subTest(answer=answer):
                self.assertTrue(nutrition({question: [answer]}).stops)

    def test_other_conditions_and_unknowns_keep_meals_plain(self):
        salty, everyday = MEALS['tofu_stir_fry'], MEALS['khichdi']
        self.assertTrue(nutrition().allows(salty))
        for how, limits in (
            ('blood pressure', nutrition({'health.conditions': ['high_blood_pressure']})),
            ('something else', nutrition({'health.conditions': ['other']})),
            ('conditions unknown', nutrition({'health.conditions': None})),
            ('intolerances unknown', nutrition({'food.intolerances': None})),
        ):
            with self.subTest(how=how):
                self.assertEqual((limits.allows(salty), limits.allows(everyday)), (False, True))
        self.assertTrue(nutrition({'health.conditions': ['bone_or_joint']}).allows(salty))

    def test_ways_of_eating(self):
        meals = ('khichdi', 'curd_rice', 'egg_curry_rice', 'salmon_rice', 'chicken_soup')
        expected = {'vegan': 1, 'other': 1, 'vegetarian': 2, 'eggetarian': 3, 'omnivore': 5, 'flexitarian': 5}
        for pattern, count in expected.items():
            with self.subTest(pattern=pattern):
                limits = nutrition({'food.dietary_pattern': pattern})
                self.assertEqual([m for m in meals if limits.allows(MEALS[m])], list(meals[:count]))
        limits = nutrition({'food.dietary_pattern': 'pescatarian'})
        self.assertEqual([m for m in meals if limits.allows(MEALS[m])], list(meals[:4]))

    def test_food_customs(self):
        def limits(*customs):
            return nutrition({'food.dietary_pattern': 'omnivore', 'food.cultural_preferences': list(customs)})

        self.assertFalse(limits('no_onion_or_garlic').allows(MEALS['dal_rice_spinach']))
        self.assertTrue(limits('no_onion_or_garlic').allows(MEALS['khichdi']))
        self.assertFalse(limits('kosher').allows(MEALS['chicken_wrap']), 'meat with dairy')
        self.assertTrue(limits('kosher').allows(MEALS['chicken_soup']))
        self.assertFalse(limits('kosher').allows(MEALS['prawn_noodles']))
        self.assertIn('halal meat', said(limits('halal')))
        self.assertNotIn('halal meat', said(nutrition({'food.cultural_preferences': ['halal']})), 'a vegetarian needs no such note')
