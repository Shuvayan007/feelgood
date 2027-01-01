"""Every activity that can be suggested, with what each one asks of the body.

``loads`` is the safety mechanism, the way ingredients are for meals: it names every area an
item puts real load on, so an injured knee rules out everything that lists ``knee``. Holding a
band or a bar loads the hands, and standing work loads the feet. The rules can also switch off:

* ``impact``: running and jumping;
* ``heavy``: substantial weights, or holding up or lifting much of your own;
* ``contact``: sports and rides with a risk of blows or falls;
* ``balance``, and everything that is not ``seated``.

Adding an item: list every area it loads, and when in doubt list one more. Leaving out an
exercise costs little. The library is general knowledge written by developers: have a
physiotherapist or a qualified trainer review it before real people rely on it.
"""
from __future__ import annotations

from dataclasses import dataclass

GENTLE, MODERATE, HARD = 1, 2, 3

# What a gym can be relied on to have.
GYM_EQUIPMENT = frozenset({
    'gym_machines', 'cardio_machine', 'dumbbells', 'kettlebells', 'barbell_and_plates', 'bench', 'pull_up_bar',
})
OUTSIDE_OR_TREADMILL = frozenset({'outdoors', 'park_or_track', 'cardio_machine'})
WHOLE_BODY = 'neck shoulder elbow wrist_or_hand upper_back lower_back hip knee ankle_or_foot'


@dataclass(frozen=True)
class Item:
    key: str
    name: str
    effort: int
    loads: frozenset[str]
    impact: bool = False
    heavy: bool = False
    contact: bool = False
    balance: bool = False
    seated: bool = False
    noisy: bool = False
    roomy: bool = False
    # How used to exercise someone should be, and up to where it is still of use to them:
    # 0 new to it, 3 experienced.
    skill: int = 0
    up_to: int = 3
    # A stand-in, used only when nothing else of its kind fits the person.
    fallback: bool = False


@dataclass(frozen=True)
class Session(Item):
    """Something done for the whole session, such as a walk."""

    activity: str = ''
    kind: str = ''                        # cardio or mobility
    # Any one of these places or facilities is enough; empty means anywhere.
    where: frozenset[str] = frozenset()
    # Suggested only to people who said they enjoy it: it is demanding, or needs a skill, a club
    # or a bicycle.
    only_if_liked: bool = False
    longest: int = 60                     # minutes it makes sense to do it for
    how: str = ''


@dataclass(frozen=True)
class Move(Item):
    """One exercise within a strength session."""

    pattern: str = ''
    # Each group is a choice; something from every group is needed.
    equipment: tuple[frozenset[str], ...] = ()
    dose: str = 'reps'                    # reps, each (side) or hold


def _session(key, name, activity, kind, effort, loads, where='', how='', **more):
    return Session(
        key, name, effort, frozenset(loads.split()), activity=activity, kind=kind, how=how,
        where=where if isinstance(where, frozenset) else frozenset(where.split()), **more,
    )


def _move(key, name, pattern, effort, loads, *equipment, **more):
    return Move(
        key, name, effort, frozenset(loads.split()), pattern=pattern,
        equipment=tuple(frozenset(e.split()) for e in equipment), **more,
    )


ALL_SESSIONS = (
    # ── cardio ──────────────────────────────────────────────────
    _session('easy_walk', 'Easy walk', 'walking', 'cardio', GENTLE, 'hip knee ankle_or_foot', OUTSIDE_OR_TREADMILL,
             'Walk at a pace where you could chat the whole way.', up_to=1),
    _session('brisk_walk', 'Brisk walk', 'walking', 'cardio', MODERATE, 'hip knee ankle_or_foot', OUTSIDE_OR_TREADMILL,
             'Start easy for 5 minutes, then walk briskly: you can talk, but not sing. Slow down for the last few minutes.'),
    _session('walk_intervals', 'Walk with brisk stretches', 'walking', 'cardio', MODERATE, 'hip knee ankle_or_foot',
             OUTSIDE_OR_TREADMILL, 'After 5 easy minutes, alternate 2 minutes brisk with 2 minutes easy. Finish easy.'),
    _session('indoor_march', 'Marching on the spot', 'walking', 'cardio', GENTLE, 'hip knee ankle_or_foot',
             how='March on the spot at a pace where you could chat. Music or a podcast helps.', balance=True, fallback=True,
             longest=20),
    _session('run_walk', 'Run-walk', 'running', 'cardio', MODERATE, 'hip knee ankle_or_foot lower_back', OUTSIDE_OR_TREADMILL,
             'After 5 minutes of walking, alternate 1 minute of easy jogging with 2 minutes of walking. Walk the last 5 minutes.',
             impact=True, only_if_liked=True, skill=1, up_to=2),
    _session('easy_run', 'Easy run', 'running', 'cardio', MODERATE, 'hip knee ankle_or_foot lower_back', OUTSIDE_OR_TREADMILL,
             'Run slowly enough to hold a conversation. Walk for a minute whenever you need to.', impact=True,
             only_if_liked=True, skill=2),
    # The second, longer run of a week; the planner places it, it is never picked on its own.
    _session('long_run', 'Longer easy run', 'running', 'cardio', MODERATE, 'hip knee ankle_or_foot lower_back',
             OUTSIDE_OR_TREADMILL, 'Keep it easy: a pace where you could still hold a conversation. Walk for a minute whenever you need to.',
             impact=True, only_if_liked=True, skill=2, longest=75),
    _session('steady_run', 'Run with a faster middle', 'running', 'cardio', HARD, 'hip knee ankle_or_foot lower_back',
             OUTSIDE_OR_TREADMILL, 'Run easily for the first third, faster but under control for the middle third, then easily to the end.',
             impact=True, only_if_liked=True, skill=3),
    _session('easy_bike', 'Easy ride on an exercise bike', 'cycling', 'cardio', GENTLE, 'hip knee ankle_or_foot', 'cardio_machine',
             'Pedal with light resistance at a pace where you could chat.', up_to=1),
    _session('steady_bike', 'Steady ride on an exercise bike', 'cycling', 'cardio', MODERATE, 'hip knee ankle_or_foot', 'cardio_machine',
             'Pedal easily for 5 minutes, add a little resistance and keep a steady rhythm, then ease off for the last 5.', skill=1),
    _session('bike_ride', 'Bike ride', 'cycling', 'cardio', MODERATE,
             'hip knee ankle_or_foot shoulder wrist_or_hand neck lower_back', 'outdoors park_or_track',
             'Ride a route you know at a comfortable, steady pace. Wear a helmet.', contact=True, balance=True,
             only_if_liked=True, skill=1),
    _session('easy_swim', 'Easy swim', 'swimming', 'cardio', MODERATE, WHOLE_BODY, 'pool swimming_pool',
             'Swim easy lengths in any stroke, resting at the wall whenever you like.', only_if_liked=True),
    _session('dance', 'Dance session', 'dance', 'cardio', MODERATE, 'hip knee ankle_or_foot lower_back',
             how='Put on music you like and keep moving. Keep your steps low and easy when you need a breather.',
             balance=True, noisy=True, roomy=True, only_if_liked=True),
    _session('hike', 'Hike', 'hiking', 'cardio', MODERATE, 'hip knee ankle_or_foot lower_back', 'outdoors',
             'Pick a route you can finish comfortably in the time. Take water and tell someone where you are going.',
             balance=True, only_if_liked=True, skill=1),
    _session('interval_circuit', 'Interval circuit', 'hiit', 'cardio', HARD, WHOLE_BODY,
             how='After 5 easy minutes, work for 30 seconds and rest for 60: fast squats, high knees, mountain climbers, '
                 'repeated. Finish with 5 easy minutes.',
             impact=True, balance=True, noisy=True, roomy=True, only_if_liked=True, skill=2, longest=30),
    _session('team_sport', 'Team sport', 'team_sports', 'cardio', HARD, WHOLE_BODY, 'sports_court_or_field',
             'Play a game or join a practice. Warm up for 10 minutes first.',
             impact=True, contact=True, balance=True, noisy=True, roomy=True, only_if_liked=True, skill=1),
    _session('racket_sport', 'Racket sport', 'racket_sports', 'cardio', MODERATE, WHOLE_BODY, 'sports_court_or_field',
             'Rally or play a friendly game. Warm up for 10 minutes first.',
             impact=True, balance=True, noisy=True, roomy=True, only_if_liked=True, skill=1),
    _session('martial_arts', 'Martial arts class', 'martial_arts', 'cardio', HARD, WHOLE_BODY, 'studio_or_classes',
             'Join a class at your level and tell the instructor about anything you need to go easy on.',
             impact=True, contact=True, balance=True, noisy=True, roomy=True, only_if_liked=True, skill=1),
    _session('seated_cardio', 'Seated cardio', 'bodyweight_exercises', 'cardio', GENTLE, 'shoulder elbow hip',
             how='Sit tall on a sturdy chair. Alternate a minute of marching your feet with a minute of easy punches.',
             seated=True, fallback=True, longest=20),
    _session('seated_arms', 'Seated arm cardio', 'bodyweight_exercises', 'cardio', GENTLE, 'shoulder elbow',
             how='Sit tall on a sturdy chair. Alternate easy punches, arm swings and rest, a minute each.', seated=True, fallback=True,
             longest=20),
    _session('seated_march', 'Seated marching', 'bodyweight_exercises', 'cardio', GENTLE, 'hip',
             how='Sit tall on a sturdy chair and march your feet, a minute on and a minute off.', seated=True, fallback=True, longest=20),

    # ── mobility ────────────────────────────────────────────────
    _session('full_stretch', 'Full-body stretch', 'stretching_mobility', 'mobility', GENTLE, WHOLE_BODY,
             how='Move slowly through your neck, shoulders, back, hips and ankles. Hold each stretch for 20 to 30 seconds, '
                 'never to the point of pain.', longest=20),
    _session('upper_mobility', 'Upper-body mobility', 'stretching_mobility', 'mobility', GENTLE, 'neck shoulder upper_back',
             how='Slow shoulder rolls, gentle neck turns and upper-back rotations, 8 to 10 of each, twice round.', seated=True, longest=15),
    _session('lower_mobility', 'Lower-body mobility', 'stretching_mobility', 'mobility', GENTLE, 'hip knee ankle_or_foot lower_back',
             how='Slow hip circles, leg swings holding a wall, calf and thigh stretches. Ease in, and stop before it hurts.', balance=True,
             longest=15),
    _session('slow_breathing', 'Slow breathing and relaxation', 'stretching_mobility', 'mobility', GENTLE, '',
             how='Sit or lie comfortably. Breathe in for a count of 4 and out for 6, and let your shoulders drop.', seated=True, fallback=True,
             longest=10),
    _session('gentle_yoga', 'Gentle yoga', 'yoga', 'mobility', GENTLE, WHOLE_BODY,
             how='A slow beginner sequence on the floor and standing. Skip any pose that does not feel right.', balance=True, longest=45),
    _session('yoga_flow', 'Yoga flow', 'yoga', 'mobility', MODERATE, WHOLE_BODY,
             how='Move with your breath through standing poses and floor stretches. Rest whenever you need to.', balance=True, skill=2, longest=45),
    _session('chair_yoga', 'Chair yoga', 'yoga', 'mobility', GENTLE, 'neck shoulder upper_back lower_back',
             how='Seated twists, side bends and shoulder openers on a sturdy chair, moving slowly with your breath.', seated=True, fallback=True,
             longest=20),
    _session('mat_pilates', 'Pilates on the mat', 'pilates', 'mobility', MODERATE, 'neck shoulder upper_back lower_back hip',
             how='A beginner mat sequence: slow, controlled movements with steady breathing.', only_if_liked=True, skill=1, longest=45),
)

ALL_MOVES = (
    # ── squatting ───────────────────────────────────────────────
    _move('chair_stand', 'Sit-to-stand from a chair', 'squat', GENTLE, 'hip knee ankle_or_foot', up_to=1),
    _move('bodyweight_squat', 'Bodyweight squat', 'squat', MODERATE, 'hip knee ankle_or_foot', up_to=2),
    _move('step_up', 'Step-up onto a low step', 'squat', MODERATE, 'hip knee ankle_or_foot', balance=True, dose='each'),
    _move('reverse_lunge', 'Reverse lunge', 'squat', MODERATE, 'hip knee ankle_or_foot', balance=True, roomy=True, dose='each', skill=1),
    _move('wall_sit', 'Wall sit', 'squat', MODERATE, 'hip knee ankle_or_foot', heavy=True, dose='hold', skill=1),
    _move('goblet_squat', 'Goblet squat', 'squat', MODERATE, 'hip knee ankle_or_foot upper_back lower_back shoulder elbow wrist_or_hand',
          'dumbbells kettlebells', heavy=True, skill=1),
    _move('leg_press', 'Leg press', 'squat', MODERATE, 'hip knee ankle_or_foot lower_back', 'gym_machines', heavy=True, skill=1),
    _move('back_squat', 'Barbell back squat', 'squat', HARD, WHOLE_BODY, 'barbell_and_plates', 'gym', heavy=True, skill=2),
    _move('hack_squat', 'Hack squat', 'squat', MODERATE, 'hip knee ankle_or_foot lower_back shoulder', 'gym_machines',
    heavy=True, skill=1),
    _move('bulgarian_split_squat', 'Bulgarian split squat', 'squat', MODERATE, 'hip knee ankle_or_foot lower_back',
    heavy=True, balance=True, dose='each', skill=2),
    # ── hinging ─────────────────────────────────────────────────
    _move('glute_bridge', 'Glute bridge', 'hinge', GENTLE, 'hip lower_back neck', up_to=2),
    _move('band_good_morning', 'Good morning with a band', 'hinge', MODERATE, 'hip lower_back upper_back neck', 'resistance_bands', skill=1),
    _move('leg_curl', 'Lying leg curl', 'hinge', MODERATE, 'knee lower_back', 'gym_machines'),
    _move('barbell_rdl', 'Romanian deadlift', 'hinge', HARD, 'hip knee upper_back lower_back shoulder elbow wrist_or_hand',
          'barbell_and_plates', heavy=True, skill=2),
    _move('dumbbell_deadlift', 'Romanian deadlift with dumbbells', 'hinge', MODERATE, 'hip upper_back lower_back shoulder wrist_or_hand',
          'dumbbells kettlebells', heavy=True, skill=1),
    _move('kettlebell_swing', 'Kettlebell swing', 'hinge', HARD, 'hip knee upper_back lower_back shoulder wrist_or_hand', 'kettlebells',
          heavy=True, roomy=True, skill=2),
    _move('barbell_deadlift', 'Barbell deadlift', 'hinge', HARD, 'hip knee upper_back lower_back shoulder elbow wrist_or_hand',
          'barbell_and_plates', heavy=True, skill=3),
    # ── pushing ─────────────────────────────────────────────────
    _move('wall_push_up', 'Wall push-up', 'push', GENTLE, 'shoulder elbow wrist_or_hand', up_to=1),
    _move('incline_push_up', 'Push-up with hands on a sturdy table', 'push', MODERATE, 'shoulder elbow wrist_or_hand lower_back', up_to=1),
    _move('knee_push_up', 'Push-up on your knees', 'push', MODERATE, 'shoulder elbow wrist_or_hand knee lower_back', skill=1, up_to=2),
    _move('push_up', 'Push-up', 'push', MODERATE, 'shoulder elbow wrist_or_hand lower_back ankle_or_foot', heavy=True, skill=2),
    _move('band_press', 'Chest press with a band', 'push', GENTLE, 'shoulder elbow wrist_or_hand', 'resistance_bands'),
    _move('chest_press_machine', 'Chest press machine', 'push', MODERATE, 'shoulder elbow wrist_or_hand', 'gym_machines'),
    _move('floor_press', 'Dumbbell floor press', 'push', MODERATE, 'shoulder elbow wrist_or_hand', 'dumbbells', heavy=True, skill=1),
    _move('dumbbell_bench_press', 'Dumbbell bench press', 'push', MODERATE, 'shoulder elbow wrist_or_hand', 'dumbbells', 'bench',
          heavy=True, skill=1),
    _move('barbell_bench_press', 'Barbell bench press', 'push', HARD, 'shoulder elbow wrist_or_hand upper_back', 'barbell_and_plates', 'bench',
          'gym', heavy=True, skill=2),
    _move('incline_db_press', 'Incline dumbbell press', 'push', MODERATE, 'shoulder elbow wrist_or_hand', 'dumbbells', 'bench',
          heavy=True, skill=1),
    # ── pulling ─────────────────────────────────────────────────
    _move('shoulder_squeeze', 'Shoulder-blade squeeze', 'pull', GENTLE, 'shoulder upper_back', seated=True, fallback=True),
    _move('lying_raises', 'Lying Y and T raises', 'pull', GENTLE, 'shoulder neck upper_back lower_back'),
    _move('band_row', 'Seated row with a band', 'pull', GENTLE, 'shoulder elbow wrist_or_hand upper_back', 'resistance_bands', seated=True),
    _move('dumbbell_row', 'One-arm dumbbell row', 'pull', MODERATE, 'shoulder elbow upper_back lower_back wrist_or_hand',
          'dumbbells kettlebells', heavy=True, dose='each', skill=1),
    _move('cable_row', 'Seated cable row', 'pull', MODERATE, 'shoulder elbow upper_back wrist_or_hand lower_back', 'gym_machines'),
    _move('lat_pulldown', 'Lat pulldown', 'pull', MODERATE, 'shoulder elbow wrist_or_hand upper_back', 'gym_machines'),
    _move('pull_up', 'Pull-up (assisted if you need)', 'pull', HARD, 'shoulder elbow wrist_or_hand upper_back', 'pull_up_bar',
          heavy=True, skill=2),
    _move('chest_supported_row', 'Chest-supported row', 'pull', MODERATE, 'shoulder elbow wrist_or_hand upper_back',
          'dumbbells gym_machines', 'bench gym_machines', heavy=True, skill=1),
    _move('band_pulldown', 'Band pull-down', 'pull', GENTLE, 'shoulder elbow wrist_or_hand upper_back', 'resistance_bands'),
    _move('reverse_pec_deck', 'Reverse pec deck', 'pull', GENTLE, 'shoulder elbow wrist_or_hand upper_back neck',
          'gym_machines', seated=True, skill=1),
    _move('rear_delt_raise', 'Bent-over rear raise', 'pull', MODERATE, 'shoulder elbow wrist_or_hand upper_back lower_back neck',
          'dumbbells', skill=1),
    # ── trunk ───────────────────────────────────────────────────
    _move('heel_taps', 'Lying heel taps', 'core', GENTLE, 'hip lower_back', dose='each', up_to=2),
    _move('dead_bug', 'Dead bug', 'core', GENTLE, 'hip lower_back shoulder', dose='each'),
    _move('bird_dog', 'Bird dog', 'core', GENTLE, 'shoulder elbow wrist_or_hand knee hip lower_back', balance=True, dose='each'),
    _move('knee_plank', 'Plank on your knees', 'core', GENTLE, 'shoulder elbow knee lower_back', dose='hold', up_to=1),
    _move('plank', 'Plank', 'core', MODERATE, 'shoulder elbow lower_back ankle_or_foot', heavy=True, dose='hold', skill=1),
    _move('side_plank', 'Side plank on your knees', 'core', MODERATE, 'shoulder elbow knee hip lower_back neck', dose='hold', skill=1, up_to=2),
    _move('band_hold', 'Standing band press-out', 'core', GENTLE, 'shoulder elbow wrist_or_hand lower_back', 'resistance_bands', dose='each'),
    _move('seated_knee_lift', 'Seated knee lifts', 'core', GENTLE, 'hip lower_back', seated=True, dose='each', fallback=True),
    _move('seated_brace', 'Sit tall and tighten your stomach, breathing normally', 'core', GENTLE, '', seated=True, dose='hold',
          fallback=True),
    _move('cable_crunch', 'Cable crunch', 'core', MODERATE, 'neck shoulder lower_back hip knee', 'gym_machines', skill=1),
    _move('hanging_knee_raise', 'Hanging knee raise', 'core', MODERATE, 'shoulder elbow wrist_or_hand lower_back hip',
          'pull_up_bar', heavy=True, skill=2),
    # ── arms and shoulders ──────────────────────────────────────
    _move('arm_circles', 'Slow arm circles', 'arms', GENTLE, 'shoulder', seated=True, fallback=True),
    _move('side_raise', 'Lateral raise', 'arms', GENTLE, 'shoulder elbow wrist_or_hand', 'dumbbells resistance_bands'),
    _move('machine_shoulder_press', 'Seated shoulder press machine', 'arms', MODERATE, 'shoulder elbow wrist_or_hand neck upper_back',
          'gym_machines', seated=True, skill=1),
    _move('band_shoulder_press', 'Shoulder press with a band', 'arms', GENTLE,
          'shoulder elbow wrist_or_hand neck upper_back lower_back', 'resistance_bands'),
    _move('triceps_pushdown', 'Rope triceps pushdown', 'arms', GENTLE, 'shoulder elbow wrist_or_hand', 'gym_machines', skill=1),
    _move('band_pushdown', 'Triceps pushdown with a band', 'arms', GENTLE, 'shoulder elbow wrist_or_hand', 'resistance_bands'),
    _move('overhead_triceps', 'Overhead triceps extension', 'arms', GENTLE, 'shoulder elbow wrist_or_hand neck lower_back',
          'gym_machines dumbbells resistance_bands', skill=1),
    _move('incline_db_curl', 'Incline dumbbell curl', 'arms', GENTLE, 'shoulder elbow wrist_or_hand', 'dumbbells', 'bench',
          skill=1),
    _move('ez_bar_curl', 'EZ-bar curl', 'arms', MODERATE, 'elbow wrist_or_hand lower_back', 'barbell_and_plates',
          heavy=True, skill=1),
    _move('biceps_curl', 'Biceps curl', 'arms', GENTLE, 'elbow wrist_or_hand', 'dumbbells resistance_bands', seated=True),
    _move('band_pull_apart', 'Band pull-apart', 'arms', GENTLE, 'shoulder elbow wrist_or_hand upper_back', 'resistance_bands', seated=True),
    _move('shoulder_press', 'Seated dumbbell shoulder press', 'arms', MODERATE, 'shoulder elbow neck wrist_or_hand upper_back lower_back',
          'dumbbells', heavy=True, seated=True, skill=1),
    # ── hips and calves ─────────────────────────────────────────
    _move('calf_raise', 'Calf raise holding a wall', 'legs', GENTLE, 'ankle_or_foot', balance=True),
    _move('side_leg_raise', 'Side-lying leg raise', 'legs', GENTLE, 'hip', dose='each'),
    _move('band_side_step', 'Side steps with a band', 'legs', MODERATE, 'hip knee ankle_or_foot', 'resistance_bands',
          balance=True, roomy=True, dose='each'),
    _move('seated_leg_extension', 'Seated leg straightening', 'legs', GENTLE, 'knee', seated=True, dose='each', fallback=True),
    _move('leg_extension', 'Leg extension machine', 'legs', MODERATE, 'knee', 'gym_machines', heavy=True),
    _move('standing_calf_raise', 'Standing calf raise', 'legs', MODERATE, 'ankle_or_foot knee lower_back shoulder wrist_or_hand',
          'gym_machines dumbbells', heavy=True, balance=True),
    _move('ankle_circles', 'Seated ankle circles', 'legs', GENTLE, 'ankle_or_foot', seated=True, dose='each', fallback=True),
)

ITEMS: dict[str, Item] = {item.key: item for item in (*ALL_SESSIONS, *ALL_MOVES)}
