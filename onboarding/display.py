"""Human-readable renderings of answers, shared by the chat, the review and the edit pages."""
from __future__ import annotations

import re
from typing import Any

from .catalog.schema import Field
from .catalog.types import DAYS

_PLAIN_UNIT = re.compile(r'[A-Za-z_]{0,24}')

UNIT_LABELS = {
    'cm': 'cm', 'kg': 'kg', 'minutes': 'min', 'hours_per_week': 'hours a week',
    'sessions_per_week': 'sessions a week', 'days_per_week': 'days a week',
}
DAY_LABELS = dict(zip(DAYS, ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')))

STATUS_LABELS = {
    'confirmed': 'Confirmed',
    'draft': 'Suggested, not confirmed yet',
    'skipped': 'Skipped',
    'declined': 'Preferred not to say',
    'unknown': 'Not answered yet',
    'needs_review': 'Needs your confirmation again',
}

SOURCE_LABELS = {
    'chat': 'from your onboarding chat',
    'conversation': 'from your onboarding chat',
    'form': 'entered by you',
    'profile_edit': 'edited by you',
    'legacy_profile': 'from your earlier profile',
}

# What a person would call each safety topic (the catalog's own descriptions are written
# for the applications that read the profile).
SAFETY_TOPIC_LABELS = {
    'food_allergies': 'Food allergies and intolerances',
    'injuries': 'Injuries and movement limitations',
    'health_conditions': 'Health conditions and medication',
    'clinician_guidance': "Your clinician's advice about exercise or food",
    'pregnancy': 'Pregnancy-related considerations',
}


def safety_topic_label(topic: str) -> str:
    return SAFETY_TOPIC_LABELS.get(topic) or topic.replace('_', ' ').capitalize()


def option_label(options, value) -> str:
    return dict(options).get(value, str(value))


def format_value(field: Field, value: Any, *, unit: str | None = None,
                 goal_titles: dict[int, str] | None = None) -> str:
    """Render a stored value the way a person would say it. Never raises on odd data.

    ``unit`` is for a value that has not been converted yet (what the person typed, such as
    ``154`` and ``lb``); without it a number is shown in the question's own unit.
    """
    kind = field.type.kind
    t = field.type
    if value is None:
        return ''
    if kind == 'boolean':
        return 'Yes' if value else 'No'
    if kind == 'choice':
        return option_label(t.options, value)
    if kind == 'multi_choice':
        if not value:
            return 'None'
        labels = [option_label(t.options, v) for v in value]
        if t.ordered:
            return ' · '.join(f'{i}. {label}' for i, label in enumerate(labels, start=1))
        return ', '.join(labels)
    if kind in ('number', 'integer'):
        shown = field.unit or '' if unit is None else unit
        if not _PLAIN_UNIT.fullmatch(shown):
            shown = ''  # anything that does not look like a unit is not echoed back
        return f'{value:g} {UNIT_LABELS.get(shown, shown)}'.strip()
    if kind == 'tag_list':
        return ', '.join(value) if value else 'None'
    if kind == 'weekly_availability':
        days = [f'{DAY_LABELS[d]} {value[d]}' for d in DAYS if value.get(d)]
        return (', '.join(days) + ' min') if days else 'No time available on any day'
    if kind == 'injury_list':
        if not value:
            return 'None'
        areas, statuses = dict(t.areas), dict(t.statuses)
        return ', '.join(
            f"{areas.get(i['area'], i['area'])} ({statuses.get(i['status'], i['status']).lower()})"
            for i in value
        )
    if kind == 'goal_refs':
        if not value:
            return 'None'
        titles = goal_titles or {}
        return ', '.join(titles.get(i, 'A goal that no longer exists') for i in value)
    return str(value)


def format_answer(field: Field, status: str, value: Any, **kwargs) -> str:
    """Value text for confirmed answers and the status wording for everything else."""
    if status in ('confirmed', 'draft') and value is not None:
        return format_value(field, value, **kwargs)
    return STATUS_LABELS.get(status, status)
