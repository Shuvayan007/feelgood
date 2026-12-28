"""The per-question edit form: what to draw for a question, and how to read the POST back.

Both are driven by the catalog's value types, so every question has a working form without
bespoke code. Parsing only turns form fields into a candidate value; the service still
validates ranges, units, options and cross-field rules, so nothing here is trusted.
"""
from __future__ import annotations

import math
from typing import Any

from django.http import QueryDict

from .catalog.schema import Field
from .catalog.types import DAYS
from .display import DAY_LABELS

MAX_RANKED_SLOTS = 5
INJURY_ROWS = 5
_TRUE = {'yes', 'true', 'on', '1'}
_FALSE = {'no', 'false', 'off', '0'}


class FormError(ValueError):
    """The submitted form could not be read; the message is safe to show to the user."""


def _text(post: QueryDict, name: str) -> str:
    return ' '.join(str(post.get(name, '')).split())


def _number(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise FormError('Enter a number.') from None
    if not math.isfinite(value):
        raise FormError('Enter a number.')
    return value


# ── what to draw ────────────────────────────────────────────────

def widget(field: Field, current: Any, goal_options: list[dict[str, Any]]) -> dict[str, Any]:
    """A description of the input(s) for one question, pre-filled with ``current``."""
    t = field.type
    kind = t.kind
    if kind == 'boolean':
        return {'kind': 'yesno', 'value': current}
    if kind == 'choice':
        return {
            'kind': 'radio',
            'options': [
                {'value': v, 'label': label, 'checked': current == v} for v, label in t.options
            ],
        }
    if kind == 'multi_choice':
        chosen = list(current) if isinstance(current, list) else []
        if t.ordered:
            slots = min(t.max_items, MAX_RANKED_SLOTS)
            return {
                'kind': 'ranked',
                'options': [{'value': v, 'label': label} for v, label in t.options],
                'slots': [
                    {'index': i + 1, 'selected': chosen[i] if i < len(chosen) else ''}
                    for i in range(slots)
                ],
            }
        return {
            'kind': 'checkbox',
            'options': [
                {'value': v, 'label': label, 'checked': v in chosen} for v, label in t.options
            ],
            'allow_none': t.supports_none,
            'none_checked': current == [],
            'max': t.max_items,
        }
    if kind == 'tag_list':
        return {
            'kind': 'text', 'value': ', '.join(current) if current else '',
            'placeholder': f'Separate items with commas (up to {t.max_items})',
            'allow_none': True, 'none_checked': current == [],
        }
    if kind == 'injury_list':
        entries = list(current) if isinstance(current, list) else []
        rows = [
            {
                'index': i + 1,
                'area': entries[i]['area'] if i < len(entries) else '',
                'status': entries[i]['status'] if i < len(entries) else '',
            }
            for i in range(min(t.max_items, INJURY_ROWS))
        ]
        return {
            'kind': 'injuries', 'rows': rows,
            'areas': [{'value': v, 'label': label} for v, label in t.areas],
            'statuses': [{'value': v, 'label': label} for v, label in t.statuses],
            'allow_none': True, 'none_checked': current == [],
        }
    if kind == 'weekly_availability':
        values = current if isinstance(current, dict) else {}
        return {
            'kind': 'week', 'max': t.max_minutes_per_day,
            'days': [
                {'id': d, 'label': DAY_LABELS[d], 'value': values.get(d, '')} for d in DAYS
            ],
        }
    if kind == 'time_of_day':
        return {'kind': 'time', 'value': current or ''}
    if kind in ('number', 'integer'):
        spec = t.spec()
        return {
            'kind': 'number', 'value': '' if current is None else f'{current:g}',
            'min': spec['minimum'], 'max': spec['maximum'], 'unit': t.unit,
            'units': spec.get('accepted_units') or [], 'step': '0.1' if kind == 'number' else '1',
        }
    if kind == 'goal_refs':
        chosen = list(current) if isinstance(current, list) else []
        return {
            'kind': 'checkbox',
            'options': [
                {'value': o['id'], 'label': o['title'], 'checked': o['id'] in chosen}
                for o in goal_options
            ],
            'allow_none': True, 'none_checked': current == [], 'max': t.max_items,
        }
    placeholder = 'e.g. Asia/Kolkata' if kind == 'timezone' else (
        'e.g. en or en-IN' if kind == 'language_tag' else ''
    )
    return {
        'kind': 'text', 'value': current or '', 'placeholder': placeholder,
        'allow_none': False, 'none_checked': False,
    }


# ── reading the answer back ─────────────────────────────────────

def parse(field: Field, post: QueryDict) -> tuple[Any, str | None]:
    """Return ``(value, unit)`` for the service to validate. Raises ``FormError``."""
    t = field.type
    kind = t.kind
    none = post.get('none') == 'on'
    if kind == 'boolean':
        raw = _text(post, 'value').lower()
        if raw in _TRUE:
            return True, None
        if raw in _FALSE:
            return False, None
        raise FormError('Choose Yes or No.')
    if kind == 'choice':
        raw = _text(post, 'value')
        if not raw:
            raise FormError('Choose one of the options.')
        return raw, None
    if kind == 'multi_choice':
        chosen = [v for v in post.getlist('value') if v]
        if none and not chosen:
            return [], None
        if not chosen:
            raise FormError(
                'Choose at least one option' + (', or tick "None of these".' if t.supports_none else '.')
            )
        return chosen, None
    if kind == 'tag_list':
        raw = _text(post, 'value')
        items = [item.strip() for item in raw.split(',') if item.strip()]
        if none and not items:
            return [], None
        if not items:
            raise FormError('List at least one item, or tick "None".')
        return items, None
    if kind == 'injury_list':
        entries = []
        for i in range(1, INJURY_ROWS + 1):
            area, status = _text(post, f'area_{i}'), _text(post, f'status_{i}')
            if not area and not status:
                continue
            if not area or not status:
                raise FormError('Choose both an area and a status for each injury you list.')
            entries.append({'area': area, 'status': status})
        if none and not entries:
            return [], None
        if not entries:
            raise FormError('List at least one injury, or tick "None".')
        return entries, None
    if kind == 'weekly_availability':
        raw = {d: _text(post, f'day_{d}') for d in DAYS}
        if not any(raw.values()):
            raise FormError('Enter the minutes you could use on each day (0 for days you cannot).')
        return {d: _number(v) if v else 0 for d, v in raw.items()}, None
    if kind == 'time_of_day':
        raw = _text(post, 'value')
        if not raw:
            raise FormError('Enter a time.')
        return raw[:5], None
    if kind in ('number', 'integer'):
        raw = _text(post, 'value')
        if not raw:
            raise FormError('Enter a number.')
        return _number(raw), (_text(post, 'unit') or None)
    if kind == 'goal_refs':
        try:
            chosen = [int(v) for v in post.getlist('value') if v]
        except ValueError:
            raise FormError('Choose goals from the list.') from None
        if none and not chosen:
            return [], None
        if not chosen:
            raise FormError('Choose at least one goal, or tick "None".')
        return chosen, None
    raw = _text(post, 'value')
    if not raw:
        raise FormError('Enter an answer.')
    return raw, None
