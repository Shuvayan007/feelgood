import json
from dataclasses import replace

from django.test import SimpleTestCase

from onboarding.catalog import CATALOGS, CURRENT_VERSION, get_catalog
from onboarding.catalog.schema import ELIGIBILITY_FIELD, Catalog, Field, Requirement, Section, Sensitivity
from onboarding.catalog.types import Boolean, Choice, MultiChoice, Text
from onboarding.errors import UnknownField, UnknownSection

# Pin of the data-affecting definition of questionnaire v1. If this test fails you
# changed a released version: add a catalog v2 instead (docs/profile-contract.md).
V1_FINGERPRINT = 'd5c9f6ec58ab9cd7541bce09171e11dc299e4782d75a73305eb344c2943bfed6'

SECTION_ORDER = [
    'about_you', 'goals', 'schedule_environment', 'activity', 'food', 'health_safety',
    'habits_barriers',
]


def small_catalog(*extra_fields, sections=None, **overrides):
    sections = sections or (Section('a', 'A', 'a'),)
    base = [
        Field(ELIGIBILITY_FIELD, sections[0].id, Boolean(), 'Adult?', Requirement.REQUIRED),
        Field('x.thing', sections[0].id, Text(max_length=10), 'Thing?', Requirement.OPTIONAL),
    ]
    return Catalog(
        version=overrides.pop('version', 1),
        sections=sections,
        fields=tuple(base) + tuple(extra_fields),
        safety_topics=overrides.pop('safety_topics', {'t': 'topic'}),
    )


class ReleasedCatalogTests(SimpleTestCase):
    def setUp(self):
        self.catalog = get_catalog(1)

    def test_v1_is_current_and_registered(self):
        self.assertEqual(CURRENT_VERSION, 1)
        self.assertIs(get_catalog(), CATALOGS[1])

    def test_released_definition_is_frozen(self):
        self.assertEqual(self.catalog.fingerprint(), V1_FINGERPRINT)

    def test_wording_changes_do_not_alter_the_fingerprint(self):
        edited = tuple(
            replace(f, question='Reworded?', why='Reworded.') for f in self.catalog.fields
        )
        copy = Catalog(1, self.catalog.sections, edited, self.catalog.safety_topics)
        self.assertEqual(copy.fingerprint(), V1_FINGERPRINT)

    def test_data_affecting_changes_do_alter_the_fingerprint(self):
        edited = tuple(
            replace(f, refresh_after_days=1) if f.id == 'body.weight_kg' else f
            for f in self.catalog.fields
        )
        copy = Catalog(1, self.catalog.sections, edited, self.catalog.safety_topics)
        self.assertNotEqual(copy.fingerprint(), V1_FINGERPRINT)

    def test_sections_follow_the_planned_order(self):
        self.assertEqual([s.id for s in self.catalog.sections], SECTION_ORDER)
        positions = [SECTION_ORDER.index(f.section) for f in self.catalog.fields]
        self.assertEqual(positions, sorted(positions))

    def test_every_planned_category_is_covered(self):
        expected = {
            'about_you': {
                'eligibility.adult_confirmed', 'communication.preferred_name',
                'communication.timezone', 'communication.language', 'communication.style',
            },
            'goals': {
                'goals.focus_areas', 'goals.desired_outcome', 'goals.motivation',
                'goals.target_horizon', 'goals.approach_preferences', 'goals.linked_goal_ids',
            },
            'schedule_environment': {
                'schedule.weekly_availability', 'schedule.wake_time', 'schedule.bedtime',
                'environment.equipment', 'environment.locations', 'environment.practical_constraints',
            },
            'activity': {
                'activity.current_level', 'activity.training_history',
                'activity.preferred_activities', 'activity.disliked_activities',
                'activity.mobility_limitations', 'activity.rest_days_per_week', 'activity.recovery',
            },
            'food': {
                'food.dietary_pattern', 'food.liked_foods', 'food.disliked_foods', 'food.allergies',
                'food.intolerances', 'food.cultural_preferences', 'food.meal_slots',
                'food.cooking_resources', 'food.access', 'food.budget',
            },
            'health_safety': {
                'health.injuries', 'health.conditions', 'health.medication_categories',
                'health.clinician_activity_advice', 'health.clinician_dietary_advice',
                'health.pregnancy_considerations', 'body.height_cm', 'body.weight_kg',
            },
            'habits_barriers': {
                'habits.sleep_quality', 'habits.stress_level', 'habits.support',
                'habits.current_routines', 'habits.barriers', 'habits.readiness',
            },
        }
        for section, ids in expected.items():
            actual = {f.id for f in self.catalog.fields_in(section)}
            self.assertTrue(ids <= actual, f'{section} is missing {ids - actual}')

    def test_only_eligibility_and_the_minimum_profile_are_required(self):
        self.assertEqual(
            {f.id for f in self.catalog.required_fields},
            {
                'eligibility.adult_confirmed', 'communication.timezone', 'goals.focus_areas',
                'schedule.weekly_availability', 'activity.current_level', 'food.dietary_pattern',
            },
        )

    def test_sensitive_questions_are_never_required_and_can_be_skipped_or_declined(self):
        sensitive = [f for f in self.catalog.fields if f.is_sensitive]
        self.assertTrue(sensitive)
        for f in sensitive:
            self.assertFalse(f.is_required, f.id)
            self.assertTrue(f.can_skip and f.can_decline and f.can_clear, f.id)

    def test_every_health_section_question_is_sensitive(self):
        for f in self.catalog.fields_in('health_safety'):
            self.assertTrue(f.is_sensitive, f.id)

    def test_only_these_questions_are_volunteered_and_never_asked_unconditionally(self):
        self.assertEqual(
            {f.id for f in self.catalog.fields if f.requirement is Requirement.VOLUNTEERED},
            {'activity.mobility_limitations', 'health.pregnancy_considerations',
             'goals.linked_goal_ids'},
        )

    def test_measurements_are_optional_with_units_and_bounds(self):
        for field_id, unit in (('body.height_cm', 'cm'), ('body.weight_kg', 'kg')):
            f = self.catalog.field(field_id)
            self.assertIs(f.requirement, Requirement.OPTIONAL)
            self.assertEqual(f.unit, unit)
            self.assertIn('minimum', f.type.spec())
            self.assertIn('maximum', f.type.spec())

    def test_goals_are_referenced_not_duplicated(self):
        self.assertEqual(self.catalog.field('goals.linked_goal_ids').type.spec()['references'], 'goals.Goal')

    def test_legacy_columns_map_to_exactly_one_question_each(self):
        mapping = {f.projection: f.id for f in self.catalog.fields if f.projection}
        self.assertEqual(mapping, {
            'display_name': 'communication.preferred_name',
            'timezone': 'communication.timezone',
            'age_range': 'body.age_range',
            'schedule_type': 'schedule.work_pattern',
            'available_hours_per_week': 'schedule.weekly_hours_budget',
        })

    def test_safety_topics_cover_the_plan_categories(self):
        topics = {f.safety_topic for f in self.catalog.fields if f.safety_topic}
        self.assertEqual(topics, set(self.catalog.safety_topics))
        for field_id in ('food.allergies', 'health.injuries', 'health.conditions',
                         'health.clinician_activity_advice', 'health.clinician_dietary_advice'):
            self.assertIsNotNone(self.catalog.field(field_id).safety_topic, field_id)

    def test_describe_is_json_serialisable_and_lists_every_field(self):
        described = self.catalog.describe()
        json.dumps(described)
        ids = [f['id'] for s in described['sections'] for f in s['fields']]
        self.assertEqual(ids, [f.id for f in self.catalog.fields])
        self.assertEqual(described['fingerprint'], V1_FINGERPRINT)

    def test_lookup_helpers(self):
        self.assertEqual(self.catalog.field('food.budget').section, 'food')
        self.assertEqual(self.catalog.section('goals').title, 'Goals and motivation')
        with self.assertRaises(UnknownField):
            self.catalog.field('nope.nope')
        with self.assertRaises(UnknownSection):
            self.catalog.section('nope')
        with self.assertRaises(KeyError):
            get_catalog(99)


class CatalogSelfCheckTests(SimpleTestCase):
    def assertRejected(self, **kwargs):
        with self.assertRaises(ValueError):
            small_catalog(*kwargs.pop('extra', ()), **kwargs)

    def test_a_valid_small_catalog_builds(self):
        self.assertEqual(len(small_catalog().fields), 2)

    def test_duplicate_field_ids_are_rejected(self):
        self.assertRejected(extra=[Field('x.thing', 'a', Boolean(), 'Dup?', Requirement.OPTIONAL)])

    def test_malformed_field_ids_are_rejected(self):
        self.assertRejected(extra=[Field('Bad Id', 'a', Boolean(), '?', Requirement.OPTIONAL)])

    def test_unknown_section_is_rejected(self):
        self.assertRejected(extra=[Field('x.other', 'zzz', Boolean(), '?', Requirement.OPTIONAL)])

    def test_required_sensitive_question_is_rejected(self):
        self.assertRejected(extra=[
            Field('x.secret', 'a', Boolean(), '?', Requirement.REQUIRED, Sensitivity.SENSITIVE),
        ])

    def test_unknown_safety_topic_is_rejected(self):
        self.assertRejected(extra=[
            Field('x.other', 'a', Boolean(), '?', Requirement.OPTIONAL, safety_topic='missing'),
        ])

    def test_unknown_projection_is_rejected(self):
        self.assertRejected(extra=[
            Field('x.other', 'a', Boolean(), '?', Requirement.OPTIONAL, projection='password'),
        ])

    def test_two_questions_cannot_mirror_the_same_legacy_column(self):
        self.assertRejected(extra=[
            Field('x.a', 'a', Text(max_length=5), '?', Requirement.OPTIONAL, projection='display_name'),
            Field('x.b', 'a', Text(max_length=5), '?', Requirement.OPTIONAL, projection='display_name'),
        ])

    def test_relations_must_be_declared_on_both_fields(self):
        options = {'a': 'A', 'b': 'B'}
        self.assertRejected(extra=[
            Field('x.a', 'a', MultiChoice(options), '?', Requirement.OPTIONAL, disjoint_with=('x.b',)),
            Field('x.b', 'a', MultiChoice(options), '?', Requirement.OPTIONAL),
        ])

    def test_relations_must_point_at_existing_fields(self):
        self.assertRejected(extra=[
            Field('x.a', 'a', Boolean(), '?', Requirement.OPTIONAL, differs_from=('x.ghost',)),
        ])

    def test_a_section_with_only_volunteered_questions_is_rejected(self):
        sections = (Section('a', 'A', 'a'), Section('b', 'B', 'b'))
        self.assertRejected(
            sections=sections,
            extra=[Field('y.only', 'b', Boolean(), '?', Requirement.VOLUNTEERED)],
        )

    def test_fields_must_be_listed_in_section_order(self):
        sections = (Section('a', 'A', 'a'), Section('b', 'B', 'b'))
        with self.assertRaises(ValueError):
            Catalog(1, sections, (
                Field(ELIGIBILITY_FIELD, 'a', Boolean(), '?', Requirement.REQUIRED),
                Field('y.one', 'b', Boolean(), '?', Requirement.OPTIONAL),
                Field('x.two', 'a', Boolean(), '?', Requirement.OPTIONAL),
            ), {})

    def test_eligibility_question_must_exist_and_be_required(self):
        with self.assertRaises(ValueError):
            Catalog(1, (Section('a', 'A', 'a'),), (
                Field('x.thing', 'a', Boolean(), '?', Requirement.OPTIONAL),
            ), {})
        with self.assertRaises(ValueError):
            Catalog(1, (Section('a', 'A', 'a'),), (
                Field(ELIGIBILITY_FIELD, 'a', Boolean(), '?', Requirement.OPTIONAL),
            ), {})

    def test_a_field_cannot_claim_to_be_newer_than_its_catalog(self):
        self.assertRejected(extra=[
            Field('x.new', 'a', Boolean(), '?', Requirement.OPTIONAL, compatible_since=2),
        ])

    def test_choice_none_option_must_exist(self):
        with self.assertRaises(ValueError):
            Choice({'a': 'A'}, none_choice='b')
