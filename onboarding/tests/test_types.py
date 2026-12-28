from decimal import Decimal

from django.test import SimpleTestCase

from onboarding.catalog.types import (
    DAYS, Boolean, Choice, CleanContext, GoalRefs, InjuryList, Integer, LanguageTag, MultiChoice,
    Number, TagList, Text, TimeOfDay, Timezone, ValueInvalid, WeeklyAvailability,
)

SENTINEL = 'S3CR3T-sentinel-value'


class TypeTestCase(SimpleTestCase):
    def assertInvalid(self, value_type, raw, reason=None, **kwargs):
        with self.assertRaises(ValueInvalid) as caught:
            value_type.clean(raw, **kwargs)
        if reason:
            self.assertEqual(caught.exception.reason, reason)
        return caught.exception


class BooleanTests(TypeTestCase):
    def test_accepts_only_real_booleans(self):
        self.assertIs(Boolean().clean(True), True)
        self.assertIs(Boolean().clean(False), False)
        for raw in ('true', 1, 0, None, 'yes'):
            self.assertInvalid(Boolean(), raw, 'type')


class IntegerTests(TypeTestCase):
    def setUp(self):
        self.type = Integer(minimum=0, maximum=7, unit='days_per_week')

    def test_accepts_whole_numbers_in_range(self):
        self.assertEqual(self.type.clean(0), 0)
        self.assertEqual(self.type.clean(7), 7)
        self.assertEqual(self.type.clean(3.0), 3)
        self.assertEqual(self.type.clean(Decimal('4')), 4)

    def test_rejects_out_of_range_fractions_booleans_and_non_numbers(self):
        self.assertInvalid(self.type, -1, 'range')
        self.assertInvalid(self.type, 8, 'range')
        for raw in (2.5, True, '3', None, float('nan'), float('inf')):
            self.assertInvalid(self.type, raw, 'type')

    def test_unit_must_match_when_given(self):
        self.assertEqual(self.type.clean(3, unit='days_per_week'), 3)
        self.assertInvalid(self.type, 3, 'unit', unit='hours')


class NumberTests(TypeTestCase):
    def setUp(self):
        self.height = Number(minimum=100, maximum=250, unit='cm', input_units={'m': 100.0, 'in': 2.54})
        self.weight = Number(minimum=25, maximum=400, unit='kg', input_units={'lb': 0.45359237})

    def test_canonical_unit_is_the_default(self):
        self.assertEqual(self.height.clean(172.5), 172.5)
        self.assertEqual(self.height.clean(172.5, unit='cm'), 172.5)

    def test_other_units_are_converted_and_rounded(self):
        self.assertEqual(self.height.clean(1.8, unit='m'), 180.0)
        self.assertEqual(self.height.clean(70, unit='in'), 177.8)
        self.assertEqual(self.weight.clean(180, unit='lb'), 81.6)

    def test_bounds_apply_after_conversion(self):
        self.assertInvalid(self.height, 99.9, 'range')
        self.assertInvalid(self.height, 251, 'range')
        self.assertInvalid(self.height, 30, 'range', unit='in')  # 76 cm
        self.assertInvalid(self.weight, 24.9, 'range')
        self.assertEqual(self.weight.clean(25), 25)

    def test_range_message_states_the_unit(self):
        error = self.assertInvalid(self.weight, 10)
        self.assertIn('kg', error.message)
        self.assertIn('25', error.message)

    def test_unknown_unit_lists_accepted_units(self):
        error = self.assertInvalid(self.height, 170, 'unit', unit='furlong')
        self.assertIn('cm', error.message)
        self.assertIn('in', error.message)

    def test_rejects_non_numbers_and_non_finite(self):
        for raw in ('170', None, True, [170], float('nan'), float('inf'), 10 ** 400):
            self.assertInvalid(self.height, raw, 'type')

    def test_accepts_decimal(self):
        self.assertEqual(self.weight.clean(Decimal('70.25')), 70.2)


class TextTests(TypeTestCase):
    def test_trims_and_collapses_whitespace(self):
        self.assertEqual(Text(max_length=20).clean('  Asha \n  Rao  '), 'Asha Rao')

    def test_normalises_unicode(self):
        self.assertEqual(Text(max_length=10).clean('Cafe\u0301'), 'Caf\u00e9')

    def test_allows_joiners_needed_by_some_scripts(self):
        self.assertEqual(Text(max_length=10).clean('\u0d28\u200d\u0d28'), '\u0d28\u200d\u0d28')

    def test_rejects_control_and_bidi_override_characters(self):
        self.assertInvalid(Text(max_length=20), 'Asha\x00', 'characters')
        self.assertInvalid(Text(max_length=20), 'Asha\u202eRao', 'characters')

    def test_length_bounds(self):
        self.assertInvalid(Text(max_length=5), 'abcdef', 'length')
        self.assertInvalid(Text(max_length=5), '   ', 'length')
        self.assertEqual(Text(max_length=5, min_length=0).clean('   '), '')

    def test_rejects_non_strings(self):
        self.assertInvalid(Text(max_length=5), 12, 'type')


class ChoiceTests(TypeTestCase):
    def setUp(self):
        self.type = Choice({'a': 'A', 'b': 'B', 'none': 'None'}, none_choice='none')

    def test_accepts_listed_options_only(self):
        self.assertEqual(self.type.clean('a'), 'a')
        for raw in ('c', 'A', None, 1, ['a']):
            self.assertInvalid(self.type, raw, 'choice')

    def test_none_choice_is_recognised(self):
        self.assertTrue(self.type.is_none('none'))
        self.assertFalse(self.type.is_none('a'))
        self.assertTrue(self.type.supports_none)
        self.assertFalse(Choice({'a': 'A'}).supports_none)

    def test_describe_adds_labels_but_spec_does_not(self):
        self.assertEqual(self.type.spec()['choices'], ['a', 'b', 'none'])
        self.assertEqual(self.type.describe()['choices'][0], {'value': 'a', 'label': 'A'})


class MultiChoiceTests(TypeTestCase):
    OPTIONS = {'a': 'A', 'b': 'B', 'c': 'C'}

    def test_unordered_values_use_option_order(self):
        self.assertEqual(MultiChoice(self.OPTIONS).clean(['c', 'a']), ['a', 'c'])

    def test_ordered_values_keep_priority(self):
        self.assertEqual(MultiChoice(self.OPTIONS, ordered=True).clean(['c', 'a']), ['c', 'a'])

    def test_empty_list_means_none_only_when_zero_items_are_allowed(self):
        optional = MultiChoice(self.OPTIONS)
        self.assertEqual(optional.clean([]), [])
        self.assertTrue(optional.is_none([]))
        self.assertTrue(optional.supports_none)
        required = MultiChoice(self.OPTIONS, min_items=1)
        self.assertInvalid(required, [], 'count')
        self.assertFalse(required.supports_none)
        self.assertFalse(required.is_none([]))

    def test_rejects_duplicates_unknown_options_and_too_many(self):
        self.assertInvalid(MultiChoice(self.OPTIONS), ['a', 'a'], 'duplicates')
        self.assertInvalid(MultiChoice(self.OPTIONS), ['z'], 'choice')
        self.assertInvalid(MultiChoice(self.OPTIONS, max_items=2), ['a', 'b', 'c'], 'count')

    def test_rejects_wrong_shapes(self):
        for raw in ('a', None, {'a'}, [1], 'a,b'):
            self.assertInvalid(MultiChoice(self.OPTIONS), raw, 'type')


class TagListTests(TypeTestCase):
    def test_normalises_case_whitespace_and_duplicates(self):
        self.assertEqual(
            TagList(max_items=5).clean(['  Peanuts ', 'peanuts', 'Tree  Nuts']),
            ['peanuts', 'tree nuts'],
        )

    def test_empty_list_is_the_explicit_none(self):
        self.assertEqual(TagList(max_items=3).clean([]), [])
        self.assertTrue(TagList(max_items=3).is_none([]))

    def test_unicode_labels_are_allowed(self):
        self.assertEqual(TagList(max_items=3).clean(['Paneer', 'पनीर']), ['paneer', 'पनीर'])

    def test_an_absurdly_long_list_is_refused_before_any_normalising(self):
        self.assertInvalid(TagList(max_items=3), ['x'] * 31, 'count')
        self.assertEqual(TagList(max_items=3).clean(['x'] * 30), ['x'], 'duplicates collapse')

    def test_rejects_bad_labels(self):
        self.assertInvalid(TagList(max_items=3), [''], 'length')
        self.assertInvalid(TagList(max_items=3, max_length=5), ['toolong'], 'length')
        self.assertInvalid(TagList(max_items=3), ['<script>'], 'characters')
        self.assertInvalid(TagList(max_items=3), ['-leading'], 'characters')
        self.assertInvalid(TagList(max_items=3), ['\u0940'], 'characters')  # a lone combining mark
        self.assertInvalid(TagList(max_items=1), ['a', 'b'], 'count')
        self.assertInvalid(TagList(max_items=3), 'peanuts', 'type')
        self.assertInvalid(TagList(max_items=3), [1], 'type')


class TimeAndLocaleTests(TypeTestCase):
    def test_time_of_day(self):
        self.assertEqual(TimeOfDay().clean('06:30'), '06:30')
        self.assertEqual(TimeOfDay().clean('23:59'), '23:59')
        for raw in ('6:30', '24:00', '12:60', '0630', None, 630):
            self.assertInvalid(TimeOfDay(), raw, 'format')

    def test_time_of_day_is_never_returned_with_a_trailing_newline_or_space(self):
        for raw in ('07:30\n', '07:30\r\n', '07:30 ', ' 07:30', '07:30\n\n'):
            self.assertInvalid(TimeOfDay(), raw, 'format')

    def test_timezone_is_matched_case_insensitively_and_canonicalised(self):
        self.assertEqual(Timezone().clean('Asia/Kolkata'), 'Asia/Kolkata')
        self.assertEqual(Timezone().clean(' asia/kolkata '), 'Asia/Kolkata')
        self.assertEqual(Timezone().clean('utc'), 'UTC')

    def test_timezone_rejects_unknown_and_non_geographic_names(self):
        for raw in ('IST', 'Mars/Olympus', '../etc/passwd', 'localtime', 'Factory', 'posix/UTC', None, 5):
            self.assertInvalid(Timezone(), raw, 'timezone')

    def test_language_tag_is_normalised(self):
        self.assertEqual(LanguageTag().clean('EN'), 'en')
        self.assertEqual(LanguageTag().clean('en-in'), 'en-IN')
        self.assertEqual(LanguageTag().clean('zh-hans-cn'), 'zh-Hans-CN')
        for raw in ('e', 'english', 'en_IN', '', None):
            self.assertInvalid(LanguageTag(), raw, 'format')


class WeeklyAvailabilityTests(TypeTestCase):
    def full(self, **overrides):
        value = {day: 0 for day in DAYS}
        value.update(overrides)
        return value

    def test_accepts_every_day_and_returns_canonical_order(self):
        cleaned = WeeklyAvailability().clean(dict(reversed(list(self.full(mon=30, wed=45.0).items()))))
        self.assertEqual(list(cleaned), list(DAYS))
        self.assertEqual((cleaned['mon'], cleaned['wed'], cleaned['sun']), (30, 45, 0))

    def test_all_zero_is_a_valid_statement(self):
        self.assertEqual(sum(WeeklyAvailability().clean(self.full()).values()), 0)

    def test_every_day_is_required_so_missing_is_not_silently_zero(self):
        partial = self.full()
        del partial['sun']
        self.assertInvalid(WeeklyAvailability(), partial, 'days')
        self.assertInvalid(WeeklyAvailability(), {**self.full(), 'extra': 5}, 'days')
        self.assertInvalid(WeeklyAvailability(), [30] * 7, 'days')

    def test_minutes_must_be_whole_and_in_range(self):
        self.assertInvalid(WeeklyAvailability(), self.full(mon=-1), 'range')
        self.assertInvalid(WeeklyAvailability(), self.full(mon=721), 'range')
        self.assertInvalid(WeeklyAvailability(max_minutes_per_day=60), self.full(mon=61), 'range')
        for bad in (10.5, True, '30', None):
            self.assertInvalid(WeeklyAvailability(), self.full(mon=bad), 'type')


class InjuryListTests(TypeTestCase):
    def setUp(self):
        self.type = InjuryList({'knee': 'Knee', 'hip': 'Hip'}, {'current': 'Current', 'past': 'Past'}, max_items=2)

    def test_valid_list_is_sorted_by_area_order(self):
        cleaned = self.type.clean([{'area': 'hip', 'status': 'past'}, {'area': 'knee', 'status': 'current'}])
        self.assertEqual([i['area'] for i in cleaned], ['knee', 'hip'])

    def test_empty_list_is_the_explicit_none(self):
        self.assertEqual(self.type.clean([]), [])
        self.assertTrue(self.type.is_none([]))

    def test_no_free_text_and_no_extra_keys(self):
        self.assertInvalid(self.type, [{'area': 'knee', 'status': 'current', 'note': 'ouch'}], 'shape')
        self.assertInvalid(self.type, [{'area': 'knee'}], 'shape')
        self.assertInvalid(self.type, ['knee'], 'shape')

    def test_rejects_unknown_values_duplicates_and_overflow(self):
        self.assertInvalid(self.type, [{'area': 'toe', 'status': 'current'}], 'choice')
        self.assertInvalid(self.type, [{'area': 'knee', 'status': 'gone'}], 'choice')
        self.assertInvalid(self.type, [
            {'area': 'knee', 'status': 'current'}, {'area': 'knee', 'status': 'past'},
        ], 'duplicates')
        self.assertInvalid(InjuryList({'a': 'A', 'b': 'B'}, {'x': 'X'}, max_items=1), [
            {'area': 'a', 'status': 'x'}, {'area': 'b', 'status': 'x'},
        ], 'count')
        self.assertInvalid(self.type, 'knee', 'type')


class GoalRefsTests(TypeTestCase):
    def ctx(self, owned):
        return CleanContext(valid_goal_ids=lambda ids: set(ids) & set(owned))

    def test_links_owned_goals(self):
        self.assertEqual(GoalRefs(max_items=3).clean([2, 1], ctx=self.ctx({1, 2})), [2, 1])

    def test_empty_list_needs_no_lookup(self):
        self.assertEqual(GoalRefs(max_items=3).clean([]), [])
        self.assertTrue(GoalRefs(max_items=3).is_none([]))

    def test_missing_and_foreign_goals_are_indistinguishable(self):
        missing = self.assertInvalid(GoalRefs(max_items=3), [99], 'goal_not_found', ctx=self.ctx({1}))
        foreign = self.assertInvalid(GoalRefs(max_items=3), [1, 2], 'goal_not_found', ctx=self.ctx({1}))
        self.assertEqual(missing.message, foreign.message)

    def test_needs_a_user_context_to_link_anything(self):
        self.assertInvalid(GoalRefs(max_items=3), [1], 'goal_not_found')

    def test_rejects_duplicates_booleans_and_too_many(self):
        self.assertInvalid(GoalRefs(max_items=3), [1, 1], 'duplicates', ctx=self.ctx({1}))
        self.assertInvalid(GoalRefs(max_items=3), [True], 'type', ctx=self.ctx({1}))
        self.assertInvalid(GoalRefs(max_items=3), ['1'], 'type', ctx=self.ctx({1}))
        self.assertInvalid(GoalRefs(max_items=1), [1, 2], 'count', ctx=self.ctx({1, 2}))


class MalformedInputNeverCrashesTests(TypeTestCase):
    """Whatever JSON a client sends, the answer is a ValueInvalid, never an exception."""

    def test_units_must_be_text(self):
        number = Number(minimum=0, maximum=10, unit='cm', input_units={'in': 2.54})
        for value_type in (
            number, Integer(minimum=0, maximum=10), Boolean(), Text(max_length=5),
            Choice({'a': 'A'}), MultiChoice({'a': 'A'}), TagList(max_items=2), TimeOfDay(),
            Timezone(), LanguageTag(), WeeklyAvailability(), GoalRefs(max_items=2),
            InjuryList({'a': 'A'}, {'b': 'B'}, max_items=1),
        ):
            for unit in (['cm'], {'cm': 1}, 5, True):
                with self.subTest(type=value_type.kind, unit=unit):
                    self.assertInvalid(value_type, 1, 'unit', unit=unit)

    def test_numbers_too_large_for_a_float_are_rejected(self):
        huge = 10 ** 400
        days = {day: 0 for day in DAYS}
        self.assertInvalid(WeeklyAvailability(), {**days, 'mon': huge}, 'type')
        self.assertInvalid(Integer(minimum=0, maximum=10), huge)
        self.assertInvalid(Number(minimum=0, maximum=10, unit='cm'), huge, 'type')

    def test_goal_ids_outside_the_database_range_are_refused_without_a_lookup(self):
        asked = []
        ctx = CleanContext(valid_goal_ids=lambda ids: asked.append(ids) or set(ids))
        for bad in (2 ** 63, 2 ** 100, 0, -1):
            self.assertInvalid(GoalRefs(max_items=3), [bad], 'goal_not_found', ctx=ctx)
        self.assertEqual(asked, [])
        self.assertEqual(GoalRefs(max_items=3).clean([2 ** 63 - 1], ctx=ctx), [2 ** 63 - 1])


class ErrorMessagesNeverEchoInputTests(TypeTestCase):
    """Answers can be sensitive; messages reach API responses and logs."""

    def test_no_type_repeats_a_submitted_value(self):
        types = [
            Boolean(), Integer(minimum=0, maximum=5), Number(minimum=1, maximum=2, unit='kg'),
            Text(max_length=3), Choice({'a': 'A'}), MultiChoice({'a': 'A'}), TagList(max_items=1),
            TimeOfDay(), Timezone(), LanguageTag(), WeeklyAvailability(),
            InjuryList({'a': 'A'}, {'b': 'B'}, max_items=1), GoalRefs(max_items=1),
        ]
        attempts = [SENTINEL, [SENTINEL], {SENTINEL: SENTINEL}, [{'area': SENTINEL, 'status': SENTINEL}]]
        for value_type in types:
            for raw in attempts:
                try:
                    value_type.clean(raw, unit=SENTINEL)
                except ValueInvalid as error:
                    self.assertNotIn(SENTINEL, error.message, f'{value_type.kind}: {raw!r}')
                else:
                    self.fail(f'{value_type.kind} accepted {raw!r}')
