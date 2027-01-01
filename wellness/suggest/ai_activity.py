"""A week of activity from the heavy model: what it is asked, and what is kept of its answer.

It is told what this person can do and not why the rest is missing. Nothing they answered about
their health goes into the request, and nothing they typed: only choices from the questionnaire,
our own names for exercises, and the weights they logged for those.

Its answer is a proposal. Each session has to pass the same rules as one from the built-in planner
(``activity``), which puts something else where one does not. Everything people read is ours,
except for the names of strength sessions (``splits.name_for``).
"""
from __future__ import annotations

from typing import Any

from . import splits
from .activity import (
    LONG_DAY, SHORTEST, Options, Own, Pace, build_week, minutes_left, pace_for, room, run_and_lift_times, times_for,
)
from .activity_library import HARD, Move, Session
from .asking import DATA_NOT_ORDERS, DAYS, TEXT, WHOLE, Request, known, many, one_of, record, records, request, whole
from .facts import Facts
from .rules import ActivityLimits

ANY_TIME = 'any'
MOST_EXERCISES, MOST_REPS = 8, 30
_HOLD = (10, 60)                        # seconds
_LABELS = {1: 'gentle', 2: 'moderate', 3: 'hard'}
_NAMES = {number: name for name, number in DAYS.items()}

INSTRUCTIONS = f"""\
You are an experienced strength and conditioning coach. Plan a normal week of exercise for one person, in the given \
JSON format. {DATA_NOT_ORDERS}

These have to hold. A session that breaks one is thrown away.
- Use only the ids under `exercises` and `other_sessions`. What is missing was left out on purpose: do not work \
around it.
- Plan only on `free_days`, within the minutes given for the day, and keep to everything under `at_most`.
- One session a day, unless `two_in_a_day` says otherwise.
- `trains` says what an exercise works. Never work push, pull or legs on two days in a row. The week repeats, so \
Sunday comes before Monday, and what is `already_planned` counts as well.
- A strength session has 3 to {MOST_EXERCISES} different exercises. The warm-up takes {splits.WARM_UP} minutes and \
each set, with its rest, {splits.MINUTES_PER_SET}: count them, and stay within the minutes.
- `low` and `high` are the repetitions to aim for, never below `fewest_reps`. Where `counted_in` is seconds they are \
seconds, {_HOLD[0]} to {_HOLD[1]}.
- Hard sessions under `other_sessions` are never on days next to each other, or next to a hard day that is already \
planned.
- Name a strength session the way a training plan does: "Upper A", "Lower A \u2014 quad emphasis", "Push", \
"Full body B".

What makes it a good week, the most important first:
1. It serves `goals`, in the order they are listed, at a level that suits `experience` and `active_now`. \
`suits_them` is what we would usually plan.
2. It builds on what they do. `lifted` has the weights they logged: keep those exercises so that they can follow \
their progress. Where neither weight nor repetitions have moved in a while, change the range or take a close variation.
3. It is balanced: big movements first, pulling as much as pushing, legs front and back, easy days between \
demanding ones, and at least one day with nothing.
4. It is something they enjoy: `enjoys`, and the way they like to work (`likes`).
"""


# ── asking ──────────────────────────────────────────────────────

def ask(facts: Facts, limits: ActivityLimits, own: dict[int, Own], lifted: dict[str, dict]) -> Request | None:
    """The request for the rest of the week, or ``None`` when there is nothing to ask for.
    ``lifted`` has what was logged for exercises in the library, by their key."""
    pace = pace_for(facts)
    options = Options(facts, limits, pace)
    free, count, usual = room(facts, pace, own)
    moves, sessions = _offered(options)
    if not count or not (moves or sessions):
        return None
    times = times_for(facts, limits) or [ANY_TIME]
    doubles = [_NAMES[day] for day, minutes in free.items() if minutes >= LONG_DAY] if options.can_double else []
    notes = []
    if pace.lighter:
        notes.append('They could do with a lighter week than usual: fewer sets, and nothing hard.')
    if options.light:
        notes.append('Nothing heavy: light weights, and progress by repetitions.')
    if pace.older or 'improve_mobility' in facts.items('goals.focus_areas'):
        notes.append('Include a mobility session if there is room for one.')

    answer: dict[str, Any] = {}
    if moves:
        answer['strength'] = many(record(
            day=one_of(_NAMES[day] for day in free), time=one_of(times), name=TEXT,
            exercises=many(record(exercise=one_of(moves), sets=WHOLE, low=WHOLE, high=WHOLE)),
        ))
    if sessions:
        answer['other'] = many(record(
            day=one_of(_NAMES[day] for day in free), time=one_of(times), session=one_of(sessions), minutes=WHOLE,
        ))
    return request('week_of_activity', INSTRUCTIONS, {
        'goals': facts.items('goals.focus_areas'),
        'experience': facts.value('activity.training_history'),
        'active_now': facts.value('activity.current_level'),
        'sessions_a_week_now': facts.value('activity.sessions_per_week_now'),
        'enjoys': facts.items('activity.preferred_activities'),
        'likes': facts.items('goals.approach_preferences'),
        'free_days': {_NAMES[day]: minutes for day, minutes in free.items()},
        'two_in_a_day': doubles and f'a run and then lifting, on one of {", ".join(doubles)}; once in the week',
        'already_planned': {_NAMES[day]: {
            'kinds': sorted(mine.kinds), 'minutes': mine.minutes, 'works': sorted(mine.muscles), 'hard': mine.hard,
        } for day, mine in sorted(own.items())},
        'at_most': {key: most for key, most in {
            'days_with_a_session': count, 'minutes_a_session': _longest(usual), 'minutes_in_all': minutes_left(facts, own),
            'sets_of_an_exercise': _most_sets(pace, options), 'hard_sessions': max(0, pace.hard_sessions - _hard(own)),
        }.items() if most is not None},
        'fewest_reps': _fewest_reps(pace, options),
        'suits_them': {'sessions': count, 'minutes': usual},
        'notes': notes,
        'exercises': {move.key: {
            'name': move.name, 'trains': _MUSCLE.get(move.pattern, move.pattern),
            'counted_in': {'hold': 'seconds', 'each': 'repetitions on each side'}.get(move.dose, 'repetitions'),
        } for move in moves.values()},
        'other_sessions': {session.key: {
            'name': session.name, 'kind': session.kind, 'effort': _LABELS[session.effort], 'longest': session.longest,
        } for session in sessions.values()},
        'lifted': {key: lifted[key] for key in moves if key in lifted},
    }, record(**answer))


_MUSCLE = {'squat': splits.LEGS, 'hinge': splits.LEGS}


def _offered(options: Options) -> tuple[dict[str, Move], dict[str, Session]]:
    """What the model may choose from: everything that fits, without what is beneath them."""
    moves, sessions = [], []
    for pattern in dict.fromkeys(m.pattern for m in options.moves.values()):
        moves += options.worth_offering([m for m in options.moves.values() if m.pattern == pattern])
    if len(moves) < splits.MIN_EXERCISES:
        moves = []
    for kind in ('cardio', 'mobility'):
        sessions += options.worth_offering([
            s for s in options.sessions if s.kind == kind and (s.effort < HARD or options.pace.hard_sessions)
        ])
    return {m.key: m for m in moves}, {s.key: s for s in sessions}


def _longest(usual: int) -> int:
    """A session is never more than half as long again as what we would plan ourselves."""
    return max(SHORTEST, round(1.5 * usual / 5) * 5)


def _most_sets(pace: Pace, options: Options) -> int:
    return 5 if pace.skill >= 2 and not pace.lighter and not options.light else 3


def _fewest_reps(pace: Pace, options: Options) -> int:
    return 10 if options.light else 8 if pace.skill < 2 else 5


def _hard(own: dict[int, Own]) -> int:
    return sum(mine.hard for mine in own.values())


# ── reading the answer ──────────────────────────────────────────

def week_from(
    answer: dict[str, Any], facts: Facts, limits: ActivityLimits, own: dict[int, Own], rng,
) -> tuple[list[dict], int]:
    """What is usable of an answer, as values for ``ActivityEntry``, and how many sessions were not.
    The built-in planner puts something else in their place. Empty when nothing is usable."""
    week = _Week(facts, limits, own, rng)
    asked = [(DAYS.get(item.get('day'), 7), 'exercises' in item, item)
             for key in ('other', 'strength') for item in records(answer, key) if isinstance(item.get('day'), str)]
    for day, lifting, item in sorted(asked, key=lambda entry: entry[:2]):  # a run goes before lifting
        week.take(day, lifting, item)
    unusable = len(asked) - len(week.entries)
    if not week.entries:
        return [], unusable
    if unusable:
        week.entries += build_week(facts, limits, {**own, **week.as_own()}, rng)[:unusable]
    return sorted(week.entries, key=lambda entry: entry['day']), unusable


class _Week:
    """The week as it fills up, and the rules another session has to keep to."""

    def __init__(self, facts: Facts, limits: ActivityLimits, own: dict[int, Own], rng):
        self.pace = pace_for(facts)
        self.options = Options(facts, limits, self.pace)
        self.sessions = {s.key: s for s in self.options.sessions}
        self.free, self.count, usual = room(facts, self.pace, own)
        self.longest = _longest(usual)
        self.left = minutes_left(facts, own)
        self.times = times_for(facts, limits)
        self.rng = rng
        self.trained = [own[day].muscles if day in own else frozenset() for day in range(7)]
        self.hard_days = {day for day, mine in own.items() if mine.hard}
        self.hard_left = self.pace.hard_sessions - len(self.hard_days)
        self.entries: list[dict] = []

    def take(self, day: int, lifting: bool, item: dict[str, Any]) -> None:
        """Add a session to the week if it, and the week with it, are fine."""
        there = [entry for entry in self.entries if entry['day'] == day]
        minutes = self._minutes_on(day, there, lifting)
        if minutes < SHORTEST:
            return
        entry = self._strength(day, item, minutes) if lifting else self._other(day, item, minutes)
        if entry is None:
            return
        time = item.get('time')
        if time not in self.times:  # never left open for someone who has to avoid the heat
            time = self.rng.choice(self.times) if self.times else ''
        entry['time_of_day'] = time
        if there:
            there[0]['time_of_day'], entry['time_of_day'] = run_and_lift_times(self.times, self.rng)
        if self.left is not None:
            self.left -= entry['minutes']
        self.entries.append({'day': day, **entry})

    def _minutes_on(self, day: int, there: list[dict], lifting: bool) -> int:
        """The time there is for this session on a day. 0 when it should not go there."""
        if day not in self.free:
            return 0
        days = {entry['day'] for entry in self.entries}
        if there:
            only_a_run = len(there) == 1 and there[0]['activity'] == 'running'
            if not (self.options.can_double and lifting and only_a_run and self.free[day] >= LONG_DAY):
                return 0
            if len(days) < len(self.entries):  # one such day a week is enough
                return 0
        elif len(days) >= self.count:
            return 0
        spare = self.free[day] - sum(entry['minutes'] for entry in there)
        return min(self.longest, spare, self.longest if self.left is None else self.left)

    def _next_to(self, day: int) -> tuple[int, int]:
        return (day - 1) % 7, (day + 1) % 7

    def _strength(self, day: int, item: dict[str, Any], minutes: int) -> dict | None:
        chosen: dict[str, tuple[Move, int, str]] = {}
        most = _most_sets(self.pace, self.options)
        for asked in records(item, 'exercises'):
            move = known(asked.get('exercise'), self.options.moves)
            if move and move.key not in chosen:
                sets = min(max(whole(asked.get('sets')), 1), most)
                chosen[move.key] = move, sets, self._reps(move, whole(asked.get('low')), whole(asked.get('high')))
        # Two sets of each or more: with little time that means fewer exercises.
        room_for = max(splits.MIN_EXERCISES, min(MOST_EXERCISES, int(splits.sets_in(minutes) // 2)))
        picked = list(chosen.values())[:room_for]
        if len(picked) < splits.MIN_EXERCISES:
            return None
        moves = [move for move, _, _ in picked]
        muscles = splits.muscles_of(moves)
        if any(muscles & self.trained[other] for other in self._next_to(day)):
            return None
        self.trained[day] |= muscles
        sets, length = splits.fit([n for _, n, _ in picked], minutes)
        return {
            'activity': 'strength_training' if any(m.equipment for m in moves) else 'bodyweight_exercises',
            'title': splits.name_for(item.get('name'), moves), 'minutes': length, 'effort': max(m.effort for m in moves),
            'exercises': [
                {'name': move.name, 'sets': n, 'reps': reps} for (move, _, reps), n in zip(picked, sets)
            ],
            'details': splits.how_to(self.pace.skill, self.pace.lighter, length, self.options.light),
            'built_from': [move.key for move in moves],
        }

    def _reps(self, move: Move, low: int, high: int) -> str:
        if move.dose == 'hold':
            low, high = sorted(min(max(n, _HOLD[0]), _HOLD[1]) for n in (low, high))
            return f'{low} s' if low == high else f'{low}\u2013{high} s'
        fewest = _fewest_reps(self.pace, self.options)
        if not move.equipment:
            fewest = max(fewest, 8)  # nothing to make it heavier with
        low = min(max(low, fewest), MOST_REPS)
        high = min(max(high, low), MOST_REPS)
        return (f'{low}' if low == high else f'{low}\u2013{high}') + splits.per_side(move)

    def _other(self, day: int, item: dict[str, Any], minutes: int) -> dict | None:
        session = known(item.get('session'), self.sessions)
        if session is None:
            return None
        if session.effort == HARD:
            if self.hard_left <= 0 or self.hard_days & set(self._next_to(day)):
                return None
            self.hard_left -= 1
            self.hard_days.add(day)
        length = min(max(whole(item.get('minutes')), SHORTEST), session.longest, minutes) // 5 * 5
        return {
            'activity': session.activity, 'title': session.name, 'minutes': length, 'effort': session.effort,
            'exercises': [], 'details': session.how, 'built_from': [session.key],
        }

    def as_own(self) -> dict[int, Own]:
        """The week so far, for the built-in planner to plan around."""
        days: dict[int, Own] = {}
        for entry in self.entries:
            mine = days.get(entry['day'], Own(0))
            kind = 'strength' if entry['exercises'] else self.sessions[entry['built_from'][0]].kind
            days[entry['day']] = Own(
                mine.minutes + entry['minutes'], mine.kinds | {kind}, mine.hard or entry['day'] in self.hard_days,
                mine.titles + ((entry['title'],) if kind == 'strength' else ()), self.trained[entry['day']],
            )
        return days
