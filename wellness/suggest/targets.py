"""An estimate of the calories and macronutrients for a day, when one is safe to give.

It is worked out from the current weight, how active someone is and the goal they ranked first.
It is left out where food is part of looking after someone's health
(``rules.food_health_stops``), and a deficit is only suggested when their height says they are
not already light and their health answers are known and clear. docs/wellness.md explains the
numbers.
"""
from __future__ import annotations

from dataclasses import dataclass

from .facts import Facts
from .rules import FINISH_ONBOARDING, NO_EFFECT_ON_FOOD, NOT_READY, food_health_stops

WEIGHT, HEIGHT = 'weight', 'body.height_cm'
# Rough energy needs per kg of body weight, by how active someone is.
_PER_KG = {'sedentary': 29, 'lightly_active': 31, 'moderately_active': 34, 'very_active': 37}
_GOALS = ('lose_body_fat', 'build_muscle', 'healthy_weight_gain')
_PROTEIN_GOALS = frozenset({'lose_body_fat', 'build_muscle', 'get_stronger', 'sport_performance', 'healthy_weight_gain'})
_FLOOR = 1500   # a deficit never goes below this


@dataclass(frozen=True)
class Target:
    kcal: int
    protein: int
    carbs: int
    fat: int
    basis: str
    # Each (text, what would change it or '').
    notes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class NoTarget:
    reason: str
    fix: str = ''   # WEIGHT, or a question that would make a target possible


def wants_protein(facts: Facts) -> bool:
    return bool(
        _PROTEIN_GOALS & set(facts.items('goals.focus_areas'))
        or 'high_protein' in facts.items('health.clinician_dietary_advice')
    )


def daily_target(facts: Facts) -> Target | NoTarget:
    if not facts.ready:
        return NoTarget(NOT_READY.text, FINISH_ONBOARDING)
    if food_health_stops(facts):
        return NoTarget(
            "We don't set calorie or macro targets because of something you told us about your health. "
            'A doctor or dietitian who knows you can.'
        )
    weight = facts.value('body.weight_kg')
    if weight is None:
        return NoTarget('Log your weight to see an estimated daily calorie and macro target.', WEIGHT)

    notes: list[tuple[str, str]] = []
    if not facts.knows('body.weight_kg'):
        notes.append(('It has been a while since your last weight. Log it again to keep this accurate.', WEIGHT))
    height = facts.value('body.height_cm')
    bmi = weight / (height / 100) ** 2 if height else None
    reference = weight
    if bmi and bmi > 30:  # most of the extra weight needs little energy or protein
        healthy = 25 * (height / 100) ** 2
        reference = healthy + 0.4 * (weight - healthy)
    per_kg = _PER_KG.get(facts.value('activity.current_level'), 29)
    if facts.value('body.age_range') == '55+':
        per_kg -= 2
    kcal = maintenance = per_kg * reference

    health = (
        set(facts.items('health.conditions')) | set(facts.items('health.medication_categories'))
    ) - NO_EFFECT_ON_FOOD
    known = facts.knows('health.conditions') and facts.knows('health.medication_categories')
    goal = next((focus for focus in facts.items('goals.focus_areas') if focus in _GOALS), '')
    aim = 'to hold your weight'
    if goal == 'lose_body_fat':
        if bmi is None:
            notes.append(('Add your height to get a target for losing fat.', HEIGHT))
        elif bmi < 20:
            notes.append(("We keep to maintenance: at your height and weight we don't suggest eating less.", ''))
        elif health:
            notes.append((
                'We keep to maintenance because of a health condition or medicine you told us about. '
                'Ask your doctor before eating less.', '',
            ))
        elif not known:
            notes.append(('Answer the health questions to get a target for losing fat.', 'health.conditions'))
        else:
            kcal = max(maintenance - min(500, 0.2 * maintenance), min(maintenance, _FLOOR))
            aim = 'a modest deficit for losing fat'
    elif goal == 'build_muscle':
        kcal, aim = maintenance + 250, 'a small surplus for building muscle'
    elif goal == 'healthy_weight_gain':
        kcal, aim = maintenance + 350, 'a surplus for gaining weight'
    kcal = 50 * round(kcal / 50)

    per_kg_protein = 1.6 if wants_protein(facts) and known and not health else 1.2
    protein = min(round(per_kg_protein * reference), round(0.35 * kcal / 4))
    fat = round(max(0.28 * kcal / 9, 0.6 * reference))
    carbs = round((kcal - 4 * protein - 9 * fat) / 4)
    return Target(
        kcal, protein, carbs, fat,
        f'Estimated from your weight ({weight:g} kg), how active you are and your goal: {aim}.',
        tuple(notes),
    )
