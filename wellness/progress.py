"""What someone logs as they go: body measurements, and the weights they lift.

Both are histories of dated entries. ``Trend`` and ``Lift`` sum them up, for the pages and for
anything later that wants to adjust meals or training to how it is going: read them from here
rather than from the tables, so that it means the same everywhere.

The newest body weight is also the profile's weight answer. Every change to the log keeps the
two in step, so there is one current weight for everyone who reads the profile
(``docs/profile-contract.md``).
"""
from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import transaction
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from django.utils import timezone

from core.models import UserProfile
from onboarding.models import ProfileAnswer
from onboarding.services import ProfileService

from . import units
from .exercises import key_of
from .models import BodyMeasurement, LiftEntry
from .suggest.activity_library import ALL_MOVES

WEIGHT_FIELD = 'body.weight_kg'
_Source = ProfileAnswer.Source


# ── body measurements ───────────────────────────────────────────

@dataclass(frozen=True)
class Trend:
    """How one measurement has moved: its (date, value) points, newest first, at least one."""

    points: tuple[tuple[date, Decimal], ...]

    @property
    def latest(self) -> Decimal:
        return self.points[0][1]

    @property
    def since_first(self) -> Decimal:
        return self.latest - self.points[-1][1]

    @property
    def past_month(self) -> Decimal | None:
        """Against the value from four weeks before the latest, when there is one that old."""
        month_ago = self.points[0][0] - timedelta(days=28)
        return next((self.latest - value for on, value in self.points if on <= month_ago), None)

    @property
    def week_average(self) -> Decimal:
        """Of the seven days up to the latest: steadier than any single reading."""
        week = [value for on, value in self.points if on > self.points[0][0] - timedelta(days=7)]
        return (sum(week) / len(week)).quantize(Decimal('0.1'))


def body_history(user) -> list[BodyMeasurement]:
    return list(BodyMeasurement.objects.filter(user=user))


def trend(history: list[BodyMeasurement], measurement: str) -> Trend | None:
    """``measurement`` is ``weight_kg`` or ``waist_cm``. ``None`` when it was never logged."""
    points = tuple((e.date, getattr(e, measurement)) for e in history if getattr(e, measurement) is not None)
    return Trend(points) if points else None


def log_body(
    user, on: date, *, weight_kg: float | None = None, waist_cm: float | None = None, note: str = '',
) -> tuple[BodyMeasurement, bool]:
    """Record measurements for a date. What is left out keeps what that date already had, so
    weight and waist can be logged at different times of the day. Returns the entry and whether
    it is new."""
    given = {
        name: Decimal(str(round(value, 1)))
        for name, value in (('weight_kg', weight_kg), ('waist_cm', waist_cm)) if value is not None
    }
    if note:
        given['note'] = note
    with _current_weight_kept(user):
        return BodyMeasurement.objects.update_or_create(user=user, date=on, defaults=given)


def remove_body(entry: BodyMeasurement) -> None:
    with _current_weight_kept(entry.user):
        entry.delete()


@contextmanager
def _current_weight_kept(user):
    """Make a change to the log, then bring the profile's weight up to date with it.

    One change at a time, under the lock profile edits take. The profile only follows when the
    change moves the newest weight: filling in an older date must not undo a later correction
    made on the profile page.
    """
    with transaction.atomic():
        UserProfile.objects.get_or_create(user=user)
        profile = UserProfile.objects.select_for_update().get(user=user)
        before = _newest_weight(user)
        yield
        after = _newest_weight(user)
        if before == after:
            return
        answer = ProfileAnswer.objects.filter(user=user, field_id=WEIGHT_FIELD, status='confirmed').first()
        from_log = bool(answer and before and Decimal(str(answer.value)) == before[1])
        service = ProfileService(user)
        if after is None:
            if from_log:  # the last entry went, a typo say: it should not linger in the profile
                service.clear(WEIGHT_FIELD, source=_Source.PROFILE_EDIT)
        elif answer is None or from_log or after[0] >= _day_of(answer.confirmed_at, profile.timezone):
            service.answer(WEIGHT_FIELD, float(after[1]), unit='kg', source=_Source.PROFILE_EDIT)


def _newest_weight(user) -> tuple[date, Decimal] | None:
    return BodyMeasurement.objects.filter(
        user=user, weight_kg__isnull=False,
    ).values_list('date', 'weight_kg').first()


def _day_of(moment, zone_name: str) -> date:
    try:
        zone = ZoneInfo(zone_name or 'UTC')
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo('UTC')
    return timezone.localtime(moment, zone).date()


# ── weights lifted ──────────────────────────────────────────────

@dataclass(frozen=True)
class Lift:
    """Everything logged for one exercise, newest first, at least one entry."""

    entries: tuple[LiftEntry, ...]

    @property
    def latest(self) -> LiftEntry:
        return self.entries[0]

    @property
    def comparable(self) -> tuple[LiftEntry, ...]:
        """The entries counted the way the latest one is: 20 kg in each hand is not less than
        40 kg on a bar, so they never go on one line."""
        return tuple(e for e in self.entries if _counted(e) == _counted(self.latest))

    @property
    def previous(self) -> LiftEntry | None:
        return self.before(self.latest)

    @property
    def first(self) -> LiftEntry | None:
        """Where the latest way of counting started, unless that is the latest entry itself."""
        return self.comparable[-1] if len(self.comparable) > 1 else None

    @property
    def best(self) -> LiftEntry:
        return max(self.comparable, key=lambda e: (e.weight_kg or 0, e.reps or 0))

    def before(self, entry: LiftEntry) -> LiftEntry | None:
        """The last time before ``entry`` that was counted the same way."""
        return next((e for e in self.entries if e.date < entry.date and _counted(e) == _counted(entry)), None)


def _counted(entry: LiftEntry) -> tuple[str, bool]:
    return entry.load, entry.weight_kg is None


def lifts(user) -> list[Lift]:
    """Every exercise with something logged, the most recently done first."""
    by_key: dict[str, list[LiftEntry]] = {}
    for entry in LiftEntry.objects.filter(user=user):
        by_key.setdefault(entry.key, []).append(entry)
    return [Lift(tuple(entries)) for entries in by_key.values()]


def lift(user, exercise: str) -> Lift | None:
    entries = tuple(LiftEntry.objects.filter(user=user, key=key_of(exercise)))
    return Lift(entries) if entries else None


def latest_lifts(user, exercises: Iterable[str]) -> dict[str, LiftEntry]:
    """The newest entry for each of these exercises that has one, by ``key_of``."""
    newest_first = Window(RowNumber(), partition_by=F('key'), order_by=F('date').desc())
    entries = LiftEntry.objects.filter(user=user, key__in={key_of(name) for name in exercises})
    return {entry.key: entry for entry in entries.annotate(nth=newest_first).filter(nth=1)}


def lifted(user, today: date) -> dict[str, dict]:
    """How it is going with each exercise of the library that was logged, by its key there. This is
    what the heavy model is told (``suggest/ai_activity.py``), so it has our names for exercises
    and not the ones somebody typed."""
    keys = {key_of(move.name): move.key for move in ALL_MOVES}
    return {keys[lift.latest.key]: {
        'latest': units.lift(lift.latest, imperial=False),
        'since_last_time': units.lift_change(lift.latest, lift.previous, imperial=False) or 'logged once',
        'since_the_first_time': units.lift_change(lift.latest, lift.first, imperial=False) or 'logged once',
        'times_logged': len(lift.comparable), 'weeks_ago': (today - lift.latest.date).days // 7,
    } for lift in lifts(user) if lift.latest.key in keys}


def log_lifts(user, on: date, sets: list[dict]) -> None:
    """Record the heaviest set of each exercise on a date: ``exercise``, ``weight_kg``, ``load``
    and ``reps``. Logging an exercise again for the same date replaces it."""
    with transaction.atomic():
        for done in sets:
            weight = done['weight_kg']
            LiftEntry.objects.update_or_create(user=user, key=key_of(done['exercise']), date=on, defaults={
                'exercise': done['exercise'], 'load': done['load'], 'reps': done['reps'],
                'weight_kg': None if weight is None else Decimal(str(round(weight, 2))),
            })
