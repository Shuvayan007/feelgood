"""Changing someone's week: adding to it, editing it, and generating the rest.

The rule that makes generating safe to press is here: it replaces suggestions and nothing
else. What a person added, or changed, is theirs (``WeekEntry.Source.ADDED``).

Every change takes the per-user lock that profile edits take, so two of them cannot interleave
(a double click on "Generate" gives one week, not two) and a week is never built from a
profile that is halfway through being edited.

The heavy model plans the week when there is one (``core.llm.has_heavy_model``). That takes a
minute or more, so it is asked outside the lock and outside any transaction. By the time it
answers the profile and the week may have changed: the answer is checked against both as they are
then, never as they were when it was asked. Without a usable answer the built-in planner takes
over, and it also fills the gaps in one.
"""
from __future__ import annotations

import logging
import random
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from core import llm
from core.models import UserProfile

from . import progress, runs
from .models import ActivityEntry, BodyMeasurement, LiftEntry, MealEntry, PlannerRun, WeekEntry
from .suggest import activity, ai_activity, ai_meals, nutrition, targets
from .suggest.activity_library import HARD, ITEMS
from .suggest.asking import Request
from .suggest.facts import Facts
from .suggest.rules import Limits, Stop, activity_limits, nutrition_limits

logger = logging.getLogger(__name__)

ADDED, SUGGESTED = WeekEntry.Source.ADDED, WeekEntry.Source.SUGGESTED
_NUMBERS = ('calories', 'protein_g', 'carbs_g', 'fat_g')
# Why the heavy model did not make the week, although there is one.
BUSY, ENOUGH, NO_ANSWER = 'busy', 'enough', 'no_answer'


@dataclass(frozen=True)
class Outcome:
    """What generating a week did."""

    suggested: int = 0
    stops: tuple[Stop, ...] = ()
    # Meals and snacks that nothing in the library fits.
    gaps: tuple[str, ...] = ()
    # The person's own entries left no room.
    full: bool = False
    # BUSY, ENOUGH or NO_ANSWER; and whether the week was then left as it was.
    trouble: str = ''
    kept: bool = False


@dataclass(frozen=True)
class Advice:
    """What the profile means for one part of the week, for showing and for generating."""

    facts: Facts
    limits: Limits
    stops: tuple[Stop, ...]
    notes: tuple[str, ...]
    # Nutrition only: the daily estimate, or why there is none.
    target: targets.Target | targets.NoTarget | None = None


@dataclass(frozen=True)
class Built:
    """A week, as values for its entries."""

    week: list[dict]
    gaps: tuple[str, ...] = ()
    # How many of the heavy model's suggestions did not pass and were replaced.
    replaced: int = 0


@dataclass(frozen=True)
class Part:
    """Activity or nutrition: what differs between the two halves of Wellness."""

    key: str
    model: type[WeekEntry]
    # What an entry was built from, for checking it again. ``None`` for what no longer exists.
    sources: Callable[[list[str]], list]
    advise: Callable[[Facts], Advice]
    # By the built-in planner.
    build: Callable[[Advice, list[WeekEntry], random.Random], Built]
    # By the heavy model: what to ask, and what is usable of the answer, if anything is.
    ask: Callable[[Advice, list[WeekEntry], object], Request | None]
    read: Callable[[dict, Advice, list[WeekEntry], random.Random], Built | None]


def _advise_activity(facts: Facts) -> Advice:
    limits = activity_limits(facts)
    stops = limits.stops or activity.time_stops(facts)
    lighter = (activity.LIGHTER_WEEK,) if activity.pace_for(facts).lighter else ()
    return Advice(facts, limits, stops, limits.notes + lighter)


def _advise_nutrition(facts: Facts) -> Advice:
    limits = nutrition_limits(facts)
    target = targets.daily_target(facts)
    notes = limits.notes
    extra = nutrition.extra_slots(facts, limits, target if isinstance(target, targets.Target) else None)
    if extra and not limits.stops:
        names = ' and '.join(MealEntry.Slot(slot).label.lower() for slot in extra)
        notes += (f'Your usual meals would leave you short of your daily target, so we also suggest: {names}.',)
    return Advice(facts, limits, limits.stops, notes, target)


def _own_days(own) -> dict[int, activity.Own]:
    days: dict[int, activity.Own] = {}
    for entry in own:
        mine = days.get(entry.day, activity.Own(0))
        kind = activity.KIND_OF.get(entry.activity)
        days[entry.day] = activity.Own(
            mine.minutes + entry.minutes, mine.kinds | ({kind} if kind else frozenset()),
            mine.hard or entry.effort == HARD,
            mine.titles + ((entry.title,) if kind == 'strength' else ()),
        )
    return days


def _build_activity(advice: Advice, own, rng) -> Built:
    return Built(activity.build_week(advice.facts, advice.limits, _own_days(own), rng))


def _ask_activity(advice: Advice, own, user) -> Request | None:
    today = timezone.localdate(timezone=advice.facts.zone())
    return ai_activity.ask(advice.facts, advice.limits, _own_days(own), progress.lifted(user, today))


def _read_activity(answer: dict, advice: Advice, own, rng) -> Built | None:
    week, replaced = ai_activity.week_from(answer, advice.facts, advice.limits, _own_days(own), rng)
    return Built(week, replaced=replaced) if week else None


def _own_meals(own) -> dict[tuple[int, str], int | None]:
    theirs: dict[tuple[int, str], int | None] = {}
    for entry in own:
        at = (entry.day, entry.slot)
        known = theirs.get(at, 0)
        theirs[at] = None if known is None or entry.calories is None else known + entry.calories
    return theirs


def _target(advice: Advice) -> targets.Target | None:
    return advice.target if isinstance(advice.target, targets.Target) else None


def _build_nutrition(advice: Advice, own, rng, chosen=None) -> Built:
    week, gaps = nutrition.build_week(
        advice.facts, advice.limits, _own_meals(own), rng, _target(advice), chosen)
    return Built(week, tuple(gaps))


def _ask_nutrition(advice: Advice, own, user) -> Request | None:
    had = MealEntry.objects.filter(user=user, source=SUGGESTED).values_list('title', flat=True)
    return ai_meals.ask(advice.facts, advice.limits, _target(advice), _own_meals(own), had)


def _read_nutrition(answer: dict, advice: Advice, own, rng) -> Built | None:
    places = ai_meals.places_to_fill(advice.facts, advice.limits, _target(advice), _own_meals(own))
    chosen = ai_meals.dishes_from(answer, advice.facts, advice.limits, places)
    if not chosen:
        return None
    built = _build_nutrition(advice, own, rng, chosen)
    return Built(built.week, built.gaps, replaced=len(places) - len(chosen))


ACTIVITY = Part(
    PlannerRun.Part.ACTIVITY, ActivityEntry, lambda keys: [ITEMS.get(key) for key in keys],
    _advise_activity, _build_activity, _ask_activity, _read_activity,
)
NUTRITION = Part(
    PlannerRun.Part.NUTRITION, MealEntry, nutrition.meals_in,
    _advise_nutrition, _build_nutrition, _ask_nutrition, _read_nutrition,
)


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
        said = ('title', 'details', 'exercises') if isinstance(entry, ActivityEntry) else ('title', 'details')
        if any(getattr(entry, name) != values[name] for name in said):
            entry.built_from = []  # no longer the library's words, so there is nothing to re-check
        if (
            isinstance(entry, MealEntry) and entry.is_suggested and entry.title != values['title']
            and all(getattr(entry, name) == values[name] for name in _NUMBERS)
        ):
            values = {**values, **dict.fromkeys(_NUMBERS)}  # they were worked out for the old meal
        for name, value in values.items():
            setattr(entry, name, value)
        entry.source = ADDED
        entry.save()


def generate(user, part: Part, rng: random.Random | None = None) -> Outcome:
    """Suggest the rest of the week, around what the person has added. Replaces the previous
    suggestions, unless there is nothing (better) to replace them with."""
    rng = rng or random.Random()
    if not llm.has_heavy_model():
        return _save(user, part, rng)
    try:
        with _one_at_a_time(user):
            advice = part.advise(Facts.of(user))
            question = None if advice.stops else part.ask(advice, _own(user, part), user)
            run = question and runs.begin(user, part.key)
    except runs.Busy:
        return Outcome(trouble=BUSY)
    except runs.EnoughToday:
        return _save(user, part, rng, trouble=ENOUGH)
    if not run:  # nothing to ask: the built-in planner knows what to say about that
        return _save(user, part, rng)
    try:
        written = llm.write_json(question.messages, name=question.name, schema=question.schema)
    except llm.ProviderError as error:
        runs.fail(run, str(error), error.tokens)
        return _save(user, part, rng, trouble=NO_ANSWER)
    except Exception:
        runs.fail(run, 'InternalError')
        raise
    if not runs.finish(run, written.tokens):  # given up on, and perhaps another one is out
        return Outcome(trouble=BUSY)
    return _save(user, part, rng, answer=written.data)


def _save(user, part: Part, rng, *, answer: dict | None = None, trouble: str = '') -> Outcome:
    """Put a week together and store it: from the heavy model's answer if it is usable."""
    with _one_at_a_time(user):
        advice = part.advise(Facts.of(user))
        if advice.stops:
            return Outcome(stops=advice.stops)
        own, built = _own(user, part), None
        if answer is not None:
            built = part.read(answer, advice, own, rng)
            trouble = '' if built else NO_ANSWER
            logger.info(
                'wellness.week.planned part=%s suggested=%d replaced=%d',
                part.key, len(built.week) if built else 0, built.replaced if built else 0,
            )
        if trouble and _still_good(user, part, advice):
            return Outcome(trouble=trouble, kept=True)
        built = built or part.build(advice, own, rng)
        if not built.week:
            return Outcome(gaps=built.gaps, full=bool(own) and not built.gaps)
        clear_suggestions(user, part)
        part.model.objects.bulk_create(part.model(user=user, source=SUGGESTED, **values) for values in built.week)
    return Outcome(suggested=len(built.week), gaps=built.gaps, trouble=trouble)


def _own(user, part: Part) -> list[WeekEntry]:
    return list(part.model.objects.filter(user=user, source=ADDED))


def _still_good(user, part: Part, advice: Advice) -> bool:
    """Whether what was suggested before is worth keeping over a week from the built-in planner."""
    there = part.model.objects.filter(user=user, source=SUGGESTED)
    return bool(there) and all(still_fits(entry, part, advice) for entry in there)


def clear_suggestions(user, part: Part) -> int:
    return part.model.objects.filter(user=user, source=SUGGESTED).delete()[0]


def forget_body_data(user) -> None:
    """For an under-18 answer: suggestions were made from the answers being erased, and the
    logs of measurements and lifted weights are body data. What the person added to their
    week themselves is theirs."""
    for part in (ACTIVITY, NUTRITION):
        clear_suggestions(user, part)
    for log in (BodyMeasurement, LiftEntry):
        log.objects.filter(user=user).delete()


def still_fits(entry: WeekEntry, part: Part, advice: Advice) -> bool:
    """Whether we would still suggest this today. A profile changes after a week was made: a
    new allergy or injury must show on what is already there, not only on the next one."""
    if not entry.built_from:
        return True
    return not advice.limits.stops and all(
        source is not None and advice.limits.allows(source) for source in part.sources(entry.built_from)
    )
