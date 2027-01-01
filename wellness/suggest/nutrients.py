"""Calories and macronutrients: what each ingredient has per 100 g, and how much of it one
serving of each meal uses.

Grains, flours and dals are weighed dry (as they are bought); beans and chickpeas cooked. The
values are rounded from common food composition tables and the portions are ordinary single
servings, so every total is an estimate. A dietitian should check both before real people rely
on them. What a meal *contains* is defined in ``food_library``; this only says how much.
"""
from __future__ import annotations

from dataclasses import dataclass

from .food_library import INGREDIENTS

LARGEST = 1.75   # how far an ordinary serving is ever stretched

# ingredient: (kcal, protein g, carbohydrate g, fat g) per 100 g
PER_100G: dict[str, tuple[float, float, float, float]] = {
    'rice': (360, 7.0, 79.0, 0.6), 'flattened_rice': (354, 7.0, 77.0, 1.2), 'rice_noodles': (364, 6.0, 80.0, 0.6),
    'oats': (379, 13.2, 67.7, 6.5), 'wheat_flour': (340, 13.2, 72.0, 2.5), 'bread': (250, 12.0, 43.0, 3.5),
    'wrap': (300, 9.0, 50.0, 7.5), 'pasta': (348, 13.0, 71.0, 2.5), 'semolina': (360, 12.7, 73.0, 1.1),
    'broken_wheat': (342, 12.3, 76.0, 1.3), 'couscous': (376, 12.8, 77.4, 0.6), 'quinoa': (368, 14.1, 64.2, 6.1),
    'ragi': (328, 7.3, 72.0, 1.3), 'corn': (86, 3.3, 19.0, 1.4), 'potato': (77, 2.0, 17.5, 0.1),
    'sweet_potato': (86, 1.6, 20.1, 0.1),
    'lentils': (352, 24.6, 63.4, 1.1), 'toor_dal': (343, 21.7, 62.8, 1.5), 'moong_dal': (347, 24.0, 62.6, 1.2),
    'urad_dal': (341, 25.2, 59.0, 1.6), 'chickpeas': (164, 8.9, 27.4, 2.6), 'roasted_chana': (369, 22.0, 58.0, 5.2),
    'kidney_beans': (127, 8.7, 22.8, 0.5), 'black_beans': (132, 8.9, 23.7, 0.5), 'white_beans': (139, 9.7, 25.1, 0.4),
    'gram_flour': (387, 22.4, 57.8, 6.7), 'peas': (81, 5.4, 14.5, 0.4), 'green_beans': (31, 1.8, 7.0, 0.2),
    'moong_sprouts': (30, 3.0, 5.9, 0.2), 'tofu': (144, 17.3, 2.8, 8.7), 'soya_chunks': (345, 52.0, 33.0, 0.5),
    'edamame': (121, 11.9, 8.9, 5.2), 'soy_milk': (43, 3.3, 3.0, 1.8), 'soy_sauce': (53, 8.1, 4.9, 0.6),
    'peanut_butter': (588, 25.0, 20.0, 50.0), 'almonds': (579, 21.2, 21.6, 49.9), 'walnuts': (654, 15.2, 13.7, 65.2),
    'coconut': (354, 3.3, 15.2, 33.5), 'coconut_milk': (197, 2.2, 2.8, 21.3), 'tahini': (595, 17.0, 21.2, 53.8),
    'pumpkin_seeds': (559, 30.2, 10.7, 49.1), 'chia_seeds': (486, 16.5, 42.1, 30.7), 'fox_nuts': (347, 9.7, 76.9, 0.1),
    'mustard_seeds': (508, 26.1, 28.1, 36.2),
    'milk': (61, 3.2, 4.8, 3.3), 'curd': (61, 3.5, 4.7, 3.3), 'paneer': (265, 18.3, 3.4, 20.0),
    'cheese': (403, 24.9, 1.3, 33.1), 'buttermilk': (40, 3.3, 4.8, 0.9), 'eggs': (143, 12.6, 0.7, 9.5),
    'white_fish': (96, 19.0, 0.0, 1.8), 'salmon': (208, 20.4, 0.0, 13.4), 'tuna': (116, 25.5, 0.0, 0.8),
    'prawns': (85, 20.1, 0.0, 0.5), 'chicken': (120, 22.5, 0.0, 2.6),
    'onion': (40, 1.1, 9.3, 0.1), 'garlic': (149, 6.4, 33.1, 0.5), 'ginger': (80, 1.8, 17.8, 0.8),
    'tomato': (18, 0.9, 3.9, 0.2), 'bell_pepper': (31, 1.0, 6.0, 0.3), 'aubergine': (25, 1.0, 5.9, 0.2),
    'spinach': (23, 2.9, 3.6, 0.4), 'okra': (33, 1.9, 7.5, 0.2), 'cauliflower': (25, 1.9, 5.0, 0.3),
    'cabbage': (25, 1.3, 5.8, 0.1), 'broccoli': (34, 2.8, 6.6, 0.4), 'carrot': (41, 0.9, 9.6, 0.2),
    'cucumber': (15, 0.7, 3.6, 0.1), 'lettuce': (15, 1.4, 2.9, 0.2), 'mushroom': (22, 3.1, 3.3, 0.3),
    'pumpkin': (26, 1.0, 6.5, 0.1), 'bottle_gourd': (15, 0.6, 3.4, 0.0), 'courgette': (17, 1.2, 3.1, 0.3),
    'avocado': (160, 2.0, 8.5, 14.7),
    'banana': (89, 1.1, 22.8, 0.3), 'apple': (52, 0.3, 13.8, 0.2), 'orange': (47, 0.9, 11.8, 0.1),
    'lemon': (29, 1.1, 9.3, 0.3), 'berries': (45, 0.8, 10.5, 0.4), 'papaya': (43, 0.5, 10.8, 0.3),
    'pear': (57, 0.4, 15.2, 0.1), 'guava': (68, 2.6, 14.3, 1.0), 'pomegranate': (83, 1.7, 18.7, 1.2),
    'dates': (282, 2.5, 75.0, 0.4), 'raisins': (299, 3.1, 79.2, 0.5),
    'oil': (884, 0.0, 0.0, 100.0), 'spices': (300, 12.0, 50.0, 10.0), 'cinnamon': (247, 4.0, 80.6, 1.2),
    'chilli': (40, 1.9, 8.8, 0.4), 'black_pepper': (251, 10.4, 63.9, 3.3), 'curry_leaves': (108, 6.1, 18.7, 1.0),
    'coriander_leaves': (23, 2.1, 3.7, 0.5), 'herbs': (36, 3.0, 6.3, 0.8), 'tamarind': (239, 2.8, 62.5, 0.6),
}
# Counted rather than weighed: (grams each, one, several)
_UNITS = {'eggs': (50, 'egg', 'eggs'), 'bread': (35, 'slice of wholegrain bread', 'slices of wholegrain bread'),
          'wrap': (65, 'wholewheat wrap', 'wholewheat wraps')}
# Left as they are when a serving is made bigger or smaller: vegetables, flavourings and a wrap.
_FIXED = frozenset(
    'onion garlic ginger tomato bell_pepper aubergine spinach okra cauliflower cabbage broccoli carrot cucumber '
    'lettuce mushroom pumpkin bottle_gourd courgette green_beans moong_sprouts lemon spices cinnamon chilli '
    'black_pepper curry_leaves coriander_leaves herbs tamarind mustard_seeds soy_sauce wrap'.split()
)


def _portions(text: str) -> dict[str, int]:
    return {name: int(grams) for name, grams in (part.split(':') for part in text.split())}


# meal: grams of each ingredient in one serving
PORTIONS: dict[str, dict[str, int]] = {key: _portions(text) for key, text in {
    # breakfasts
    'poha': 'flattened_rice:60 onion:40 peas:30 carrot:30 mustard_seeds:2 curry_leaves:2 spices:2 chilli:3 lemon:10 coriander_leaves:5 oil:10',
    'idli_sambar': 'rice:50 urad_dal:20 toor_dal:25 carrot:30 pumpkin:40 tomato:40 tamarind:5 mustard_seeds:2 curry_leaves:2 spices:3 chilli:3 oil:7',
    'dosa_chutney': 'rice:60 urad_dal:20 coconut:25 ginger:3 mustard_seeds:2 curry_leaves:2 oil:10',
    'upma': 'semolina:60 onion:40 carrot:30 peas:30 ginger:3 mustard_seeds:2 curry_leaves:2 lemon:5 oil:10',
    'besan_chilla': 'gram_flour:60 onion:40 tomato:40 coriander_leaves:5 spices:2 chilli:3 oil:10',
    'vegetable_dalia': 'broken_wheat:50 moong_dal:20 carrot:40 peas:30 onion:40 spices:2 oil:8',
    'savoury_oats': 'oats:50 carrot:40 peas:40 tomato:50 spices:2 oil:7',
    'banana_oats': 'oats:50 milk:200 banana:100 cinnamon:2',
    'soy_oats': 'oats:50 soy_milk:250 apple:100 walnuts:15',
    'overnight_oats': 'oats:45 curd:150 berries:80 chia_seeds:10',
    'curd_bowl': 'curd:200 banana:100 pumpkin_seeds:15',
    'scrambled_eggs': 'eggs:100 tomato:60 oil:5 bread:70 black_pepper:1',
    'boiled_eggs_toast': 'eggs:100 bread:70 orange:130',
    'spinach_omelette': 'eggs:100 spinach:50 bell_pepper:50 onion:30 oil:7 black_pepper:1',
    'avocado_toast': 'bread:70 avocado:60 chickpeas:60 lemon:5 black_pepper:1',
    'peanut_toast': 'bread:70 peanut_butter:20 banana:100',
    'paneer_paratha': 'wheat_flour:70 paneer:60 coriander_leaves:5 spices:2 oil:10 curd:100',
    'ragi_porridge': 'ragi:40 milk:200 banana:100',
    'ragi_coconut': 'ragi:40 coconut_milk:60 dates:20',
    'coconut_rice_porridge': 'rice:40 coconut_milk:80 banana:100',
    'sweet_potato_hash': 'sweet_potato:150 spinach:60 black_beans:80 spices:2 oil:8',
    'potato_pea_hash': 'potato:180 peas:60 lemon:5 coriander_leaves:5 spices:2 oil:8',
    'lemon_rice': 'rice:65 carrot:40 lemon:15 ginger:3 curry_leaves:2 oil:10',
    'tofu_scramble': 'tofu:120 bell_pepper:50 spinach:40 spices:2 oil:7 bread:70',
    'fruit_coconut_bowl': 'banana:100 apple:100 papaya:100 coconut:20 lemon:5',
    'apple_oats': 'oats:50 milk:200 apple:100 cinnamon:1',
    'orange_oats': 'oats:50 orange:200 apple:80',
    'curd_poha': 'flattened_rice:40 curd:150 banana:100',
    'banana_poha': 'flattened_rice:45 banana:100 papaya:100',
    'curd_papaya': 'curd:200 papaya:100 banana:60',
    # lunches and dinners
    'dal_rice_spinach': 'toor_dal:45 rice:75 spinach:80 onion:40 garlic:5 tomato:50 spices:3 oil:10',
    'rajma_rice': 'kidney_beans:150 rice:75 onion:50 garlic:5 ginger:5 tomato:80 spices:3 oil:10 cucumber:80 lemon:10',
    'chana_roti': 'chickpeas:150 wheat_flour:70 onion:50 garlic:5 ginger:5 tomato:80 spices:3 oil:10 cucumber:80',
    'chana_spinach_rice': 'chickpeas:130 spinach:100 rice:70 onion:40 garlic:5 tomato:60 spices:3 oil:10',
    'khichdi': 'rice:60 moong_dal:40 carrot:40 peas:40 ginger:3 spices:3 oil:10',
    'sambar_rice': 'toor_dal:40 rice:75 carrot:40 pumpkin:50 okra:40 tomato:40 tamarind:5 mustard_seeds:2 curry_leaves:2 spices:3 oil:8',
    'okra_dal_rice': 'okra:120 toor_dal:40 rice:70 tomato:40 ginger:3 spices:3 oil:12',
    'gourd_dal_rice': 'bottle_gourd:150 moong_dal:45 rice:70 tomato:40 ginger:3 spices:3 oil:10',
    'aubergine_lentil_rice': 'aubergine:150 lentils:45 rice:70 onion:40 garlic:5 tomato:60 spices:3 oil:10',
    'aloo_gobi_roti': 'potato:100 cauliflower:150 ginger:3 tomato:40 spices:3 oil:10 wheat_flour:60 moong_dal:30',
    'potato_spinach_rice': 'potato:150 spinach:100 ginger:3 tomato:50 spices:3 oil:10 rice:65',
    'pumpkin_coconut_rice': 'pumpkin:200 coconut_milk:80 ginger:3 curry_leaves:2 spices:3 oil:5 rice:70',
    'coconut_veg_curry': 'cauliflower:70 carrot:50 green_beans:50 chickpeas:100 coconut_milk:70 ginger:3 spices:3 oil:5 rice:65',
    'mushroom_pea_rice': 'mushroom:150 peas:80 onion:50 garlic:5 ginger:5 tomato:60 spices:3 oil:10 rice:70',
    'curd_rice': 'rice:70 curd:200 cucumber:50 carrot:30 ginger:3 mustard_seeds:2 curry_leaves:2 oil:5',
    'pulao_raita': 'rice:70 carrot:40 green_beans:40 peas:50 onion:40 spices:3 oil:10 curd:120 cucumber:50',
    'palak_paneer_roti': 'spinach:150 paneer:90 onion:40 garlic:5 ginger:3 tomato:40 spices:3 oil:7 wheat_flour:70',
    'paneer_bhurji_roti': 'paneer:100 onion:40 tomato:60 bell_pepper:50 spices:3 oil:7 wheat_flour:70',
    'paneer_rice_bowl': 'paneer:90 bell_pepper:80 onion:40 rice:70 lemon:5 spices:3 oil:7',
    'soya_curry_rice': 'soya_chunks:40 rice:70 onion:50 garlic:5 ginger:5 tomato:60 spices:3 oil:10',
    'tofu_stir_fry': 'tofu:150 broccoli:80 carrot:40 bell_pepper:50 garlic:5 ginger:5 soy_sauce:10 oil:8 rice:70',
    'ginger_veg_rice': 'broccoli:80 carrot:50 cabbage:60 ginger:8 lemon:5 oil:8 chickpeas:120 rice:65',
    'cabbage_carrot_rice': 'rice:70 cabbage:100 carrot:50 ginger:3 lemon:10 oil:10',
    'black_bean_bowl': 'black_beans:130 corn:60 avocado:50 rice:65 tomato:60 lemon:10 coriander_leaves:5',
    'bean_chilli_rice': 'kidney_beans:150 tomato:100 bell_pepper:60 onion:50 garlic:5 chilli:3 spices:3 oil:8 rice:70',
    'lentil_soup_bread': 'lentils:50 carrot:60 onion:40 garlic:5 tomato:60 spices:3 oil:8 bread:70',
    'lentil_sweet_potato_soup': 'lentils:55 sweet_potato:150 carrot:50 ginger:5 coconut_milk:40 spices:3 oil:5',
    'bean_pasta': 'pasta:80 tomato:120 white_beans:120 spinach:60 garlic:5 oil:10 herbs:3',
    'broccoli_cheese_pasta': 'pasta:80 broccoli:100 peas:60 cheese:30 garlic:5 oil:8 black_pepper:1',
    'couscous_chickpeas': 'couscous:60 courgette:80 bell_pepper:60 chickpeas:120 lemon:10 oil:10 herbs:3',
    'quinoa_salad': 'quinoa:60 chickpeas:100 cucumber:80 tomato:80 bell_pepper:50 lemon:10 oil:10 herbs:3',
    'sweet_potato_quinoa': 'sweet_potato:200 quinoa:60 spinach:60 lemon:10 oil:10 black_pepper:1',
    'baked_potato_beans': 'potato:250 white_beans:130 tomato:60 lettuce:40 cucumber:60 oil:10 black_pepper:1',
    'stuffed_peppers': 'bell_pepper:200 rice:50 black_beans:100 corn:50 tomato:60 spices:3 oil:8',
    'hummus_wrap': 'wrap:65 chickpeas:100 tahini:15 lemon:10 garlic:3 carrot:50 cucumber:50 lettuce:30 oil:5',
    'hummus_plate': 'chickpeas:130 tahini:15 lemon:10 garlic:3 oil:8 carrot:60 cucumber:80 bell_pepper:60 bread:70',
    'chickpea_salad': 'chickpeas:180 cucumber:120 tomato:120 lemon:15 coriander_leaves:5 oil:10',
    'bean_avocado_salad': 'white_beans:150 avocado:70 lettuce:60 tomato:100 lemon:15 oil:8',
    'paneer_salad': 'paneer:100 cucumber:100 tomato:80 lettuce:60 carrot:50 lemon:10 oil:8',
    'bean_corn_salad': 'black_beans:170 corn:80 tomato:120 onion:30 lemon:15 coriander_leaves:5',
    'chickpea_curd_bowl': 'chickpeas:150 curd:150 cucumber:80 tomato:80 spices:2 coriander_leaves:5',
    'poha_salad': 'flattened_rice:70 cucumber:100 carrot:60 lemon:15 coriander_leaves:5 oil:8',
    'egg_curry_rice': 'eggs:100 onion:50 garlic:5 ginger:5 tomato:80 spices:3 oil:10 rice:70',
    'egg_fried_rice': 'rice:75 eggs:100 carrot:40 peas:40 cabbage:60 garlic:5 soy_sauce:10 oil:10',
    'potato_omelette': 'eggs:150 potato:150 bell_pepper:50 onion:30 oil:8 lettuce:40 tomato:60',
    'chicken_rice_veg': 'chicken:150 rice:70 broccoli:100 carrot:60 garlic:5 lemon:10 oil:8 herbs:3',
    'chicken_curry_roti': 'chicken:150 onion:60 garlic:5 ginger:5 tomato:80 spices:3 oil:10 wheat_flour:70',
    'chicken_spinach_rice': 'chicken:130 spinach:100 onion:40 garlic:5 ginger:5 tomato:50 spices:3 oil:8 rice:70',
    'chicken_wrap': 'wrap:65 chicken:120 lettuce:30 cucumber:40 tomato:40 curd:60 lemon:5 spices:2 oil:5',
    'chicken_soup': 'chicken:120 rice:45 carrot:60 green_beans:50 onion:40 garlic:5 ginger:5 herbs:3 oil:7',
    'chicken_chickpea_salad': 'chicken:120 chickpeas:80 lettuce:60 cucumber:80 tomato:80 lemon:15 oil:10 black_pepper:1',
    'roast_chicken_potato': 'chicken:150 potato:200 carrot:80 garlic:5 herbs:3 oil:10',
    'fish_curry_rice': 'white_fish:150 coconut_milk:60 tomato:60 onion:40 garlic:5 ginger:5 mustard_seeds:2 curry_leaves:2 spices:3 oil:7 rice:70',
    'baked_fish_potato': 'white_fish:160 potato:200 green_beans:100 lemon:15 herbs:3 oil:10',
    'salmon_rice': 'salmon:120 rice:65 broccoli:80 spinach:50 lemon:10 oil:5',
    'tuna_bean_salad': 'tuna:100 white_beans:120 tomato:80 cucumber:80 lettuce:50 lemon:15 oil:10',
    'prawn_noodles': 'prawns:120 rice_noodles:70 bell_pepper:60 carrot:50 cabbage:60 garlic:5 ginger:5 lemon:10 oil:10',
    # snacks
    'banana': 'banana:110', 'orange': 'orange:150', 'papaya': 'papaya:200', 'guava': 'guava:150 lemon:5',
    'fruit_salad': 'apple:80 banana:60 pomegranate:60 lemon:5', 'pear_dates': 'pear:170 dates:16',
    'apple_peanut_butter': 'apple:150 peanut_butter:20', 'nuts_raisins': 'almonds:10 walnuts:10 raisins:15',
    'roasted_chana': 'roasted_chana:30', 'makhana': 'fox_nuts:25 spices:1 oil:5', 'curd_berries': 'curd:150 berries:80',
    'chaas': 'buttermilk:250 spices:1', 'cheese_cucumber': 'cheese:30 cucumber:100 black_pepper:1',
    'boiled_egg': 'eggs:50 black_pepper:1', 'veg_sticks': 'carrot:80 cucumber:100 lemon:5',
    'hummus_sticks': 'carrot:70 cucumber:80 chickpeas:60 tahini:10 lemon:10 garlic:2 oil:5',
    'sprout_chaat': 'moong_sprouts:120 tomato:50 lemon:10 coriander_leaves:5 spices:1', 'edamame': 'edamame:100',
    'corn_cup': 'corn:150 lemon:5 black_pepper:1', 'sweet_potato_wedges': 'sweet_potato:150 spices:1 oil:7',
}.items()}


@dataclass(frozen=True)
class Macros:
    kcal: float = 0
    protein: float = 0
    carbs: float = 0
    fat: float = 0

    def __add__(self, other: 'Macros') -> 'Macros':
        return Macros(
            self.kcal + other.kcal, self.protein + other.protein, self.carbs + other.carbs, self.fat + other.fat,
        )


def macros(portion: dict[str, int]) -> Macros:
    total = Macros()
    for ingredient, grams in portion.items():
        kcal, protein, carbs, fat = PER_100G[ingredient]
        total += Macros(kcal * grams / 100, protein * grams / 100, carbs * grams / 100, fat * grams / 100)
    return total


def fixed_kcal(portion: dict[str, int]) -> float:
    """The energy that stays the same however big the serving is."""
    return macros({k: g for k, g in portion.items() if k in _FIXED}).kcal


def scaled(portion: dict[str, int], factor: float) -> dict[str, int]:
    """A bigger or smaller serving, in amounts someone could measure."""
    out = {}
    for ingredient, grams in portion.items():
        if ingredient in _FIXED or factor == 1:
            out[ingredient] = grams
        elif ingredient in _UNITS:
            each = _UNITS[ingredient][0]
            out[ingredient] = max(1, round(grams * factor / each)) * each
        else:
            step = 5 if grams * factor >= 20 else 1
            out[ingredient] = max(step, round(grams * factor / step) * step)
    return out


_BIGGEST = {food: max(portion.get(food, 0) for portion in PORTIONS.values()) for food in INGREDIENTS}
_BY_THE_HANDFUL = frozenset({'almonds', 'walnuts', 'pumpkin_seeds', 'fox_nuts', 'roasted_chana'})


def most_grams(ingredient: str) -> int:
    """The most of it one serving may have: what the biggest serving in the library comes to when
    it is stretched as far as it goes, or a handful."""
    most = max(LARGEST * _BIGGEST[ingredient], 30 if ingredient in _BY_THE_HANDFUL else 0)
    each = _UNITS[ingredient][0] if ingredient in _UNITS else 5 if most >= 20 else 1
    return max(each, int(most // each) * each)


def measured(portion: dict[str, int]) -> dict[str, int]:
    """Amounts that somebody else came up with, as amounts someone could measure: whole eggs and
    slices, steps of 5 g, and nothing above ``most_grams``."""
    out = {}
    for ingredient, grams in portion.items():
        step = _UNITS[ingredient][0] if ingredient in _UNITS else 5 if grams >= 20 else 1
        out[ingredient] = min(max(step, round(grams / step) * step), most_grams(ingredient))
    return out


def describe(portion: dict[str, int]) -> str:
    """"rice 75 g, toor dal 45 g, ...", with eggs and slices counted."""
    words = []
    for ingredient, grams in portion.items():
        if ingredient in _UNITS:
            each, one, several = _UNITS[ingredient]
            count = max(1, round(grams / each))
            words.append(f'{count} {one if count == 1 else several}')
        else:
            words.append(f'{INGREDIENTS[ingredient].name} {grams} g')
    return ', '.join(words)


def split(protein: float, carbs: float, fat: float) -> tuple[int, int, int]:
    """The share of energy from protein, carbohydrate and fat, in percent (adding up to 100)."""
    energy = (4 * protein, 4 * carbs, 9 * fat)
    total = sum(energy)
    if not total:
        return 0, 0, 0
    shares = [round(100 * part / total) for part in energy]
    shares[shares.index(max(shares))] += 100 - sum(shares)
    return tuple(shares)
