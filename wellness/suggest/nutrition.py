"""Putting a week of meals together.

What a meal contains is settled first and is not negotiable: allergies, intolerances, way of
eating, food customs, a clinician's advice and dislikes (``rules.NutritionLimits``). Time, budget
and what someone likes then shape the choice, and variety decides between what is left. When
there is a daily target (``targets``), servings are made bigger or smaller to come close to it.
Calories and macros are estimates (``nutrients``).

A dish comes from the library, or from the heavy model (``ai_meals``), which composes dishes of
the same ingredients. Both are a ``Dish`` here, so both are checked, measured and described in the
same way.
"""
from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .facts import Facts
from .food_library import ALL_MEALS, INGREDIENTS, MEALS, Meal
from .nutrients import LARGEST, PORTIONS, describe, fixed_kcal, macros, measured, scaled
from .rules import NutritionLimits
from .targets import Target, wants_protein

SLOTS = ('breakfast', 'mid_morning_snack', 'lunch', 'afternoon_snack', 'dinner', 'evening_snack')
_USUAL_SLOTS = ('breakfast', 'lunch', 'dinner')
_KIND = {'breakfast': 'breakfast', 'lunch': 'main', 'dinner': 'main'}
LONGEST_COOKING = {'under_15_min': 15, '15_to_30_min': 30, '30_to_60_min': 60}
# What helps with each thing people said they want to work on.
_HELPS = {
    'healthy_weight_gain': ('energy',), 'lose_body_fat': ('veg',),
    'eat_healthier': ('veg',), 'general_fitness': ('veg',), 'more_energy': ('veg',),
}
_ANIMALS = frozenset({'poultry', 'red_meat', 'beef', 'pork', 'fish', 'shellfish'})
# Roughly how much of a day each meal is, and how far a serving is stretched or shrunk.
_SHARE = {
    'breakfast': 25, 'mid_morning_snack': 8, 'lunch': 35, 'afternoon_snack': 10, 'dinner': 30, 'evening_snack': 8,
}
_SCALE = (0.75, LARGEST)
# Snacks added, in this order, when someone's usual meals would fall well short of their target.
_EXTRA_SNACKS = ('afternoon_snack', 'mid_morning_snack', 'evening_snack')

# What makes a dish salty, sweet or rich when nobody tagged it by hand.
_SALTY, _SWEET = frozenset({'soy_sauce', 'cheese'}), frozenset({'dates', 'raisins'})
_MOST_SWEET, _RICH = 20, (25, 0.4)     # grams; grams of fat and its share of the energy
# What the library eats without cooking, and what it cooks in a microwave. Anything else has to be
# cooked properly: raw chicken, eggs, fish and dals are not for a salad.
NO_COOKING, _MICROWAVE = 'none', 'microwave'
_NEEDS_NO_COOKING = frozenset(food for m in ALL_MEALS if not m.tools for food in m.ingredients)
_MICROWAVES = _NEEDS_NO_COOKING.union(*(m.ingredients for m in ALL_MEALS if _MICROWAVE in m.tools))
_HEAT = frozenset().union(*(m.tools for m in ALL_MEALS))


@dataclass(frozen=True)
class Dish:
    """A meal, and how much of everything goes into an ordinary serving of it."""

    meal: Meal
    portion: Mapping[str, int]
    built_from: tuple[str, ...]        # what ``MealEntry.built_from`` keeps, to check it again later


def _from_library(meal: Meal) -> Dish:
    return Dish(meal, PORTIONS[meal.key], (meal.key,))


def compose(title: str, portion: Mapping[str, int], cook_with: str = NO_COOKING, minutes: int = 0) -> Dish:
    """A dish that is not in the library, as something the same rules can judge. What it contains
    follows from its ingredients, and so does whether it is salty, sweet or rich."""
    portion = measured(portion)
    amounts, flags = macros(portion), set()
    if _SALTY & portion.keys():
        flags.add('salty')
    if sum(portion.get(food, 0) for food in _SWEET) > _MOST_SWEET:
        flags.add('sweet')
    if 'cheese' in portion or amounts.fat > _RICH[0] and 9 * amounts.fat > _RICH[1] * amounts.kcal:
        flags.add('rich')
    tools = frozenset() if cook_with == NO_COOKING else frozenset({cook_with})
    meal = Meal('', title, frozenset(), tuple(portion), minutes, tools, frozenset(flags), cost=2)
    return Dish(meal, portion, tuple(f'{food}:{grams}' for food, grams in portion.items()))


def meals_in(built_from: Iterable[str]) -> list[Meal | None]:
    """The meal an entry was built from, to check it again. ``None`` for what is not known (any more)."""
    parts = [str(part).partition(':') for part in built_from]
    if not any(colon for _, colon, _ in parts):
        return [MEALS.get(key) for key, _, _ in parts]
    if not all(food in INGREDIENTS and grams.isdecimal() for food, _, grams in parts):
        return [None]
    return [compose('', {food: int(grams) for food, _, grams in parts}).meal]


def heat_sources(facts: Facts) -> list[str]:
    """What they can cook with, of the things the library uses."""
    return sorted(_kitchen(facts) & _HEAT)


def can_be_made(foods: Iterable[str], cook_with: str) -> bool:
    """Whether everything in a dish can be eaten when it is made like that."""
    if cook_with == NO_COOKING:
        return _NEEDS_NO_COOKING.issuperset(foods)
    return cook_with != _MICROWAVE or _MICROWAVES.issuperset(foods)


def slots_for(facts: Facts) -> list[str]:
    """The meals and snacks someone has, in the order of the day."""
    usual = facts.items('food.meal_slots') or _USUAL_SLOTS
    return [slot for slot in SLOTS if slot in usual]


def slots_to_fill(facts: Facts, limits: NutritionLimits, target: Target | None) -> list[str]:
    """Their usual meals and the snacks that go on top, in the order of the day."""
    return sorted(slots_for(facts) + extra_slots(facts, limits, target), key=SLOTS.index)


def extra_slots(facts: Facts, limits: NutritionLimits, target: Target | None) -> list[str]:
    """The snacks to suggest on top of their usual meals to come near the target."""
    if target is None:
        return []

    def typical(slot):
        kcal = sorted(macros(PORTIONS[m.key]).kcal for m in _pool(facts, limits, _KIND.get(slot, 'snack')))
        return kcal[len(kcal) // 2] if kcal else 0

    usual = slots_for(facts)
    planned, extra = sum(typical(slot) for slot in usual), []
    for snack in _EXTRA_SNACKS:
        if 1.5 * planned >= target.kcal:  # within reach of ordinary-sized servings made bigger
            break
        if snack not in usual and typical(snack):
            extra.append(snack)
            planned += typical(snack)
    return extra


def build_week(
    facts: Facts, limits: NutritionLimits, own: Mapping[tuple[int, str], int | None], rng: random.Random,
    target: Target | None = None, chosen: Mapping[tuple[int, str], Dish] | None = None,
) -> tuple[list[dict], list[str]]:
    """The meals to suggest, as values for ``MealEntry``, and the slots nothing fits.

    ``own`` holds the (day, slot) pairs that already have something of theirs, with its
    calories where they gave them. ``chosen`` has the dishes for the slots that were decided
    already; the library fills the others.
    """
    slots, chosen = slots_to_fill(facts, limits, target), chosen or {}
    pools = {slot: _pool(facts, limits, _KIND.get(slot, 'snack')) for slot in slots}
    liking = _Liking(facts)
    week, used, yesterday, gaps = [], Counter(), set(), set()
    for day in range(7):
        today, dishes = set(), []
        for slot in slots:
            if (day, slot) in own:
                continue
            if (day, slot) in chosen:
                dishes.append((slot, chosen[day, slot]))
                continue
            pool = pools[slot]
            if not pool:
                gaps.add(slot)
                continue
            fresh = [m for m in pool if m.key not in today | yesterday] or [m for m in pool if m.key not in today] or pool
            share = target and target.kcal * _SHARE[slot] / sum(_SHARE[s] for s in slots)
            weights = [liking(m) * 0.2 ** used[m.key] * _fit(m, share) for m in fresh]
            meal = rng.choices(fresh, weights)[0]
            used[meal.key] += 1
            today.add(meal.key)
            dishes.append((slot, _from_library(meal)))
        factor = _serving(target, day, slots, dishes, own) if target else 1
        for slot, dish in dishes:
            portion = scaled(dish.portion, factor)
            if not dish.meal.key:
                portion = measured(portion)
            amounts = macros(portion)
            week.append({
                'day': day, 'slot': slot, 'title': dish.meal.title,
                'minutes': dish.meal.minutes if dish.meal.minutes > 2 else None,
                'details': f'For one: {describe(portion)}.', 'built_from': list(dish.built_from),
                'calories': round(amounts.kcal), 'protein_g': round(amounts.protein),
                'carbs_g': round(amounts.carbs), 'fat_g': round(amounts.fat),
            })
        yesterday = today
    return week, [slot for slot in slots if slot in gaps]


def _fit(meal: Meal, share: float | None) -> float:
    """Less for a meal whose ordinary serving is far from what the slot should give."""
    if not share:
        return 1
    ratio = share / max(macros(PORTIONS[meal.key]).kcal, 1)
    return min(1.0, 1.4 / ratio, ratio / 0.8) ** 2


def _serving(target: Target, day: int, slots, dishes, own) -> float:
    """How much to scale that day's suggestions by, around what is already theirs."""
    if not dishes:
        return 1
    mine = [kcal for (on, _), kcal in own.items() if on == day]
    if mine and all(kcal is not None for kcal in mine):
        wanted = target.kcal - sum(mine)
    else:
        wanted = target.kcal * sum(_SHARE[slot] for slot, _ in dishes) / sum(_SHARE[slot] for slot in slots)
    portions = [dish.portion for _, dish in dishes]
    standard = sum(macros(p).kcal for p in portions)
    fixed = sum(fixed_kcal(p) for p in portions)
    factor = (wanted - fixed) / (standard - fixed) if standard > fixed else 1
    return min(max(factor, _SCALE[0]), _SCALE[1])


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
    quick = [m for m in possible if m.minutes <= LONGEST_COOKING.get(facts.value('food.cooking_time'), 999)]
    cheap = [m for m in quick if m.cost < 3 or facts.value('food.budget') != 'tight']
    return next((pool for pool in (cheap, quick) if len(pool) >= 3), possible)


class _Liking:
    """How well a meal suits someone, among the meals they can have."""

    def __init__(self, facts: Facts):
        self.likes = facts.items('food.liked_foods')
        self.helps = {flag for focus in facts.items('goals.focus_areas') for flag in _HELPS.get(focus, ())}
        self.protein = wants_protein(facts)
        self.budget = facts.value('food.budget')
        self.mostly_plants = facts.value('food.dietary_pattern') == 'flexitarian'

    def __call__(self, meal: Meal) -> float:
        weight = 3.0 if any(meal.has(food) for food in self.likes) else 1.0
        weight *= 1.7 ** len(self.helps & meal.flags)
        if self.protein:  # grams of protein in every 100 kcal, around 4.5 for a typical meal
            amounts = macros(PORTIONS[meal.key])
            weight *= min(max(amounts.protein * 100 / max(amounts.kcal, 1) / 4.5, 0.5), 2.0) ** 2
        if self.budget != 'flexible':
            weight *= {1: 1.0, 2: 0.6 if self.budget == 'tight' else 1.0, 3: 0.5}[meal.cost]
        if self.mostly_plants and meal.contains & _ANIMALS:
            weight *= 0.3
        return weight
