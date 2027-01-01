"""Asking the heavy model for a week, one at a time and not too often.

Every request takes a minute or more and is paid for. So a second press of "Generate" while the
first is still out asks for nothing, and there is a limit to how many weeks one person can ask for
in a day (``WELLNESS_AI_WEEKS_PER_DAY``). The database enforces the first rule with a partial unique
index, so it holds across processes. A request whose process died is found unfinished long after
it should have been, and stops counting.
"""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import PlannerRun

RUNNING, DONE, FAILED = PlannerRun.Status.RUNNING, PlannerRun.Status.DONE, PlannerRun.Status.FAILED
# Failures that are paid for all the same: the model was still thinking, or what it wrote was of no
# use. With any other, it never got to work.
_PAID_FOR = ('APITimeoutError', 'Interrupted', 'Incomplete', 'Refused', 'NotJSON')


class Busy(Exception):
    """This person's week is being planned already."""


class EnoughToday(Exception):
    """This person has asked for as many weeks as one can in a day."""


def _lost_before(now):
    return now - timedelta(seconds=settings.AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS + 60)


def begin(user, part: str) -> PlannerRun:
    """Start a request. Commit this before making it, so that everyone can see it is out."""
    now = timezone.now()
    mine = PlannerRun.objects.filter(user=user)
    mine.filter(part=part, status=RUNNING, started_at__lt=_lost_before(now)).update(
        status=FAILED, error_code='Interrupted', finished_at=now,
    )
    if mine.filter(part=part, status=RUNNING).exists():
        raise Busy
    paid_for = ~Q(status=FAILED) | Q(error_code__in=_PAID_FOR)
    if mine.filter(paid_for, started_at__gt=now - timedelta(days=1)).count() >= settings.WELLNESS_AI_WEEKS_PER_DAY:
        raise EnoughToday
    try:
        with transaction.atomic():
            return PlannerRun.objects.create(user=user, part=part)
    except IntegrityError:  # another request got in between (SQLite has no row locks)
        raise Busy from None


def finish(run: PlannerRun, tokens: int | None) -> bool:
    """An answer came back. False when this request had been given up on in the meantime."""
    return _close(run, status=DONE, tokens=tokens)


def fail(run: PlannerRun, code: str, tokens: int | None = None) -> bool:
    return _close(run, status=FAILED, error_code=code[:40], tokens=tokens)


def _close(run: PlannerRun, **changes) -> bool:
    return bool(
        PlannerRun.objects.filter(pk=run.pk, status=RUNNING).update(finished_at=timezone.now(), **changes)
    )


def in_flight(user, part: str) -> PlannerRun | None:
    return PlannerRun.objects.filter(
        user=user, part=part, status=RUNNING, started_at__gte=_lost_before(timezone.now()),
    ).first()
