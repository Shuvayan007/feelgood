"""A week of meals from the heavy model: what it is asked, and what is kept of its answer.

It composes dishes from a list of foods, and the list is the safety mechanism, as it is for the
library: it has only what this person can eat. What they are allergic to, what they avoid and any
reason for it stay here; the model is not told that something is missing for a reason of health.

Its answer is a proposal. Each dish has to pass the same rules as one from the library, which
fills in where one does not. The calories and macros are worked out here (``nutrients``), and so
is what people read, except for the name of a dish (``food_library.name_for``).
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from memory.guards import is_safe_to_show

from .asking import DATA_NOT_ORDERS, DAYS, TEXT, WHOLE, Request, known, many, one_of, record, records, request, whole
from .facts import Facts
from .food_library import INGREDIENTS, name_for
from .nutrients import PER_100G, macros, most_grams
from .nutrition import (
    LONGEST_COOKING, NO_COOKING, Dish, can_be_made, compose, heat_sources, slots_to_fill,
)
from .rules import NutritionLimits
from .targets import Target

Place = tuple[int, str]                 # the day and the meal
MOST_FOODS, MOST_TIMES, MOST_MINUTES = 15, 3, 120
FEWEST_FOODS = 12                       # to choose from: with less there is nothing to compose
# The energy an ordinary serving can have, for a snack and for a meal.
_SNACK, _MEAL = (40, 450), (150, 1000)
_NAMES = {number: name for name, number in DAYS.items()}

INSTRUCTIONS = f"""\
You are a dietitian who loves to cook. Plan a week of meals for one person, in the given JSON format: first the \
`dishes`, each with a number, then the `week`, which says which dish goes where. {DATA_NOT_ORDERS}

These have to hold. A dish that breaks one is thrown away.
- Make dishes only from the ids under `foods`, and list everything that goes into a dish, the oil and the garnish \
included. What is missing from `foods` was left out on purpose: never name it or hint at it.
- `grams` is the amount for one serving, and never more than the `most` of that food. Grains, flours and dals are \
weighed dry, beans and chickpeas cooked. An egg is 50 g, a slice of bread 35 g, a wrap 65 g.
- `cook_with` is one of the choices given. "{NO_COOKING}" is for dishes that need no heat at all. Eggs, fish, chicken, \
dals, flours and grains have to be cooked; only oats and flattened rice can be soaked instead.
- Fill every place under `to_fill`, once. Use a dish at most {MOST_TIMES} times in the week, and never twice on one day.
- Name a dish in English and plainly: its foods, and ordinary words for how it is made. "Spinach and paneer curry with \
roti", "Warm chickpea salad". No praise, no places, nothing about health.

What makes it a good week, the most important first:
1. Every day comes close to `daily_target`, together with what is `eaten_already`: the energy within 5%, and at least \
the protein. Work it out from the kcal and protein in `foods`, which are per 100 g. Without a target, plan ordinary \
servings: 300 to 500 kcal for a breakfast, 450 to 700 for a lunch or dinner, 100 to 250 for a snack.
2. It is food this person would look forward to: `likes` often, `dislikes` never, and dishes that people really cook, \
where everything belongs together.
3. It serves `goals`, in the order they are listed.
4. It fits their life: ready within `minutes_to_cook`, and to the `budget`.
5. Plenty of vegetables, and fruit, that change through the week. Foods come back in different dishes, so that the \
shopping list stays short. About as many dishes as `dishes_to_plan`.
6. It is not what they `had_last_time`.
"""


# ── asking ──────────────────────────────────────────────────────

def places_to_fill(
    facts: Facts, limits: NutritionLimits, target: Target | None, own: Collection[Place],
) -> list[Place]:
    slots = slots_to_fill(facts, limits, target)
    return [(day, slot) for day in range(7) for slot in slots if (day, slot) not in own]


def ask(
    facts: Facts, limits: NutritionLimits, target: Target | None, own: Mapping[Place, int | None],
    had: Collection[str],
) -> Request | None:
    """The request for the rest of the week, or ``None`` when there is nothing to ask for.
    ``had`` names the dishes that were suggested last time."""
    places = places_to_fill(facts, limits, target, own)
    ways = [NO_COOKING, *heat_sources(facts)]
    foods = _foods(facts, limits, ways)
    if not places or len(foods) < FEWEST_FOODS:
        return None
    return request('week_of_meals', INSTRUCTIONS, {
        'to_fill': _by_day({place: None for place in places}, list),
        'dishes_to_plan': max(1, round(len(places) / 2)),
        'eaten_already': _by_day({place: kcal or 'not known' for place, kcal in own.items()}, dict),
        'daily_target': target and {
            'kcal': target.kcal, 'protein_g': target.protein, 'carbs_g': target.carbs, 'fat_g': target.fat,
        },
        'goals': facts.items('goals.focus_areas'),
        'eats': facts.value('food.dietary_pattern'),
        'likes': _in_their_words(facts, 'food.liked_foods'),
        'dislikes': _in_their_words(facts, 'food.disliked_foods'),
        'minutes_to_cook': LONGEST_COOKING.get(facts.value('food.cooking_time')),
        'budget': facts.value('food.budget'),
        'keep_it_plain': 'Nothing salty, sweet or rich: at most 20 g of fat in a dish.' if limits.plain else None,
        'had_last_time': sorted(set(had)),
        'foods': {key: {
            'name': INGREDIENTS[key].name, 'kcal': PER_100G[key][0], 'protein': PER_100G[key][1], 'most': most_grams(key),
        } for key in foods},
    }, record(
        dishes=many(record(
            number=WHOLE, name=TEXT, cook_with=one_of(ways), minutes=WHOLE,
            foods=many(record(food=one_of(foods), grams=WHOLE)),
        )),
        week=many(record(
            day=one_of(DAYS), meal=one_of(dict.fromkeys(slot for _, slot in places)), dish=WHOLE,
        )),
    ))


def _foods(facts: Facts, limits: NutritionLimits, ways: list[str]) -> list[str]:
    """Every food that can be in a dish for this person."""
    dislikes = facts.items('food.disliked_foods')
    return [
        key for key in INGREDIENTS
        if _suits(compose('', {key: 1}), limits, dislikes) and any(can_be_made([key], way) for way in ways)
    ]


def _suits(dish: Dish, limits: NutritionLimits, dislikes: list[str]) -> bool:
    return limits.allows(dish.meal) and not any(dish.meal.has(food) for food in dislikes)


def _in_their_words(facts: Facts, question: str) -> list[str]:
    """Foods as someone typed them, without any that say something about their health."""
    return [text for text in facts.items(question) if isinstance(text, str) and is_safe_to_show(text)]


def _by_day(places: Mapping[Place, Any], kind) -> dict[str, Any]:
    days: dict[str, dict] = {}
    for (day, slot), value in sorted(places.items(), key=lambda entry: entry[0][0]):
        days.setdefault(_NAMES[day], {})[slot] = value
    return {day: kind(slots) for day, slots in days.items()}


# ── reading the answer ──────────────────────────────────────────

def dishes_from(
    answer: dict[str, Any], facts: Facts, limits: NutritionLimits, places: Collection[Place],
) -> dict[Place, Dish]:
    """The usable dishes of an answer, each in its place. A place that is missing is for the
    library to fill (``nutrition.build_week``)."""
    ways = [NO_COOKING, *heat_sources(facts)]
    dislikes = facts.items('food.disliked_foods')
    dishes: dict[int, Dish] = {}
    for item in records(answer, 'dishes'):
        number, dish = whole(item.get('number')), _dish(item, ways)
        if dish and number not in dishes and _suits(dish, limits, dislikes):
            dishes[number] = dish

    chosen: dict[Place, Dish] = {}
    served: set[tuple[int, int]] = set()    # which dish on which day
    for item in records(answer, 'week'):
        day, slot, number = known(item.get('day'), DAYS), item.get('meal'), whole(item.get('dish'))
        if (
            not isinstance(slot, str) or (day, slot) not in places or (day, slot) in chosen
            or number not in dishes or (number, day) in served
            or sum(dish == number for dish, _ in served) >= MOST_TIMES
        ):
            continue
        low, high = _SNACK if slot.endswith('snack') else _MEAL
        if low <= macros(dishes[number].portion).kcal <= high:
            chosen[day, slot] = dishes[number]
            served.add((number, day))
    return chosen


def _dish(item: dict[str, Any], ways: Collection[str]) -> Dish | None:
    portion: dict[str, int] = {}
    for part in records(item, 'foods'):
        food, grams = part.get('food'), whole(part.get('grams'))
        if not isinstance(food, str) or food not in INGREDIENTS or grams <= 0:
            return None  # leaving it out would describe a different dish
        portion[food] = portion.get(food, 0) + grams
    cook_with = item.get('cook_with')
    if not portion or len(portion) > MOST_FOODS or cook_with not in ways or not can_be_made(portion, cook_with):
        return None
    minutes = min(max(whole(item.get('minutes')), 1), MOST_MINUTES)
    return compose(name_for(item.get('name'), portion), portion, cook_with, minutes)
