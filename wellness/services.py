"""Changing someone's week: adding to it, editing it, and generating the rest.

The rule that makes generating safe to press is here: it replaces suggestions and nothing
else. What a person added, or changed, is theirs (``WeekEntry.Source.ADDED``).

Every change takes the per-user lock that profile edits take, so two of them cannot interleave
(a double click on "Generate" gives one week, not two) and a week is never built from a
profile that is halfway through being edited.
"""
from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import transaction

from core.models import UserProfile

from .models import ActivityEntry, MealEntry, WeekEntry
from .suggest import activity, nutrition
from .suggest.activity_library import HARD, ITEMS
from .suggest.facts import Facts
from .suggest.food_library import MEALS
from .suggest.rules import Limits, Stop, activity_limits, nutrition_limits

ADDED, SUGGESTED = WeekEntry.Source.ADDED, WeekEntry.Source.SUGGESTED


@dataclass(frozen=True)
class Outcome:
    """What generating a week did."""

    suggested: int = 0
    stops: tuple[Stop, ...] = ()
    # Meals and snacks that nothing in the library fits.
    gaps: tuple[str, ...] = ()
    # The person's own entries left no room.
    full: bool = False


@dataclass(frozen=True)
class Advice:
    """What the profile means for one part of the week, for showing and for generating."""

    facts: Facts
    limits: Limits
    stops: tuple[Stop, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Part:
    """Activity or nutrition: what differs between the two halves of Wellness."""

    model: type[WeekEntry]
    library: Mapping[str, object]
    advise: Callable[[Facts], Advice]
    build: Callable[..., tuple[list[dict], tuple[str, ...]]]


def _advise_activity(facts: Facts) -> Advice:
    limits = activity_limits(facts)
    stops = limits.stops or activity.time_stops(facts)
    lighter = (activity.LIGHTER_WEEK,) if activity.pace_for(facts).lighter else ()
    return Advice(facts, limits, stops, limits.notes + lighter)


def _advise_nutrition(facts: Facts) -> Advice:
    limits = nutrition_limits(facts)
    return Advice(facts, limits, limits.stops, limits.notes)


def _build_activity(facts, limits, own, rng):
    days: dict[int, activity.Own] = {}
    for entry in own:
        mine = days.get(entry.day, activity.Own(0))
        kind = activity.KIND_OF.get(entry.activity)
        days[entry.day] = activity.Own(
            mine.minutes + entry.minutes, mine.kinds | ({kind} if kind else frozenset()),
            mine.hard or entry.effort == HARD,
        )
    return activity.build_week(facts, limits, days, rng), ()


def _build_nutrition(facts, limits, own, rng):
    week, gaps = nutrition.build_week(facts, limits, {(entry.day, entry.slot) for entry in own}, rng)
    return week, tuple(gaps)


ACTIVITY = Part(ActivityEntry, ITEMS, _advise_activity, _build_activity)
NUTRITION = Part(MealEntry, MEALS, _advise_nutrition, _build_nutrition)


@contextmanager
def _one_at_a_time(user):
    with transaction.atomic():
        UserProfile.objects.get_or_create(user=user)
        UserProfile.objects.select_for_update().get(user=user)
        yield


def add(user, part: Part, days: list[int], values: dict) -> tuple[list[int], list[int]]:
    """Put the same thing on several days. Returns the days it went on and the days that had
    it already, so sending the form twice adds nothing the second time."""
    with _one_at_a_time(user):
        there = set(part.model.objects.filter(
            user=user, source=ADDED, day__in=days, **values,
        ).values_list('day', flat=True))
        new = [day for day in days if day not in there]
        part.model.objects.bulk_create(part.model(user=user, day=day, **values) for day in new)
    return new, sorted(there)


def change(entry: WeekEntry, values: dict) -> None:
    """Edit an entry. It is the person's own from then on, suggestion or not."""
    with _one_at_a_time(entry.user):
        if (entry.title, entry.details) != (values['title'], values['details']):
            entry.built_from = []  # no longer the library's words, so there is nothing to re-check
        for name, value in values.items():
            setattr(entry, name, value)
        entry.source = ADDED
        entry.save()


def generate(user, part: Part, rng: random.Random | None = None) -> Outcome:
    """Suggest the rest of the week, around what the person has added. Replaces the previous
    suggestions, unless there is nothing to replace them with."""
    with _one_at_a_time(user):
        advice = part.advise(Facts.of(user))
        if advice.stops:
            return Outcome(stops=advice.stops)
        own = list(part.model.objects.filter(user=user, source=ADDED))
        week, gaps = part.build(advice.facts, advice.limits, own, rng or random.Random())
        if not week:
            return Outcome(gaps=gaps, full=bool(own) and not gaps)
        clear_suggestions(user, part)
        part.model.objects.bulk_create(part.model(user=user, source=SUGGESTED, **values) for values in week)
    return Outcome(suggested=len(week), gaps=gaps)


def clear_suggestions(user, part: Part) -> int:
    return part.model.objects.filter(user=user, source=SUGGESTED).delete()[0]


def forget_suggestions(user) -> None:
    """Suggestions are made from someone's answers, so they go when those answers are erased."""
    for part in (ACTIVITY, NUTRITION):
        clear_suggestions(user, part)


def still_fits(entry: WeekEntry, part: Part, advice: Advice) -> bool:
    """Whether we would still suggest this today. A profile changes after a week was made: a
    new allergy or injury must show on what is already there, not only on the next one."""
    if not entry.built_from:
        return True
    return not advice.limits.stops and all(
        key in part.library and advice.limits.allows(part.library[key]) for key in entry.built_from
    )
