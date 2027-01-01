"""Putting a week of activity together.

The order matters: how much suits the person (``pace_for``), then what kinds of session (a
lifting week is split into named sessions, ``splits``), then which day each goes on, then the
session itself from what the safety limits, their equipment and their dislikes leave. Nothing
is suggested on a day that already has something of theirs, and what they already do counts
towards the week, so a suggestion fills gaps instead of piling on.
"""
from __future__ import annotations

import itertools
import random
from collections import Counter
from dataclasses import dataclass

from onboarding.catalog.types import DAYS

from . import splits
from .activity_library import (
    ALL_MOVES, ALL_SESSIONS, GENTLE, GYM_EQUIPMENT, HARD, MODERATE, Item, Session,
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
# Goals that lifting serves first: with the equipment for it, the week is built around a split.
_LIFTING_GOALS = frozenset({'build_muscle', 'get_stronger', 'healthy_weight_gain'})
_LIFTING_DAYS = (2, 3, 4, 5)       # by activity level
LONG_DAY = 80                      # minutes a day needs for a run and lifting both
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
    level: int


@dataclass(frozen=True)
class Own:
    """What someone already has on one day."""

    minutes: int
    kinds: frozenset[str] = frozenset()
    hard: bool = False
    titles: tuple[str, ...] = ()     # of their strength sessions
    trains: frozenset[str] | None = None   # where that is known exactly

    @property
    def muscles(self) -> frozenset[str]:
        """What their own lifting that day trains. Unnamed, it counts as everything."""
        if self.trains is not None:
            return self.trains
        if 'strength' not in self.kinds:
            return frozenset()
        return frozenset().union(*(splits.muscles_named(t) for t in self.titles)) or splits.ALL_MUSCLES


@dataclass(frozen=True)
class Planned:
    """A session to put on a day, before its details are chosen."""

    kind: str                        # strength, cardio or mobility
    rank: int                        # the order in the week it reads best in
    template: splits.Template | None = None
    run: str = ''                    # 'short' or 'long' for a runner with two runs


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
        skill=skill, lighter=lighter, older=older, level=level,
    )


def build_week(facts: Facts, limits: ActivityLimits, own: dict[int, Own], rng: random.Random) -> list[dict]:
    """The sessions to suggest, as values for ``ActivityEntry``. Empty when there is no room."""
    pace = pace_for(facts)
    options = Options(facts, limits, pace)
    free, count, target = room(facts, pace, own)
    if not count:
        return []
    bundles = _bundles(facts, pace, options, free, count, own, rng)
    if not bundles:
        return []
    if any(len(bundle) > 1 for bundle in bundles):
        target = min(target, _minutes_each(facts, own, len(bundles) + 1, target))
    plan = _rest_after_strength(_spread(bundles, free, target, own, rng), options, own)
    times = times_for(facts, limits)

    hard_days = {day for day, mine in own.items() if mine.hard}
    hard_left = pace.hard_sessions - len(hard_days)
    week = []
    for day, bundle in sorted(plan.items()):
        run_minutes = 0
        # A run goes first, so that the lifting gets the time that is left.
        for planned in sorted(bundle, key=lambda p: p.kind == 'strength'):
            available = max(SHORTEST, min(target, free[day] - run_minutes) // 5 * 5)
            if planned.kind == 'strength':
                entry = options.lift(planned.template, available, rng)
            else:
                hard_ok = hard_left > 0 and not {(day - 1) % 7, (day + 1) % 7} & hard_days
                if planned.run == 'long' and facts.value('schedule.weekly_hours_budget') is None:
                    longest = 45 if len(bundle) > 1 else 60
                    available = max(SHORTEST, min(max(45, target), free[day], longest) // 5 * 5)
                entry = options.session(planned, available, hard_ok, rng)
                if entry['effort'] == HARD:
                    hard_left -= 1
                    hard_days.add(day)
            if len(bundle) > 1 and planned.kind != 'strength':
                run_minutes = entry['minutes']
            week.append({'day': day, 'time_of_day': _time_for(planned, bundle, times, rng), **entry})
    return week


# ── how much room there is ──────────────────────────────────────

def room(facts: Facts, pace: Pace, own: dict[int, Own]) -> tuple[dict[int, int], int, int]:
    """The minutes on each day that is free, how many sessions to add, and how long each should be."""
    diary = facts.value('schedule.weekly_availability') or {}
    free = {
        i: diary[name] for i, name in enumerate(DAYS)
        if diary.get(name, 0) >= SHORTEST and i not in own
    }
    count, target = max(0, min(pace.sessions - len(own), len(free))), pace.minutes
    left = minutes_left(facts, own)
    if left is not None:
        count = min(count, left // SHORTEST)
        target = min(target, left // max(count, 1))
    return free, count, target


def minutes_left(facts: Facts, own: dict[int, Own]) -> int | None:
    """What is left of the hours they have for the week; ``None`` when they set no limit."""
    hours = facts.value('schedule.weekly_hours_budget')
    return None if hours is None else max(0, int(hours * 60) - sum(mine.minutes for mine in own.values()))


def _minutes_each(facts, own, sessions: int, target: int) -> int:
    """How long each of ``sessions`` can be within the hours they have for the week."""
    left = minutes_left(facts, own)
    return target if left is None else left // sessions


# ── the sessions of the week ────────────────────────────────────

def _bundles(facts, pace, options, free, count, own, rng) -> list[tuple[Planned, ...]]:
    """What goes on each active day: usually one session, and a run with lifting later for a
    very active runner who lifts."""
    focus = facts.items('goals.focus_areas')
    have = Counter(kind for mine in own.values() for kind in mine.kinds)
    possible = [kind for kind in KINDS if options.can_do(kind)]
    if not possible:
        return []
    runner = options.can_run
    lifting = (
        'strength' in possible and options.split_capable
        and focus[:1] not in (['improve_endurance'], ['improve_mobility'])
        and bool(_LIFTING_GOALS & set(focus) or 'strength_training' in options.liked)
    )
    double = False
    if lifting:
        strength = max(0, _LIFTING_DAYS[pace.level] - pace.lighter - have['strength'])
        cardio = 2 if pace.level >= 3 and runner or {'improve_endurance', 'lose_body_fat'} & set(focus) else 1
        cardio = max(0, cardio - have['cardio']) if 'cardio' in possible else 0
        mobility = int(
            'mobility' in possible and not have['mobility'] and (pace.older or 'improve_mobility' in focus)
        )
        over = strength + cardio + mobility - count
        if (
            over == 1 and cardio == 2 and options.can_double
            and max(free.values()) >= LONG_DAY and _minutes_each(facts, own, count + 1, SHORTEST) >= SHORTEST
        ):
            double = True
        elif over > 0:  # a second cardio session gives way before a day of lifting does
            strength = min(strength, max(count - min(cardio, 1) - mobility, min(count, 2)))
            cardio = min(cardio, count - strength)
            mobility = min(mobility, count - strength - cardio)
        elif over < 0 and 'cardio' in possible:
            cardio -= over
        kinds = ['strength'] * strength + ['cardio'] * cardio + ['mobility'] * mobility
    else:
        kinds = _choose_kinds(facts, pace, count, possible, own, rng)

    planned = _strength_sessions(kinds.count('strength'), options, have['strength'], own, lifting)
    two_runs = runner and kinds.count('cardio') >= 2
    for i in range(kinds.count('cardio')):
        run = ('short', 'long')[i] if two_runs and i < 2 else ''
        planned.append(Planned('cardio', 10 + i, run=run))
    planned += [Planned('mobility', 20 + i) for i in range(kinds.count('mobility'))]
    bundles = [(p,) for p in planned]
    if double:
        longer = next(b for b in bundles if b[0].run == 'long')
        lifts = [b for b in bundles if b[0].kind == 'strength' and splits.LEGS not in b[0].template.muscles]
        if lifts:
            partner = next((b for name in ('Pull', 'Push') for b in lifts if b[0].template.name == name), lifts[-1])
            bundles = [b for b in bundles if b not in (longer, partner)] + [longer + partner]
    return bundles[:count]


def _strength_sessions(wanted, options, theirs: int, own, lifting: bool) -> list[Planned]:
    """``wanted`` named sessions, skipping the ones their own week already has. A session their
    limits leave too little of is swapped for one that works."""
    if not wanted:
        return []
    if options.seated:
        named = [splits.SEATED]
    else:
        named = splits.SPLITS[min(wanted + theirs, 5)] if lifting else splits.FULL_BODY
    titles = ' '.join(title for mine in own.values() for title in mine.titles).casefold()
    named = [t for t in named if t.name.split(' \u2014 ')[0].casefold() not in titles] or list(named)
    planned = []
    for i in range(wanted):
        template = named[i % len(named)]
        if not options.usable(template):
            template = next((t for t in (*splits.FULL_BODY, splits.ANY) if options.usable(t)), None)
        if template is not None:
            planned.append(Planned('strength', i, template))
    return planned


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


def _muscles(bundle: tuple[Planned, ...]) -> frozenset[str]:
    return frozenset().union(*(p.template.muscles for p in bundle if p.template))


def _spread(bundles, free, target, own, rng) -> dict[int, tuple[Planned, ...]]:
    """The best day for each: first of all never the same muscles on two days in a row, then
    days with enough time, rest in between, and the sessions in the order the split names them."""
    theirs = [frozenset()] * 7
    for day, mine in own.items():
        theirs[day] = mine.muscles
    muscles = [_muscles(b) for b in bundles]

    def clashes(days, order):
        week = list(theirs)
        for day, i in zip(days, order):
            week[day] = muscles[i]
        return sum(bool(week[day] & week[(day + 1) % 7]) for day in range(7))

    def about_days(days):
        """What the choice of days is worth, whatever goes on them."""
        return 0.02 * (5 not in days and 5 not in own) - 0.35 * _in_a_row({*days, *own})

    def worth(days, order):
        useful = sum(min(target * len(bundles[i]), free[day]) / (target * len(bundles[i])) for day, i in zip(days, order))
        ranks = [p.rank for _, i in sorted(zip(days, order)) for p in bundles[i]]
        out_of_order = sum(a > b for a, b in itertools.combinations(ranks, 2) if a // 10 == b // 10)
        starts_with_lifting = any(day == 0 and muscles[i] for day, i in zip(days, order))
        return useful + about_days(days) - 0.05 * out_of_order + 0.01 * starts_with_lifting

    def at_most(days):
        return sum(min(target, free[day]) / target for day in days) + about_days(days) + 0.01

    orders = list(itertools.permutations(range(len(bundles))))
    days_to_try = list(itertools.combinations(free, len(bundles)))
    rng.shuffle(orders)
    rng.shuffle(days_to_try)
    days_to_try.sort(key=at_most, reverse=True)  # stable, so equal choices stay shuffled
    best, best_score = None, (-8, 0.0)
    for days in days_to_try:
        if best_score[0] == 0 and at_most(days) < best_score[1]:
            break  # nothing further down can be better
        for order in orders:
            # A run and lifting on one day need a day with the time for both.
            if any(len(bundles[i]) > 1 and free[day] < LONG_DAY for day, i in zip(days, order)):
                continue
            apart = -clashes(days, order)
            if apart >= best_score[0]:
                score = (apart, worth(days, order))
                if score > best_score:
                    best, best_score = (days, order), score
    return {day: bundles[i] for day, i in zip(*best)}


def _rest_after_strength(plan, options, own) -> dict[int, tuple[Planned, ...]]:
    """Where the week is too full to keep the same muscles apart, something else takes the place."""
    trained = [frozenset()] * 7
    for day, mine in own.items():
        trained[day] = mine.muscles
    others = [kind for kind in ('cardio', 'mobility') if options.can_do(kind)]
    have = Counter(p.kind for bundle in plan.values() for p in bundle)
    have.update(kind for mine in own.values() for kind in mine.kinds)
    rested = {}
    for day, bundle in sorted(plan.items()):
        muscles = _muscles(bundle)
        if muscles & (trained[(day - 1) % 7] | trained[(day + 1) % 7]):
            bundle = tuple(p for p in bundle if p.kind != 'strength')
            if not bundle:
                if not others:
                    continue
                kind = min(others, key=lambda other: have[other])
                have[kind] += 1
                bundle = (Planned(kind, 30),)
        trained[day] = _muscles(bundle)
        rested[day] = bundle
    return rested


def times_for(facts: Facts, limits: ActivityLimits) -> list[str]:
    """The times of day that suit them, in no particular order. Empty when any will do."""
    times = [t for t in facts.items('schedule.preferred_times') if t in _TIMES]
    if limits.cool:
        times = [t for t in times if t not in _HOT_TIMES] or ['early_morning']
    return times


def _time_for(planned: Planned, bundle, times: list[str], rng) -> str:
    if len(bundle) == 1:
        return rng.choice(times) if times else ''
    return run_and_lift_times(times, rng)[planned.kind == 'strength']


def run_and_lift_times(times: list[str], rng) -> tuple[str, str]:
    """For two in a day: run in the morning, lift later."""
    mornings = [t for t in times if t in ('early_morning', 'morning')]
    later = [t for t in times if t not in mornings]
    return mornings[0] if mornings else 'morning', rng.choice(later) if later else 'evening'


# ── the sessions ────────────────────────────────────────────────

class Options:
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
        self.moves = {
            m.key: m for m in ALL_MOVES
            if fits(m) and all(group & have for group in m.equipment)
            and ('strength_training' if m.equipment else 'bodyweight_exercises') not in disliked
            and not (cramped and m.roomy)
        }
        self.seated = limits.seated
        self.light = not limits.heavy or limits.effort == GENTLE
        self.can_run = 'running' in self.liked and any(s.activity == 'running' for s in self.sessions)
        # A run and lifting on one day is only for someone very active who does both already.
        self.can_double = self.can_run and pace.level == 3 and pace.skill == 3 and not pace.lighter
        # A split needs someone who has lifted before, and something to lift.
        self.split_capable = (
            pace.skill >= 2 and not limits.seated and any(m.equipment for m in self.moves.values())
            and ('gym' in places or 'barbell_and_plates' in have or {'dumbbells', 'bench'} <= have)
        )
        self.used: Counter = Counter()

    def can_do(self, kind: str) -> bool:
        if kind == 'strength':
            return sum(m.effort < HARD for m in self.moves.values()) >= 3
        return any(s.kind == kind and s.effort < HARD for s in self.sessions)

    def usable(self, template: splits.Template) -> bool:
        return self._build(template, 60, random.Random(0)) is not None

    def lift(self, template: splits.Template, minutes: int, rng) -> dict:
        """A strength session with its exercises, sets and repetitions."""
        session = self._build(template, minutes, rng) or self._build(splits.ANY, minutes, rng)
        moves = session.moves
        return {
            'activity': 'strength_training' if any(m.equipment for m in moves) else 'bodyweight_exercises',
            'title': session.title, 'minutes': session.minutes, 'effort': max(m.effort for m in moves),
            'exercises': session.exercises,
            'details': splits.how_to(self.pace.skill, self.pace.lighter, minutes, self.light),
            'built_from': session.keys,
        }

    def _build(self, template, minutes, rng):
        return splits.build(
            template, self.moves, minutes, self.pace.skill, self.pace.lighter, self.seated, rng, self.light)

    def session(self, planned: Planned, minutes: int, hard_ok: bool, rng) -> dict:
        """A cardio or mobility session."""
        pool = [s for s in self.sessions if s.kind == planned.kind and (hard_ok or s.effort < HARD)]
        if planned.run:
            runs = [s for s in pool if s.activity == 'running']
            long_run = [s for s in runs if s.key == 'long_run']
            easy = [s for s in runs if s.key != 'long_run' and s.effort < HARD]
            pool = long_run if planned.run == 'long' and long_run else easy or runs or pool
        pool = [s for s in pool if s.key != 'long_run' or planned.run == 'long'] or pool

        def liking(s: Session) -> float:
            return self._suits(s, 0.5) * (4 if s.activity in self.liked else 1) * (2 if s.effort == self.pace.usual else 1)

        chosen: Session = self._pick(pool, rng, liking)
        self.used[chosen.key] += 1
        title = chosen.name
        if planned.run == 'short' and chosen.key == 'easy_run':
            title, minutes = 'Short easy run', min(minutes, 35)
        return {
            'activity': chosen.activity, 'title': title, 'minutes': min(minutes, chosen.longest),
            'effort': chosen.effort, 'exercises': [], 'details': chosen.how, 'built_from': [chosen.key],
        }

    def _suits(self, item: Item, drop: float) -> float:
        """Lower, by ``drop`` for every step, the easier it is than what they are used to."""
        return drop ** (self.pace.skill - item.skill)

    def worth_offering(self, pool: list[Item]) -> list[Item]:
        """Without the stand-ins and the versions for beginners, where something better is left."""
        if not self.seated:  # for someone who sits to exercise the stand-ins are the real thing
            pool = [i for i in pool if not i.fallback] or [i for i in pool if not i.seated] or pool
        return [i for i in pool if self.pace.skill <= i.up_to] or pool

    def _pick(self, pool, rng, liking):
        """A random choice that prefers what fits best and what has not been used yet."""
        pool = self.worth_offering(pool)
        weights = [liking(item) * 0.3 ** self.used[item.key] for item in pool]
        return rng.choices(pool, weights)[0]
