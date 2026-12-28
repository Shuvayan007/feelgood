"""Typed value validators for questionnaire answers.

Pure Python (no Django imports) so the catalog can be used from migrations,
services, serialisers and tests alike. Every ``clean`` returns a
JSON-serialisable value in the *canonical* unit and raises ``ValueInvalid``
with a message that never echoes the input: answers can be sensitive and the
message ends up in API responses.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Any, Callable, Sequence
from zoneinfo import available_timezones

DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')

# Bidirectional overrides/isolates can visually spoof text; zero-width joiners are
# deliberately allowed because names in several scripts need them.
_BIDI_CONTROLS = frozenset('\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff')
_DISALLOWED_CATEGORIES = frozenset({'Cc', 'Cs', 'Co', 'Cn'})


class ValueInvalid(ValueError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class CleanContext:
    """Collaborators a type may need beyond the raw value (kept minimal)."""

    valid_goal_ids: Callable[[Sequence[int]], set[int]] | None = None


class ValueType:
    kind = ''
    unit: str | None = None

    def clean(self, raw: Any, *, unit: str | None = None, ctx: CleanContext | None = None) -> Any:
        raise NotImplementedError

    def is_none(self, value: Any) -> bool:
        """True when a confirmed value means "the user said there is none"."""
        return False

    @property
    def supports_none(self) -> bool:
        return False

    def spec(self) -> dict[str, Any]:
        """Machine-relevant definition. Feeds the catalog fingerprint, so no labels."""
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        """``spec()`` plus human labels, for the questionnaire endpoint."""
        return self.spec()

    def _check_unit(self, unit: str | None) -> None:
        if unit is not None and not isinstance(unit, str):
            raise ValueInvalid('unit', 'The unit must be text.')
        if unit not in (None, '', self.unit):
            raise ValueInvalid('unit', 'This unit is not accepted for this question.')


def _is_number(raw: Any) -> bool:
    return isinstance(raw, (int, float, Decimal)) and not isinstance(raw, bool)


class Boolean(ValueType):
    kind = 'boolean'

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, bool):
            raise ValueInvalid('type', 'Answer must be true or false.')
        return raw

    def spec(self):
        return {'type': self.kind}


class Integer(ValueType):
    kind = 'integer'

    def __init__(self, *, minimum: int, maximum: int, unit: str | None = None):
        self.minimum = minimum
        self.maximum = maximum
        self.unit = unit

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not _is_number(raw):
            raise ValueInvalid('type', 'Enter a whole number.')
        try:
            if not math.isfinite(raw) or raw != int(raw):
                raise ValueInvalid('type', 'Enter a whole number.')
            value = int(raw)
        except (OverflowError, ValueError):
            raise ValueInvalid('type', 'Enter a whole number.') from None
        if not self.minimum <= value <= self.maximum:
            raise ValueInvalid('range', f'Must be between {self.minimum} and {self.maximum}.')
        return value

    def spec(self):
        return {'type': self.kind, 'minimum': self.minimum, 'maximum': self.maximum, 'unit': self.unit}


class Number(ValueType):
    """A measurement stored in one canonical unit; other input units are converted."""

    kind = 'number'

    def __init__(
        self, *, minimum: float, maximum: float, unit: str, decimals: int = 1,
        input_units: dict[str, float] | None = None,
    ):
        self.minimum = minimum
        self.maximum = maximum
        self.unit = unit
        self.decimals = decimals
        # unit -> multiplier that converts into the canonical unit
        self.input_units = {unit: 1.0, **(input_units or {})}

    def clean(self, raw, *, unit=None, ctx=None):
        if unit is not None and not isinstance(unit, str):
            raise ValueInvalid('unit', 'The unit must be text.')
        factor = self.input_units.get(unit or self.unit)
        if factor is None:
            accepted = ', '.join(self.input_units)
            raise ValueInvalid('unit', f'Use one of these units: {accepted}.')
        if not _is_number(raw):
            raise ValueInvalid('type', 'Enter a number.')
        try:
            number = float(raw) * factor
        except (OverflowError, ValueError):
            raise ValueInvalid('type', 'Enter a number.') from None
        if not math.isfinite(number):
            raise ValueInvalid('type', 'Enter a number.')
        number = round(number, self.decimals)
        if not self.minimum <= number <= self.maximum:
            raise ValueInvalid(
                'range', f'Must be between {self.minimum:g} and {self.maximum:g} {self.unit}.'
            )
        return number

    def spec(self):
        return {
            'type': self.kind, 'minimum': self.minimum, 'maximum': self.maximum,
            'unit': self.unit, 'decimals': self.decimals,
            'accepted_units': sorted(self.input_units),
        }


class Text(ValueType):
    """Short single-line text. Whitespace is collapsed; control characters are refused."""

    kind = 'text'

    def __init__(self, *, max_length: int, min_length: int = 1):
        self.max_length = max_length
        self.min_length = min_length

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, str):
            raise ValueInvalid('type', 'Enter some text.')
        text = ' '.join(unicodedata.normalize('NFC', raw).split())
        for char in text:
            if char in _BIDI_CONTROLS or unicodedata.category(char) in _DISALLOWED_CATEGORIES:
                raise ValueInvalid('characters', 'Text contains characters that are not allowed.')
        if not self.min_length <= len(text) <= self.max_length:
            raise ValueInvalid(
                'length', f'Use between {self.min_length} and {self.max_length} characters.'
            )
        return text

    def spec(self):
        return {'type': self.kind, 'min_length': self.min_length, 'max_length': self.max_length}


class Choice(ValueType):
    kind = 'choice'

    def __init__(self, options: dict[str, str], *, none_choice: str | None = None):
        if none_choice is not None and none_choice not in options:
            raise ValueError('none_choice must be one of the options')
        self.options = tuple(options.items())
        self.values = tuple(options)
        self.none_choice = none_choice

    @property
    def supports_none(self):
        return self.none_choice is not None

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, str) or raw not in self.values:
            raise ValueInvalid('choice', 'Choose one of the listed options.')
        return raw

    def is_none(self, value):
        return self.none_choice is not None and value == self.none_choice

    def spec(self):
        return {'type': self.kind, 'choices': list(self.values), 'none_choice': self.none_choice}

    def describe(self):
        return {**self.spec(), 'choices': [{'value': v, 'label': label} for v, label in self.options]}


class MultiChoice(ValueType):
    """A set of options. ``ordered`` lists carry priority (first = most important).

    An empty list is only valid when ``min_items`` is 0, and then it means "none".
    """

    kind = 'multi_choice'

    def __init__(
        self, options: dict[str, str], *, min_items: int = 0, max_items: int | None = None,
        ordered: bool = False,
    ):
        self.options = tuple(options.items())
        self.values = tuple(options)
        self.min_items = min_items
        self.max_items = max_items if max_items is not None else len(options)
        self.ordered = ordered

    @property
    def supports_none(self):
        return self.min_items == 0

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, (list, tuple)) or not all(isinstance(item, str) for item in raw):
            raise ValueInvalid('type', 'Provide a list of the listed options.')
        if len(set(raw)) != len(raw):
            raise ValueInvalid('duplicates', 'Each option can only be listed once.')
        if any(item not in self.values for item in raw):
            raise ValueInvalid('choice', 'Choose only from the listed options.')
        if not self.min_items <= len(raw) <= self.max_items:
            raise ValueInvalid(
                'count', f'Choose between {self.min_items} and {self.max_items} options.'
            )
        if self.ordered:
            return list(raw)
        return sorted(raw, key=self.values.index)

    def is_none(self, value):
        return self.supports_none and value == []

    def spec(self):
        return {
            'type': self.kind, 'choices': list(self.values), 'min_items': self.min_items,
            'max_items': self.max_items, 'ordered': self.ordered,
        }

    def describe(self):
        return {**self.spec(), 'choices': [{'value': v, 'label': label} for v, label in self.options]}


def _is_tag_char(char: str) -> bool:
    # Combining marks (category M*) carry vowel signs in Indic and other scripts.
    return char.isalnum() or char in " -'&/." or unicodedata.category(char).startswith('M')


class TagList(ValueType):
    """Short free-form labels (foods, allergies). Normalised, de-duplicated, never an excerpt."""

    kind = 'tag_list'

    def __init__(self, *, max_items: int, max_length: int = 40):
        self.max_items = max_items
        self.max_length = max_length

    @property
    def supports_none(self):
        return True

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, (list, tuple)) or not all(isinstance(item, str) for item in raw):
            raise ValueInvalid('type', 'Provide a list of short labels.')
        # Duplicates collapse, so allow some slack, but never normalise an absurd list.
        if len(raw) > 10 * self.max_items:
            raise ValueInvalid('count', f'List at most {self.max_items} items.')
        tags: list[str] = []
        for item in raw:
            tag = ' '.join(unicodedata.normalize('NFKC', item).split()).lower()
            if not tag or len(tag) > self.max_length:
                raise ValueInvalid('length', f'Each label must be 1-{self.max_length} characters.')
            if not tag[0].isalnum() or not all(_is_tag_char(c) for c in tag):
                raise ValueInvalid('characters', 'Labels may only use letters, numbers and - \' & / .')
            if tag not in tags:
                tags.append(tag)
        if len(tags) > self.max_items:
            raise ValueInvalid('count', f'List at most {self.max_items} items.')
        return tags

    def is_none(self, value):
        return value == []

    def spec(self):
        return {'type': self.kind, 'max_items': self.max_items, 'max_length': self.max_length}


_TIME_RE = re.compile(r'([01]\d|2[0-3]):([0-5]\d)')


class TimeOfDay(ValueType):
    kind = 'time_of_day'

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        # fullmatch: "07:30\n" must not pass (``$`` would let a trailing newline through).
        if not isinstance(raw, str) or not _TIME_RE.fullmatch(raw):
            raise ValueInvalid('format', 'Use 24-hour time as HH:MM.')
        return raw

    def spec(self):
        return {'type': self.kind, 'format': 'HH:MM (24-hour, local time)'}


@lru_cache(maxsize=1)
def _timezone_names() -> dict[str, str]:
    skipped = {'Factory', 'localtime', 'posixrules'}
    return {
        name.lower(): name
        for name in available_timezones()
        if name not in skipped and not name.startswith(('posix/', 'right/'))
    }


class Timezone(ValueType):
    kind = 'timezone'

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        name = _timezone_names().get(raw.strip().lower()) if isinstance(raw, str) else None
        if name is None:
            raise ValueInvalid('timezone', 'Use an IANA timezone name such as Asia/Kolkata.')
        return name

    def spec(self):
        return {'type': self.kind, 'format': 'IANA timezone name'}


_LANGUAGE_RE = re.compile(r'^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}$')


class LanguageTag(ValueType):
    kind = 'language_tag'

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, str) or not _LANGUAGE_RE.match(raw.strip()):
            raise ValueInvalid('format', 'Use a language code such as en or en-IN.')
        primary, *rest = raw.strip().split('-')
        parts = [primary.lower()]
        for part in rest:
            if len(part) == 2 and part.isalpha():
                parts.append(part.upper())
            elif len(part) == 4 and part.isalpha():
                parts.append(part.title())
            else:
                parts.append(part.lower())
        return '-'.join(parts)

    def spec(self):
        return {'type': self.kind, 'format': 'BCP 47 language tag'}


class WeeklyAvailability(ValueType):
    """Minutes available on each weekday. Every day must be given (0 = not available)."""

    kind = 'weekly_availability'
    unit = 'minutes'

    def __init__(self, *, max_minutes_per_day: int = 720):
        self.max_minutes_per_day = max_minutes_per_day

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, dict) or set(raw) != set(DAYS):
            raise ValueInvalid(
                'days', 'Give minutes for every day (mon-sun); use 0 for days that are not available.'
            )
        cleaned = {}
        for day in DAYS:
            minutes = raw[day]
            try:
                whole = (
                    _is_number(minutes) and math.isfinite(minutes) and minutes == int(minutes)
                )
            except (OverflowError, ValueError):  # for example an integer too large for a float
                whole = False
            if not whole:
                raise ValueInvalid('type', 'Minutes must be whole numbers.')
            if not 0 <= int(minutes) <= self.max_minutes_per_day:
                raise ValueInvalid(
                    'range', f'Minutes per day must be between 0 and {self.max_minutes_per_day}.'
                )
            cleaned[day] = int(minutes)
        return cleaned

    def spec(self):
        return {
            'type': self.kind, 'days': list(DAYS), 'unit': self.unit,
            'max_minutes_per_day': self.max_minutes_per_day,
        }


class InjuryList(ValueType):
    """User-reported injuries as (area, status) pairs. No free text by design."""

    kind = 'injury_list'

    def __init__(self, areas: dict[str, str], statuses: dict[str, str], *, max_items: int):
        self.areas = tuple(areas.items())
        self.statuses = tuple(statuses.items())
        self.area_values = tuple(areas)
        self.status_values = tuple(statuses)
        self.max_items = max_items

    @property
    def supports_none(self):
        return True

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if not isinstance(raw, (list, tuple)):
            raise ValueInvalid('type', 'Provide a list of injuries.')
        if len(raw) > self.max_items:  # duplicates are errors, so more entries can never be valid
            raise ValueInvalid('count', f'List at most {self.max_items} injuries.')
        items = []
        for entry in raw:
            if not isinstance(entry, dict) or set(entry) != {'area', 'status'}:
                raise ValueInvalid('shape', 'Each injury needs an area and a status.')
            if entry['area'] not in self.area_values or entry['status'] not in self.status_values:
                raise ValueInvalid('choice', 'Choose only from the listed areas and statuses.')
            items.append({'area': entry['area'], 'status': entry['status']})
        if len({item['area'] for item in items}) != len(items):
            raise ValueInvalid('duplicates', 'List each area once.')
        if len(items) > self.max_items:
            raise ValueInvalid('count', f'List at most {self.max_items} injuries.')
        return sorted(items, key=lambda item: self.area_values.index(item['area']))

    def is_none(self, value):
        return value == []

    def spec(self):
        return {
            'type': self.kind, 'areas': list(self.area_values),
            'statuses': list(self.status_values), 'max_items': self.max_items,
        }

    def describe(self):
        return {
            **self.spec(),
            'areas': [{'value': v, 'label': label} for v, label in self.areas],
            'statuses': [{'value': v, 'label': label} for v, label in self.statuses],
        }


class GoalRefs(ValueType):
    """References to existing ``goals.Goal`` rows. The profile never duplicates a goal."""

    kind = 'goal_refs'
    MAX_ID = 2**63 - 1  # the largest id a database integer column can hold

    def __init__(self, *, max_items: int):
        self.max_items = max_items

    @property
    def supports_none(self):
        return True

    def clean(self, raw, *, unit=None, ctx=None):
        self._check_unit(unit)
        if (
            not isinstance(raw, (list, tuple))
            or not all(isinstance(item, int) and not isinstance(item, bool) for item in raw)
        ):
            raise ValueInvalid('type', 'Provide a list of goal ids.')
        if len(raw) > self.max_items:
            raise ValueInvalid('count', f'Link at most {self.max_items} goals.')
        if len(set(raw)) != len(raw):
            raise ValueInvalid('duplicates', 'Each goal can only be linked once.')
        # One message for "missing", "someone else's" and "not a real id" so ids cannot be probed.
        if any(not 0 < item <= self.MAX_ID for item in raw):
            raise ValueInvalid('goal_not_found', 'One or more goals could not be linked.')
        if raw:
            if ctx is None or ctx.valid_goal_ids is None:
                raise ValueInvalid('goal_not_found', 'Goals can only be linked for a signed-in user.')
            if set(raw) - ctx.valid_goal_ids(list(raw)):
                raise ValueInvalid('goal_not_found', 'One or more goals could not be linked.')
        return list(raw)

    def is_none(self, value):
        return value == []

    def spec(self):
        return {'type': self.kind, 'max_items': self.max_items, 'references': 'goals.Goal'}
