"""Exercises written one per line, the way a training plan lists them: "Bench press 3×5-8".

Lines are read leniently, because this is someone's own plan: what matters is the name, and a
number of sets and repetitions when there is one. A line without them is kept as it is. Names
also say which exercise a logged weight belongs to (``key_of``, ``alternatives``).
"""
from __future__ import annotations

import re
import unicodedata

MAX_EXERCISES, MAX_NAME, MAX_SETS = 30, 80, 20

_COUNT = r'\d{1,4}'
_UNIT = r'(?:\s*(?:reps?|secs?|seconds?|s|minutes?|mins?|km|m)\b)?'
_SIDE = r'(?:\s*(?:/|per\s|each\s)\s*(?:leg|side|arm)\b|\s+each\b)?'
# "3x8", "3 × 8–12", "3 sets of 10", "2x30s", "3x8-12/leg"
_DOSE = re.compile(
    rf'(?<![\d.])(?P<sets>\d{{1,2}})\s*(?:x|×|\*|sets?\s+of\s|sets?\s*[x×])\s*'
    rf'(?P<reps>{_COUNT}{_UNIT}(?:\s*(?:-|–|—|to\s)\s*{_COUNT}{_UNIT})?{_SIDE})',
    re.IGNORECASE,
)
_BULLET = re.compile(r'^\s*(?:[-•*·]|\d{1,2}[.)])\s+')


def _tidy(reps: str) -> str:
    reps = ' '.join(reps.split()).lower()
    reps = re.sub(r'\s*(?:-|—|–|\bto\b)\s*', '–', reps)
    reps = re.sub(r'\s*(?:\bper\b|\beach\b|/)\s*(leg|side|arm)\b', r'/\1', reps)
    reps = re.sub(r'\s*\breps?\b', '', reps)
    reps = re.sub(r'(\d)\s*(?:secs?|seconds?|s)\b', r'\1 s', reps)
    reps = re.sub(r'(\d)\s*(?:minutes?|mins?)\b', r'\1 min', reps)
    return reps


def parse(text: str) -> list[dict]:
    """``[{'name', 'sets', 'reps'}]``. Raises ``ValueError`` with a message for the person."""
    exercises = []
    for number, line in enumerate(text.splitlines(), 1):
        line = _BULLET.sub('', line.strip())
        if not line:
            continue
        sets, reps, name = None, '', line
        match = _DOSE.search(line)
        if match:
            sets, reps = int(match['sets']), _tidy(match['reps'])
            name = f'{line[:match.start()]} {line[match.end():]}'
        name = ' '.join(name.split()).strip(' :-–—,;')
        if not name:
            raise ValueError(f'Line {number}: add the name of the exercise.')
        if len(name) > MAX_NAME:
            raise ValueError(f'Line {number}: keep the name under {MAX_NAME} characters.')
        if sets is not None and not 1 <= sets <= MAX_SETS:
            raise ValueError(f'Line {number}: use between 1 and {MAX_SETS} sets.')
        exercises.append({'name': name, 'sets': sets, 'reps': reps})
    if len(exercises) > MAX_EXERCISES:
        raise ValueError(f'At most {MAX_EXERCISES} exercises fit in one session.')
    return exercises


def dose(exercise: dict) -> str:
    """"3×5–8", or nothing when no sets were given."""
    return f'{exercise["sets"]}×{exercise["reps"]}' if exercise.get('sets') else ''


def as_text(exercises: list[dict]) -> str:
    """The lines ``parse`` reads, for editing."""
    return '\n'.join(' '.join(filter(None, (e['name'], dose(e)))) for e in exercises)


# ── names ────────────────────────────────────────────────────

_OR = re.compile(r'\s+or\s+(?![^(]*\))', re.IGNORECASE)   # not inside brackets
# How the weight of an exercise is usually counted, by what its name says. The first that fits.
_USUAL_LOADS = tuple((load, re.compile(words)) for load, words in (
    ('band', r'\bbands?\b'),
    ('each', r'dumb-?bell|\bdbs?\b|kettle-?bell|goblet'),
    ('machine', r'machine|cable|rope|smith|pull-?down|push-?down|pec deck|leg press|leg curl|leg extension|hack squat|calf raise'),
    ('added', r'pull-?up|chin-?up|push-?up|\bdips?\b|plank|hanging|body-?weight|sit-?up|crunch|bridge|\bbug\b|bird dog|wall sit'
              r'|heel tap|stand from|circles?\b|lying|squeeze|straightening|knee lift|sit tall'),
    ('plates', r'bar-?bell|\bbar\b|dead-?lift|bench press|hip thrust|(?:back|front) squat|^squats?$'),
))


def alternatives(name: str) -> list[str]:
    """"Back squat or hack squat" is two exercises, each with a weight of its own."""
    return [part[0].upper() + part[1:] for part in map(str.strip, _OR.split(name)) if part]


def key_of(name: str) -> str:
    """What makes two names the same exercise: "Lat Pull-downs" is "lat pulldown"."""
    text = re.sub(r'\([^)]*\)', ' ', unicodedata.normalize('NFKC', name).casefold())
    words = []
    for word in re.split(r'[\s/,.\-–—]+', text):
        word = ''.join(c for c in word if unicodedata.category(c)[0] in 'LMN')
        words.append(word[:-1] if len(word) > 2 and word.endswith('s') else word)
    return (''.join(words) or name.strip())[:MAX_NAME]


def usual_load(name: str) -> str:
    """How its weight is probably counted (a ``LiftEntry.Load``), until they say otherwise."""
    text = name.casefold()
    return next((load for load, words in _USUAL_LOADS if words.search(text)), 'each')
