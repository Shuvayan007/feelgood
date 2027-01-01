"""Strength sessions written the way a training plan is: the week split into named sessions
(Upper A, Lower A, Push, Pull, Lower B), each a handful of exercises with sets and repetitions.

A template only says what to try, the best choice first. Every exercise still has to pass the
same test as any other suggestion (the safety limits, the person's equipment, experience and
dislikes: ``activity.Options``), and a session that cannot reach three exercises is not used.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass

from .activity_library import ALL_MOVES, Move

PUSH, PULL, LEGS = 'push', 'pull', 'legs'
ALL_MUSCLES = frozenset({PUSH, PULL, LEGS})
_MUSCLES_OF = {'squat': LEGS, 'hinge': LEGS, 'legs': LEGS, 'push': PUSH, 'pull': PULL}
MIN_EXERCISES, MAX_EXERCISES = 3, 6
# About how long a set takes with its rest, and the warm-up before the first one.
MINUTES_PER_SET, WARM_UP = 2.5, 5
_HOLDS = ('15 s', '20 s', '30 s', '40 s')       # by experience
_HEAVY_RANGES = ('5\u20138', '6\u201310')


@dataclass(frozen=True)
class Slot:
    choices: tuple[str, ...]   # move keys, the best first
    sets: int
    reps: str                  # for someone experienced; a hold is timed instead
    either: bool = False       # name the second choice too: "Back squat or hack squat"


@dataclass(frozen=True)
class Template:
    name: str
    muscles: frozenset[str]    # what should rest the day before and after
    slots: tuple[Slot, ...]


@dataclass(frozen=True)
class Session:
    title: str
    exercises: list[dict]      # name, sets, reps
    moves: list[Move]
    minutes: int

    @property
    def keys(self) -> list[str]:
        return [move.key for move in self.moves]


def _slot(keys: str, sets: int, reps: str = '10\u201315', either: bool = False) -> Slot:
    return Slot(tuple(keys.split()), sets, reps, either)


def _template(name: str, muscles: set[str], *slots: Slot) -> Template:
    return Template(name, frozenset(muscles), slots)


UPPER_A = _template(
    'Upper A', {PUSH, PULL},
    _slot('barbell_bench_press dumbbell_bench_press chest_press_machine floor_press push_up knee_push_up '
          'incline_push_up wall_push_up band_press', 3, '5\u20138'),
    _slot('chest_supported_row cable_row dumbbell_row band_row lying_raises shoulder_squeeze', 3, '6\u201310'),
    _slot('incline_db_press chest_press_machine floor_press band_press incline_push_up wall_push_up', 2, '8\u201312'),
    _slot('lat_pulldown pull_up band_pulldown dumbbell_row band_row lying_raises', 3, '8\u201312'),
    _slot('side_raise band_shoulder_press shoulder_press arm_circles', 3, '12\u201320'),
    _slot('triceps_pushdown band_pushdown overhead_triceps', 2),
)
LOWER_A = _template(
    'Lower A \u2014 quad emphasis', {LEGS},
    _slot('back_squat hack_squat goblet_squat bodyweight_squat bulgarian_split_squat reverse_lunge chair_stand',
          3, '6\u201310', either=True),
    _slot('leg_press bulgarian_split_squat step_up reverse_lunge goblet_squat wall_sit', 3),
    _slot('leg_curl band_good_morning glute_bridge', 3),
    _slot('standing_calf_raise calf_raise ankle_circles', 2),
    _slot('cable_crunch dead_bug heel_taps knee_plank plank seated_brace', 2),
)
PUSH_DAY = _template(
    'Push', {PUSH},
    _slot('incline_db_press dumbbell_bench_press chest_press_machine incline_push_up knee_push_up '
          'wall_push_up band_press', 3, '6\u201310'),
    _slot('chest_press_machine floor_press push_up knee_push_up incline_push_up band_press wall_push_up', 3, '8\u201312'),
    _slot('shoulder_press machine_shoulder_press band_shoulder_press arm_circles', 2, '8\u201312'),
    _slot('side_raise band_shoulder_press', 3, '12\u201320'),
    _slot('overhead_triceps triceps_pushdown band_pushdown', 3),
)
PULL_DAY = _template(
    'Pull', {PULL},
    _slot('pull_up lat_pulldown band_pulldown dumbbell_row lying_raises', 3, '6\u201310', either=True),
    _slot('chest_supported_row cable_row dumbbell_row band_row lying_raises shoulder_squeeze', 3, '8\u201312'),
    _slot('reverse_pec_deck rear_delt_raise band_pull_apart lying_raises', 3, '12\u201320'),
    _slot('incline_db_curl biceps_curl ez_bar_curl', 3, '8\u201312'),
    _slot('hanging_knee_raise dead_bug heel_taps seated_brace', 2),
)
LOWER_B = _template(
    'Lower B \u2014 hamstrings + arms', {LEGS},
    _slot('barbell_rdl barbell_deadlift dumbbell_deadlift kettlebell_swing band_good_morning glute_bridge', 3, '6\u201310'),
    _slot('bulgarian_split_squat reverse_lunge step_up bodyweight_squat chair_stand', 3, '8\u201312'),
    _slot('leg_curl band_good_morning glute_bridge', 3),
    _slot('leg_extension seated_leg_extension wall_sit', 2, '12\u201315'),
    _slot('ez_bar_curl biceps_curl incline_db_curl', 2, '8\u201312'),
)
UPPER_B = _template(
    'Upper B', {PUSH, PULL},
    _slot('shoulder_press machine_shoulder_press band_shoulder_press incline_push_up wall_push_up', 3, '6\u201310'),
    _slot('lat_pulldown pull_up band_pulldown band_row lying_raises', 3, '8\u201312'),
    _slot('incline_db_press chest_press_machine push_up knee_push_up incline_push_up wall_push_up band_press', 3, '8\u201312'),
    _slot('cable_row chest_supported_row dumbbell_row band_row shoulder_squeeze', 3),
    _slot('side_raise band_pull_apart arm_circles', 2, '12\u201320'),
    _slot('biceps_curl ez_bar_curl incline_db_curl', 2),
)
FULL_A = _template(
    'Full body A', ALL_MUSCLES,
    _slot('back_squat goblet_squat leg_press bodyweight_squat bulgarian_split_squat reverse_lunge step_up chair_stand',
          3, '6\u201310'),
    _slot('dumbbell_bench_press chest_press_machine floor_press push_up knee_push_up incline_push_up '
          'wall_push_up band_press', 3, '8\u201312'),
    _slot('cable_row chest_supported_row dumbbell_row band_row lying_raises shoulder_squeeze', 3, '8\u201312'),
    _slot('dumbbell_deadlift barbell_rdl band_good_morning glute_bridge', 3, '8\u201312'),
    _slot('plank dead_bug knee_plank heel_taps seated_brace', 2),
    _slot('side_raise biceps_curl band_pull_apart arm_circles', 2),
)
FULL_B = _template(
    'Full body B', ALL_MUSCLES,
    _slot('reverse_lunge step_up bulgarian_split_squat goblet_squat bodyweight_squat chair_stand', 3, '8\u201312'),
    _slot('shoulder_press machine_shoulder_press band_shoulder_press incline_push_up wall_push_up', 3, '8\u201312'),
    _slot('lat_pulldown pull_up band_pulldown band_row lying_raises shoulder_squeeze', 3, '8\u201312'),
    _slot('glute_bridge band_good_morning leg_curl', 3),
    _slot('bird_dog side_plank band_hold dead_bug heel_taps seated_brace', 2),
    _slot('biceps_curl triceps_pushdown band_pushdown side_raise arm_circles', 2),
)
FULL_C = _template(
    'Full body C', ALL_MUSCLES,
    _slot('goblet_squat leg_press step_up bodyweight_squat bulgarian_split_squat reverse_lunge chair_stand', 3),
    _slot('incline_db_press chest_press_machine push_up knee_push_up incline_push_up wall_push_up band_press', 3, '8\u201312'),
    _slot('dumbbell_row cable_row chest_supported_row band_row lying_raises shoulder_squeeze', 3, '8\u201312'),
    _slot('band_side_step side_leg_raise calf_raise', 2, '12\u201315'),
    _slot('heel_taps bird_dog knee_plank dead_bug seated_brace', 2),
    _slot('band_pull_apart arm_circles biceps_curl', 2, '12\u201315'),
)
SEATED = _template(
    'Seated strength', ALL_MUSCLES,
    _slot('band_row reverse_pec_deck band_pull_apart shoulder_squeeze', 2),
    _slot('shoulder_press machine_shoulder_press arm_circles', 2),
    _slot('biceps_curl arm_circles', 2),
    _slot('seated_leg_extension ankle_circles', 2),
    _slot('seated_knee_lift seated_brace', 2),
    _slot('seated_brace ankle_circles seated_knee_lift shoulder_squeeze', 2),
)
# Whatever the person can do, a movement of each kind, then a second round: for when an injury
# or a lack of equipment leaves a named session with too little in it.
ANY = _template(
    '', ALL_MUSCLES,
    *[
        Slot(tuple(m.key for m in ALL_MOVES if m.pattern == pattern), 3, '8\u201312')
        for pattern in ('squat', 'push', 'pull', 'hinge', 'core', 'legs', 'arms') * 2
    ],
)

# The named sessions of a week, by how many days of lifting it has.
SPLITS = {
    1: (FULL_A,), 2: (FULL_A, FULL_B), 3: (PUSH_DAY, PULL_DAY, LOWER_A),
    4: (UPPER_A, LOWER_A, UPPER_B, LOWER_B), 5: (UPPER_A, LOWER_A, PUSH_DAY, PULL_DAY, LOWER_B),
}
FULL_BODY = (FULL_A, FULL_B, FULL_C)


def muscles_of(moves) -> frozenset[str]:
    """What these exercises train and a day in between should rest."""
    return frozenset(_MUSCLES_OF[m.pattern] for m in moves if m.pattern in _MUSCLES_OF)


def muscles_named(title: str) -> frozenset[str]:
    """What a session somebody named themselves trains, as far as the name says; else all of it."""
    words = title.casefold()
    found = set()
    for word, muscles in (
        ('push', {PUSH}), ('pull', {PULL}), ('upper', {PUSH, PULL}),
        ('lower', {LEGS}), ('leg', {LEGS}), ('squat', {LEGS}), ('deadlift', {LEGS}),
    ):
        if word in words:
            found |= muscles
    return frozenset(found) or ALL_MUSCLES


def build(template: Template, allowed: dict[str, Move], minutes: int, skill: int, lighter: bool,
          seated: bool, rng: random.Random, light: bool = False) -> Session | None:
    """A session from a template, sized to ``minutes``. ``None`` when too little is allowed.
    ``light`` means nothing heavy, so no low-repetition ranges either."""
    room = sets_in(minutes)
    # Only what is still of use to someone this experienced, unless that leaves too little.
    for stretch in (False, True):
        chosen = _fill(template, allowed, room, skill, lighter, seated, stretch, rng)
        if len(chosen) >= MIN_EXERCISES:
            break
    else:
        return None
    fitting, length = fit([sets for _, _, sets in chosen], minutes)
    exercises = [
        {'name': _name(picked), 'sets': sets, 'reps': _reps(slot, picked[0], skill, light)}
        for (slot, picked, _), sets in zip(chosen, fitting)
    ]
    moves = [move for _, picked, _ in chosen for move in picked]
    return Session(template.name or title_for(moves), exercises, moves, length)


def sets_in(minutes: int) -> float:
    """How many sets there is time for, after the warm-up."""
    return max(0.0, (minutes - WARM_UP) / MINUTES_PER_SET)


def fit(sets: list[int], minutes: int) -> tuple[list[int], int]:
    """The sets of each exercise that fit in ``minutes`` (fewer of each rather than leaving an
    exercise out), and how long the session takes."""
    if sum(sets) > sets_in(minutes):
        most = max(1, int(sets_in(minutes) // len(sets)))
        sets = [min(n, most) for n in sets]
    return sets, max(10, min(minutes, 5 * round((WARM_UP + sum(sets) * MINUTES_PER_SET) / 5)))


def _fill(template, allowed, room, skill, lighter, seated, below_level: bool, rng) -> list:
    """(slot, moves, sets) for each slot that gets an exercise, while there is time."""
    chosen: list[tuple[Slot, list[Move], int]] = []
    used: set[str] = set()
    total = 0
    for slot in template.slots:
        if len(chosen) == MAX_EXERCISES:
            break
        options = [allowed[key] for key in slot.choices if key in allowed and key not in used]
        if not below_level:
            options = [m for m in options if skill <= m.up_to]
        if not options:
            continue
        sets = min(2, slot.sets) if skill < 2 else max(2, slot.sets - 1) if lighter else slot.sets
        if total + sets > room and len(chosen) >= MIN_EXERCISES:
            break
        picked = _pick(options, seated, slot.either, rng)
        used.update(move.key for move in picked)
        chosen.append((slot, picked, sets))
        total += sets
    return chosen


def _pick(options: list[Move], seated: bool, either: bool, rng) -> list[Move]:
    if not seated:  # for someone who sits to exercise the stand-ins are the real thing
        options = (
            [m for m in options if not m.fallback] or [m for m in options if not m.seated] or options
        )
    if either and len(options) > 1 and options[1].equipment:
        return options[:2]
    return rng.choices(options, [(1 + rank) ** -3 for rank in range(len(options))])[:1]


def _name(moves: list[Move]) -> str:
    first, *others = moves
    return first.name + ''.join(f' or {m.name[0].lower()}{m.name[1:]}' for m in others)


def _reps(slot: Slot, move: Move, skill: int, light: bool) -> str:
    if move.dose == 'hold':
        return _HOLDS[skill]
    reps = slot.reps
    if light and reps in (*_HEAVY_RANGES, '8\u201312'):
        reps = '10\u201315'
    if reps in _HEAVY_RANGES and skill < 2:
        reps = '8\u201312'
    if reps in _HEAVY_RANGES and not move.equipment:
        reps = '8\u201315'  # nothing to make it heavier with
    return reps + per_side(move)


def per_side(move: Move) -> str:
    """"/leg" or "/side" after the repetitions of what is done one side at a time."""
    if move.dose != 'each':
        return ''
    return '/leg' if move.pattern in ('squat', 'hinge', 'legs') else '/side'


def title_for(moves: list[Move]) -> str:
    patterns = {m.pattern for m in moves}
    lower, upper = patterns & {'squat', 'hinge', 'legs'}, patterns & {'push', 'pull', 'arms'}
    if all(m.seated for m in moves):
        return 'Seated strength'
    if lower and upper:
        return 'Full-body strength'
    return 'Upper-body strength' if upper else 'Lower-body and core strength'


# What a session's name may be made of when the heavy model gives it one. It is the only thing in
# a plan the model puts in words, so it has to stay a name: no claims, no advice, nothing about
# anyone's health.
_NAME = re.compile(r'[A-Za-z0-9 ,&+/()\u2013\u2014-]{1,60}')
_NAME_WORDS = frozenset(
    'a b c d upper lower push pull full half body leg legs chest back shoulder shoulders arm arms glute glutes '
    'quad quads hamstring hamstrings calf calves core biceps triceps delts lats posterior anterior chain squat '
    'hinge press row strength power volume hypertrophy emphasis focus focused day session workout light gentle '
    'easy seated band bands dumbbell dumbbells barbell machine machines bodyweight home gym and with plus'.split()
)


def name_for(text, moves: list[Move]) -> str:
    """A session's name as the model gave it, if it is only a name; otherwise one of ours."""
    text = ' '.join(text.split()) if isinstance(text, str) else ''
    words = re.findall('[a-z]+', text.casefold())
    if words and _NAME.fullmatch(text) and _NAME_WORDS.issuperset(words):
        return text[0].upper() + text[1:]
    return title_for(moves)


def how_to(skill: int, lighter: bool, minutes: int, light: bool = False) -> str:
    """The lines under a strength session."""
    progress = (
        'When you reach the top of a range on every set, add a little weight or a repetition next time.'
        if skill >= 2 and not lighter and not light else 'Stop each set while you could still do 2 or 3 more.'
    )
    return '\n'.join((
        f'Warm up for {5 if minutes >= 20 else 3} easy minutes, and do a light set of the first exercise.',
        'Rest 2 to 3 minutes after the first exercises and 1 to 2 minutes after the others.',
        progress,
    ))
