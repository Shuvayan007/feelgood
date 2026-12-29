"""Putting a week of activity together.

The order matters: how much suits the person (``pace_for``), then what kinds of session, then
which day each goes on, then the session itself from what the safety limits, their equipment
and their dislikes leave. Nothing is suggested on a day that already has something of theirs, and
what they already do counts towards the week, so a suggestion fills gaps instead of piling on.
"""
from __future__ import annotations

import itertools
import random
from collections import Counter
from dataclasses import dataclass

from onboarding.catalog.types import DAYS

from .activity_library import (
    ALL_MOVES, ALL_SESSIONS, GENTLE, GYM_EQUIPMENT, HARD, MODERATE, Item, Move, Session,
)
from .facts import Facts
from .rules import ActivityLimits, Stop

SHORTEST = 10  # minutes; less than this is not worth planning
KINDS = ('strength', 'cardio', 'mobility')
KIND_OF = {
    'walking': 'cardio', 'running': 'cardio', 'cycling': 'cardio', 'swimming': 'cardio', 'hiit': 'cardio',
    'dance': 'cardio', 'hiking': 'cardio', 'team_sports': 'cardio', 'racket_sports': 'cardio',
    'martial_arts': 'cardio', 'strength_training': 'strength', 'bodyweight_exercises': 'strength',
    'yoga': 'mobility', 'pilates': 'mobility', 'stretching_mobility': 'mobility',
}
# How a week leans for each thing people said they want to work on.
_LEAN = {
    'lose_body_fat': (2, 3, 1), 'build_muscle': (3, 1, 1), 'get_stronger': (3, 1, 1),
    'improve_endurance': (1, 3, 1), 'improve_mobility': (1, 1, 3), 'general_fitness': (2, 2, 1),
    'eat_healthier': (1, 2, 1), 'more_energy': (1, 2, 2), 'sport_performance': (2, 2, 1),
    'build_routine': (1, 2, 1), 'healthy_weight_gain': (3, 1, 1),
}
_LEVELS = {'sedentary': 0, 'lightly_active': 1, 'moderately_active': 2, 'very_active': 3}
_SKILLS = {'new_to_exercise': 0, 'returning_after_a_break': 1, 'some_experience': 2, 'experienced': 3}
# A strength session covers these first, in this order, and then adds from the others.
_MAIN_PATTERNS, _MORE_PATTERNS = ('squat', 'push', 'pull', 'hinge', 'core'), ('legs', 'arms')
_DOSES = {
    'reps': ('8', '10', '10 to 12', '8 to 12'),
    'each': ('6 each side', '8 each side', '10 each side', '10 each side'),
    'hold': ('15 seconds', '20 seconds', '30 seconds', '40 seconds'),
}
_TIMES = ('early_morning', 'morning', 'midday', 'afternoon', 'evening', 'late_evening')
_HOT_TIMES = frozenset({'midday', 'afternoon'})
LIGHTER_WEEK = 'A lighter week, because of what you told us about sleep, stress or feeling tired between workouts.'
NO_DAY = Stop(
    f'You told us you have less than {SHORTEST} minutes on every day of the week, so there is nowhere to put anything.',
    'schedule.weekly_availability',
)
NO_HOURS = Stop(
    'You told us you have no hours in the week for your goals, so there is nowhere to put anything.',
    'schedule.weekly_hours_budget',
)


@dataclass(frozen=True)
class Pace:
    """How much suits someone, before looking at their diary or at the safety limits."""

    sessions: int         # in the whole week, counting what they already do
    minutes: int
    usual: int            # the effort most sessions have
    effort: int           # the hardest a session gets
    hard_sessions: int
    skill: int
    lighter: bool
    older: bool


@dataclass(frozen=True)
class Own:
    """What someone already has on one day."""

    minutes: int
    kinds: frozenset[str] = frozenset()
    hard: bool = False


def time_stops(facts: Facts) -> tuple[Stop, ...]:
    """The reason there is no time to plan in, if there is one."""
    diary = facts.value('schedule.weekly_availability') or {}
    if not any(minutes >= SHORTEST for minutes in diary.values()):
        return (NO_DAY,)
    if facts.value('schedule.weekly_hours_budget', 168) * 60 < SHORTEST:
        return (NO_HOURS,)
    return ()


def pace_for(facts: Facts) -> Pace:
    level = _LEVELS.get(facts.value('activity.current_level'), 0)
    skill = _SKILLS.get(facts.value('activity.training_history'), level)
    if level == 0:
        skill = min(skill, 1)  # whatever they once did, they are starting again
    lighter = (
        facts.value('activity.recovery') == 'often_tired'
        or facts.value('habits.sleep_quality') == 'poor'
        or facts.value('habits.stress_level') == 'very_high'
    )
    older = facts.value('body.age_range') == '55+'

    sessions = (3, 4, 5, 6)[level]
    now = facts.value('activity.sessions_per_week_now')
    if now is not None:
        sessions = min(sessions, now + 2)  # not too much more than they do today
    rest = facts.value('activity.rest_days_per_week')
    if rest is not None:
        sessions = min(sessions, 7 - rest)
    if lighter:
        sessions -= 1
    ready_for_hard = level >= 2 and skill >= 2 and not lighter and not (older and level < 3)
    return Pace(
        sessions=max(sessions, 2), minutes=(20, 30, 40, 50)[level],
        usual=GENTLE if level == 0 or skill == 0 else MODERATE,
        effort=HARD if ready_for_hard else MODERATE,
        hard_sessions=(0, 0, 1, 2)[level] if ready_for_hard else 0,
        skill=skill, lighter=lighter, older=older,
    )


def build_week(facts: Facts, limits: ActivityLimits, own: dict[int, Own], rng: random.Random) -> list[dict]:
    """The sessions to suggest, as values for ``ActivityEntry``. Empty when there is no room."""
    pace = pace_for(facts)
    options = _Options(facts, limits, pace)
    kinds = [kind for kind in KINDS if options.can_do(kind)]
    free, count, target = _room(facts, pace, own)
    if not count or not kinds:
        return []
    wanted = _choose_kinds(facts, pace, count, kinds, own, rng)
    plan = _rest_after_strength(_spread(wanted, free, target, own, rng), kinds, own)
    times = _times(facts, limits)

    hard_days = {day for day, mine in own.items() if mine.hard}
    hard_left = pace.hard_sessions - len(hard_days)
    week = []
    for day, kind in plan.items():
        hard_ok = hard_left > 0 and not {(day - 1) % 7, (day + 1) % 7} & hard_days
        minutes = max(SHORTEST, min(target, free[day]) // 5 * 5)
        entry = options.session(kind, minutes, hard_ok, rng)
        if entry['effort'] == HARD:
            hard_left -= 1
            hard_days.add(day)
        week.append({'day': day, 'time_of_day': rng.choice(times) if times else '', **entry})
    return week


# ── how much room there is ──────────────────────────────────────

def _room(facts, pace, own) -> tuple[dict[int, int], int, int]:
    """The minutes on each day that is free, how many sessions to add, and how long each should be."""
    diary = facts.value('schedule.weekly_availability') or {}
    free = {
        i: diary[name] for i, name in enumerate(DAYS)
        if diary.get(name, 0) >= SHORTEST and i not in own
    }
    count, target = max(0, min(pace.sessions - len(own), len(free))), pace.minutes
    hours = facts.value('schedule.weekly_hours_budget')
    if hours is not None:
        left = max(0, int(hours * 60) - sum(mine.minutes for mine in own.values()))
        count = min(count, left // SHORTEST)
        target = min(target, left // max(count, 1))
    return free, count, target


# ── what kind of session ────────────────────────────────────────

def _choose_kinds(facts, pace, count, possible, own, rng) -> list[str]:
    """Fill the biggest gaps between how the week should lean and what is already in it."""
    lean = Counter()
    for rank, focus in enumerate(facts.items('goals.focus_areas')):
        for kind, share in zip(KINDS, _LEAN.get(focus, (1, 1, 1))):
            lean[kind] += share * (3 - rank)
    for activity in facts.items('activity.preferred_activities'):
        if activity in KIND_OF:
            lean[KIND_OF[activity]] += 1
    if pace.older:
        lean['mobility'] += 3
    weights = {kind: lean[kind] or 1 for kind in possible}

    have = Counter(kind for mine in own.values() for kind in mine.kinds)
    total, chosen = count + sum(have.values()), []
    scale = sum(weights.values())
    for _ in range(count):
        room = [k for k in possible if k != 'strength' or have[k] < 3] or possible
        gap = {k: weights[k] / scale * total - have[k] for k in room}
        kind = max(room, key=lambda k: (round(gap[k], 6), k != 'mobility', rng.random()))
        have[kind] += 1
        chosen.append(kind)
    return chosen


# ── which day each goes on ──────────────────────────────────────

def _in_a_row(days: set[int]) -> int:
    """How many of these days are followed by another. The week repeats, so Sunday can be too."""
    return sum((day + 1) % 7 in days for day in days)


def _strength_days(own) -> set[int]:
    return {day for day, mine in own.items() if 'strength' in mine.kinds}


def _spread(wanted, free, target, own, rng) -> dict[int, str]:
    """The best day for each session: first of all no strength work on two days in a row, then
    days with enough time that leave some rest in between."""
    theirs = _strength_days(own)

    def strength_in_a_row(days, kinds):
        return _in_a_row(theirs | {day for day, kind in zip(days, kinds) if kind == 'strength'})

    def worth(days):
        useful = sum(min(target, free[day]) for day in days) / target
        return useful - 0.35 * _in_a_row({*days, *own})

    orders = sorted(set(itertools.permutations(wanted)))
    plans = list(itertools.product(itertools.combinations(free, len(wanted)), orders))
    rng.shuffle(plans)
    days, kinds = max(plans, key=lambda plan: (-strength_in_a_row(*plan), worth(plan[0])))
    return dict(zip(days, kinds))


def _rest_after_strength(plan, possible, own) -> dict[int, str]:
    """Where the week is too full to keep strength days apart, something else takes the place."""
    strength = _strength_days(own)
    others = [kind for kind in possible if kind != 'strength']
    have = Counter(plan.values())
    have.update(kind for mine in own.values() for kind in mine.kinds)
    rested = {}
    for day, kind in plan.items():
        if kind == 'strength' and {(day - 1) % 7, (day + 1) % 7} & strength:
            if not others:
                continue
            kind = min(others, key=lambda other: have[other])
            have[kind] += 1
        if kind == 'strength':
            strength.add(day)
        rested[day] = kind
    return rested


def _times(facts, limits) -> list[str]:
    times = [t for t in facts.items('schedule.preferred_times') if t in _TIMES]
    if limits.cool:
        times = [t for t in times if t not in _HOT_TIMES] or ['early_morning']
    return times


# ── the sessions ────────────────────────────────────────────────

class _Options:
    """The part of the library this person can use, and what has been used so far this week."""

    def __init__(self, facts: Facts, limits: ActivityLimits, pace: Pace):
        self.pace = pace
        self.liked = set(facts.items('activity.preferred_activities'))
        disliked = set(facts.items('activity.disliked_activities'))
        # Nobody said where they can be active: assume home and outdoors, and no equipment.
        places = set(facts.items('environment.locations')) or {'home', 'outdoors'}
        have = places | set(facts.items('environment.equipment'))
        if 'gym' in places:
            have |= GYM_EQUIPMENT
        practical = facts.items('environment.practical_constraints')
        quiet, cramped = 'need_quiet' in practical, 'limited_space' in practical

        def fits(item):
            return limits.allows(item) and item.effort <= pace.effort and item.skill <= pace.skill

        self.sessions = [
            s for s in ALL_SESSIONS
            if fits(s) and s.activity not in disliked
            and (not s.where or s.where & have)
            and (not s.only_if_liked or s.activity in self.liked)
            # Noise and space only matter for what is done at home.
            and (s.where or not (quiet and s.noisy or cramped and s.roomy))
        ]
        self.moves = [
            m for m in ALL_MOVES
            if fits(m) and all(group & have for group in m.equipment)
            and ('strength_training' if m.equipment else 'bodyweight_exercises') not in disliked
            and not (cramped and m.roomy)
        ]
        self.seated = limits.seated
        self.used: Counter = Counter()

    def can_do(self, kind: str) -> bool:
        if kind == 'strength':
            return sum(m.effort < HARD for m in self.moves) >= 3
        return any(s.kind == kind and s.effort < HARD for s in self.sessions)

    def session(self, kind: str, minutes: int, hard_ok: bool, rng) -> dict:
        if kind == 'strength':
            return self._strength(minutes, hard_ok, rng)
        pool = [s for s in self.sessions if s.kind == kind and (hard_ok or s.effort < HARD)]

        def liking(s: Session) -> float:
            return self._suits(s, 0.5) * (4 if s.activity in self.liked else 1) * (2 if s.effort == self.pace.usual else 1)

        chosen: Session = self._pick(pool, rng, liking)
        self.used[chosen.key] += 1
        return {
            'activity': chosen.activity, 'title': chosen.name, 'minutes': min(minutes, chosen.longest),
            'effort': chosen.effort, 'details': chosen.how, 'built_from': [chosen.key],
        }

    def _suits(self, item: Item, drop: float) -> float:
        """Lower, by ``drop`` for every step, the easier it is than what they are used to."""
        return drop ** (self.pace.skill - item.skill)

    def _pick(self, pool, rng, liking):
        """A random choice that prefers what fits best and what has not been used yet."""
        if not self.seated:  # for someone who sits to exercise the stand-ins are the real thing
            pool = [i for i in pool if not i.fallback] or [i for i in pool if not i.seated] or pool
        pool = [i for i in pool if self.pace.skill <= i.up_to] or pool
        weights = [liking(item) * 0.3 ** self.used[item.key] for item in pool]
        return rng.choices(pool, weights)[0]

    def _strength(self, minutes: int, hard_ok: bool, rng) -> dict:
        pool = [m for m in self.moves if hard_ok or m.effort < HARD]
        wanted = 3 if minutes < 20 else 4 if minutes < 30 else 5 if minutes < 40 else 6

        def liking(move: Move) -> float:
            return self._suits(move, 0.25) * (2 if move.equipment else 1)  # make use of what they have

        chosen: list[Move] = []
        patterns = [*_MAIN_PATTERNS, *rng.sample(_MORE_PATTERNS, 2)]
        for pattern in patterns * 2:  # a second round, in case something ruled out a whole pattern
            candidates = [m for m in pool if m.pattern == pattern and m not in chosen]
            if candidates and len(chosen) < wanted:
                chosen.append(self._pick(candidates, rng, liking))
        self.used.update(m.key for m in chosen)

        # About a minute and a half per set with its rest, after warming up and before slowing down.
        sets = max(1, min(3 if self.pace.skill >= 2 else 2, int((minutes - 8) / (1.5 * len(chosen)))))
        lines = [f'Warm up with {5 if minutes >= 20 else 3} easy minutes.']
        lines += [f'{m.name}: {sets} \u00d7 {_DOSES[m.dose][self.pace.skill]}' for m in chosen]
        if any(m.equipment for m in chosen):
            lines.append('Choose a weight or band you could manage for 2 or 3 more repetitions.')
        lines.append('Rest for about a minute between sets, and finish with a few easy minutes.')
        return {
            'activity': 'strength_training' if any(m.equipment for m in chosen) else 'bodyweight_exercises',
            'title': _strength_title(chosen), 'minutes': minutes, 'effort': max(m.effort for m in chosen),
            'details': '\n'.join(lines), 'built_from': [m.key for m in chosen],
        }


def _strength_title(moves: list[Move]) -> str:
    patterns = {m.pattern for m in moves}
    lower, upper = patterns & {'squat', 'hinge', 'legs'}, patterns & {'push', 'pull', 'arms'}
    if all(m.seated for m in moves):
        return 'Seated strength'
    if lower and upper:
        return 'Full-body strength'
    return 'Upper-body strength' if upper else 'Lower-body and core strength'
