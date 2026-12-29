"""Putting a week of meals together.

What a meal contains is settled first and is not negotiable: allergies, intolerances, way of
eating, food customs, a clinician's advice and dislikes (``rules.NutritionLimits``). Time, budget
and what someone likes then shape the choice, and variety decides between what is left.
No calories, portions or targets: these are ideas for meals, not a diet.
"""
from __future__ import annotations

import random
from collections import Counter

from .facts import Facts
from .food_library import ALL_MEALS, Meal
from .rules import NutritionLimits

SLOTS = ('breakfast', 'mid_morning_snack', 'lunch', 'afternoon_snack', 'dinner', 'evening_snack')
_USUAL_SLOTS = ('breakfast', 'lunch', 'dinner')
_KIND = {'breakfast': 'breakfast', 'lunch': 'main', 'dinner': 'main'}
_LONGEST_COOKING = {'under_15_min': 15, '15_to_30_min': 30, '30_to_60_min': 60}
# What helps with each thing people said they want to work on.
_HELPS = {
    'build_muscle': ('protein',), 'get_stronger': ('protein',), 'sport_performance': ('protein',),
    'healthy_weight_gain': ('protein', 'energy'), 'lose_body_fat': ('veg', 'protein'),
    'eat_healthier': ('veg',), 'general_fitness': ('veg',), 'more_energy': ('veg',),
}
_ANIMALS = frozenset({'poultry', 'red_meat', 'beef', 'pork', 'fish', 'shellfish'})


def slots_for(facts: Facts) -> list[str]:
    """The meals and snacks someone has, in the order of the day."""
    usual = facts.items('food.meal_slots') or _USUAL_SLOTS
    return [slot for slot in SLOTS if slot in usual]


def build_week(
    facts: Facts, limits: NutritionLimits, own: set[tuple[int, str]], rng: random.Random,
) -> tuple[list[dict], list[str]]:
    """The meals to suggest, as values for ``MealEntry``, and the slots nothing fits.

    ``own`` holds the (day, slot) pairs that already have something of theirs.
    """
    slots = slots_for(facts)
    pools = {slot: _pool(facts, limits, _KIND.get(slot, 'snack')) for slot in slots}
    liking = _Liking(facts)
    week, used, yesterday = [], Counter(), set()
    for day in range(7):
        today = set()
        for slot in slots:
            if (day, slot) in own or not pools[slot]:
                continue
            pool = pools[slot]
            fresh = [m for m in pool if m.key not in today | yesterday] or [m for m in pool if m.key not in today] or pool
            meal = rng.choices(fresh, [liking(m) * 0.2 ** used[m.key] for m in fresh])[0]
            used[meal.key] += 1
            today.add(meal.key)
            week.append({
                'day': day, 'slot': slot, 'title': meal.title,
                'minutes': meal.minutes if meal.minutes > 2 else None,
                'details': f'Made with {meal.made_with}.', 'built_from': [meal.key],
            })
        yesterday = today
    return week, [slot for slot in slots if not pools[slot]]


def _kitchen(facts: Facts) -> set[str]:
    tools = facts.value('food.cooking_resources')
    if tools is None:
        return {'stovetop'}  # nobody said, so assume the one thing most kitchens have
    tools = set(tools) - {'no_cooking_facilities'}
    return tools | {'stovetop', 'oven', 'microwave'} if 'full_kitchen' in tools else tools


def _pool(facts: Facts, limits: NutritionLimits, kind: str) -> list[Meal]:
    kitchen, dislikes = _kitchen(facts), facts.items('food.disliked_foods')
    possible = [
        m for m in ALL_MEALS
        if kind in m.kinds and limits.allows(m)
        and (not m.tools or m.tools & kitchen)
        and not any(m.has(food) for food in dislikes)
    ]
    # Time and money are preferences: better a slower or dearer meal than the same one every day.
    quick = [m for m in possible if m.minutes <= _LONGEST_COOKING.get(facts.value('food.cooking_time'), 999)]
    cheap = [m for m in quick if m.cost < 3 or facts.value('food.budget') != 'tight']
    return next((pool for pool in (cheap, quick) if len(pool) >= 3), possible)


class _Liking:
    """How well a meal suits someone, among the meals they can have."""

    def __init__(self, facts: Facts):
        self.likes = facts.items('food.liked_foods')
        self.helps = {flag for focus in facts.items('goals.focus_areas') for flag in _HELPS.get(focus, ())}
        if 'high_protein' in facts.items('health.clinician_dietary_advice'):
            self.helps.add('protein')
        self.budget = facts.value('food.budget')
        self.mostly_plants = facts.value('food.dietary_pattern') == 'flexitarian'

    def __call__(self, meal: Meal) -> float:
        weight = 3.0 if any(meal.has(food) for food in self.likes) else 1.0
        weight *= 1.7 ** len(self.helps & meal.flags)
        if self.budget != 'flexible':
            weight *= {1: 1.0, 2: 0.6 if self.budget == 'tight' else 1.0, 3: 0.5}[meal.cost]
        if self.mostly_plants and meal.contains & _ANIMALS:
            weight *= 0.3
        return weight
