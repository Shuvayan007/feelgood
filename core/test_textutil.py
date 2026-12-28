"""The text helpers every prompt passes through: what they remove, what they keep, how they count."""
from django.test import SimpleTestCase

from core.textutil import ELLIPSIS, estimate_tokens, normalise_text, truncate


class NormaliseTextTests(SimpleTestCase):
    def test_control_characters_become_spaces_wherever_they_are(self):
        for raw in ('a\x00b', 'a\x1bb', 'a\x7fb', 'a\x85b', 'a\u2028b', 'a\u2029b'):
            with self.subTest(raw=raw):
                self.assertEqual(normalise_text(raw), 'a b')
                self.assertEqual(normalise_text(raw, single_line=False), 'a b')

    def test_a_short_text_folds_every_run_of_whitespace_into_one_space(self):
        self.assertEqual(normalise_text('  one\n\ntwo\t\tthree\r\nfour  '), 'one two three four')

    def test_a_message_keeps_its_line_breaks_but_not_runs_of_blank_lines_or_spaces(self):
        text = 'one   \n\n\n\n  two  words\t\nthree\r\nfour'
        self.assertEqual(normalise_text(text, single_line=False), 'one\n\ntwo words\nthree\nfour')

    def test_look_alike_forms_are_folded(self):
        self.assertEqual(normalise_text('\uff21\uff22\u2460'), 'AB1')

    def test_nothing_in_gives_nothing_out(self):
        self.assertEqual((normalise_text(None), normalise_text('   '), normalise_text('\x00\x00')), ('', '', ''))

    def test_the_length_limit_includes_the_ellipsis(self):
        self.assertEqual(normalise_text('x' * 50, 10), 'x' * 9 + ELLIPSIS)
        self.assertEqual(normalise_text('x' * 10, 10), 'x' * 10, 'exactly the limit is left alone')

    def test_truncate_does_not_leave_a_dangling_space_before_the_ellipsis(self):
        self.assertEqual(truncate('ab cd ef', 6), 'ab cd' + ELLIPSIS)
        self.assertEqual(truncate('short', None), 'short')


class EstimateTokensTests(SimpleTestCase):
    def test_nothing_costs_nothing_and_anything_costs_at_least_one(self):
        self.assertEqual(estimate_tokens(''), 0)
        self.assertEqual(estimate_tokens('a'), 1)

    def test_ascii_costs_about_one_token_for_every_three_and_a_half_characters(self):
        self.assertEqual(estimate_tokens('x' * 35), 10)
        self.assertEqual(estimate_tokens('x' * 36), 11, 'rounded up: never an under-estimate')

    def test_other_characters_cost_two_tokens_each(self):
        self.assertEqual(estimate_tokens('\u00e9' * 10), 20)
        self.assertEqual(estimate_tokens('\u6d4b\u8bd5'), 4)
        self.assertEqual(estimate_tokens('ab' + '\u00e9' * 3), 1 + 6)

    def test_the_same_length_in_another_script_costs_more(self):
        self.assertGreater(estimate_tokens('\u0928' * 20), estimate_tokens('n' * 20))
