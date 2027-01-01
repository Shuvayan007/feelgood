"""Every meal that can be suggested, and everything each one is made of.

The ingredient lists are the safety mechanism: "no peanuts" is only a promise because every
meal names all of its ingredients, from one vocabulary, and each ingredient says which food
groups it belongs to and which ones packaged versions of it often carry traces of.

Adding a meal:

* name **everything** in it, the oil and the garnish included. A food that is missing from
  ``INGREDIENTS`` goes there first;
* an ingredient's own family comes first in its groups: it is what an allergy to that food
  leaves out (an allergy to almonds leaves out every tree nut);
* when in doubt about traces, list them. Leaving out a meal costs little;
* one thing per ingredient. "Sunflower or olive oil" could not be checked for either of them.

``wellness/tests/test_libraries.py`` checks the lists against the titles. The library is general
knowledge written by developers: have a dietitian review it before real people rely on it.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cached_property


@dataclass(frozen=True)
class Ingredient:
    name: str
    groups: tuple[str, ...]
    traces: frozenset[str] = frozenset()
    # Other names people use for it when they list an allergy or a food they like.
    words: tuple[str, ...] = ()


def _food(name, groups, traces='', words=''):
    return Ingredient(
        name, tuple(groups.split()), frozenset(traces.split()),
        tuple(w.strip() for w in words.split(',') if w.strip()),
    )


INGREDIENTS: dict[str, Ingredient] = {
    # grains and starchy foods
    'rice': _food('rice', 'rice', words='basmati, rice flour, rice milk, pulao, biryani'),
    'flattened_rice': _food('flattened rice (poha)', 'rice', words='poha'),
    'rice_noodles': _food('rice noodles', 'rice', 'gluten soy'),
    'oats': _food('oats', 'oats', 'gluten', 'oatmeal, oat milk'),
    'wheat_flour': _food('wholewheat flour', 'gluten', words='roti, chapati, paratha, naan, atta, maida, flour, wheat flour'),
    'bread': _food('wholegrain bread', 'gluten yeast', 'dairy soy sesame egg tree_nut peanut lupin corn', 'bread, toast, bun, sandwich'),
    'wrap': _food('wholewheat wrap', 'gluten', 'soy dairy yeast lupin corn', 'wrap, tortilla'),
    'pasta': _food('wholewheat pasta', 'gluten', 'egg soy mustard lupin', 'pasta, spaghetti, macaroni, noodle'),
    'semolina': _food('semolina (rava)', 'gluten', words='rava, sooji, suji, upma'),
    'broken_wheat': _food('broken wheat (dalia)', 'gluten', words='dalia, bulgur'),
    'couscous': _food('couscous', 'gluten'),
    'quinoa': _food('quinoa', 'quinoa'),
    'ragi': _food('ragi (finger millet) flour', 'millet', 'gluten', 'ragi, millet, finger millet, bajra, jowar'),
    'corn': _food('sweetcorn', 'corn', words='corn, sweet corn, maize, corn flour, cornflour, cornstarch, bhutta'),
    'potato': _food('potato', 'potato nightshade', words='aloo'),
    'sweet_potato': _food('sweet potato', 'sweet_potato', words='shakarkandi, yam'),
    # pulses and soy
    'lentils': _food('lentils', 'legume', words='masoor, red lentil, dal, daal, dhal'),
    'toor_dal': _food('toor dal', 'legume', words='toor, tur, arhar, pigeon pea, sambar, dal, daal, dhal, lentil'),
    'moong_dal': _food('moong dal', 'legume', words='moong, mung, mung bean, green gram, khichdi, dal, daal, dhal, lentil'),
    'urad_dal': _food('urad dal', 'legume', words='urad, black gram, dal, daal, dhal'),
    'chickpeas': _food('chickpeas', 'legume', words='chick pea, chana, chole, garbanzo'),
    'roasted_chana': _food('roasted chana', 'legume', 'peanut tree_nut gluten'),
    'kidney_beans': _food('kidney beans', 'legume', words='rajma, bean'),
    'black_beans': _food('black beans', 'legume', words='bean'),
    'white_beans': _food('white beans', 'legume', words='haricot, cannellini, butter bean, baked bean, bean'),
    'gram_flour': _food('gram flour (besan)', 'legume', 'gluten peanut', 'besan, chilla'),
    'peas': _food('green peas', 'legume', words='pea, matar'),
    'green_beans': _food('green beans', 'legume', words='french bean, bean'),
    'moong_sprouts': _food('sprouted moong', 'legume', words='sprout, bean sprout'),
    'tofu': _food('tofu', 'soy legume'),
    'soya_chunks': _food('soya chunks', 'soy legume', 'gluten'),
    'edamame': _food('edamame', 'soy legume'),
    'soy_milk': _food('soy milk', 'soy legume', 'tree_nut', 'soya milk'),
    'soy_sauce': _food('soy sauce', 'soy gluten legume msg yeast', words='soya sauce, tamari, teriyaki'),
    # nuts and seeds
    'peanut_butter': _food('peanut butter', 'peanut legume', 'tree_nut soy'),
    'almonds': _food('almonds', 'tree_nut', 'peanut', 'badam, almond milk, almond butter'),
    'walnuts': _food('walnuts', 'tree_nut', 'peanut', 'akhrot'),
    # Coconut is labelled as a tree nut in some countries, so a nut allergy leaves it out.
    'coconut': _food('fresh coconut', 'coconut', 'tree_nut', 'coconut, nariyal, coconut cream'),
    'coconut_milk': _food('coconut milk', 'coconut', 'sulphite tree_nut', 'coconut'),
    'tahini': _food('tahini (sesame paste)', 'sesame seed', 'tree_nut peanut'),
    'pumpkin_seeds': _food('pumpkin seeds', 'seed', 'peanut tree_nut sesame'),
    'chia_seeds': _food('chia seeds', 'seed', 'peanut tree_nut sesame', 'chia'),
    'fox_nuts': _food('fox nuts (makhana)', 'seed', 'peanut tree_nut', 'makhana, lotus seed'),
    'mustard_seeds': _food('mustard seeds', 'mustard seed', words='mustard, rai, sarson'),
    # dairy and eggs
    'milk': _food('milk', 'dairy', words='buffalo milk, goat milk'),
    'curd': _food('plain curd (yoghurt)', 'dairy', words='curd, yoghurt, yogurt, dahi, raita, lassi'),
    'paneer': _food('paneer', 'dairy', words='cottage cheese'),
    'cheese': _food('cheese', 'dairy', words='cheddar, mozzarella, parmesan, feta'),
    'buttermilk': _food('buttermilk', 'dairy', words='chaas'),
    'eggs': _food('eggs', 'egg', words='egg white, egg yolk, omelette, mayonnaise, mayo, albumen'),
    # fish, shellfish and poultry
    'white_fish': _food('white fish (such as rohu or cod)', 'fish', 'shellfish', 'cod, rohu, pomfret, tilapia, basa, haddock'),
    'salmon': _food('salmon', 'fish', 'shellfish'),
    'tuna': _food('tinned tuna in water', 'fish', 'shellfish', 'tuna'),
    'prawns': _food('prawns', 'shellfish', 'fish sulphite', 'shrimp'),
    'chicken': _food('chicken', 'poultry'),
    # vegetables
    'onion': _food('onion', 'onion_garlic', words='shallot, spring onion, leek'),
    'garlic': _food('garlic', 'onion_garlic'),
    'ginger': _food('ginger', 'ginger'),
    'tomato': _food('tomato', 'tomato nightshade'),
    'bell_pepper': _food('bell pepper (capsicum)', 'bell_pepper nightshade', words='sweet pepper, capsicum'),
    'aubergine': _food('aubergine (brinjal)', 'aubergine nightshade', words='eggplant, egg plant, brinjal, baingan'),
    'spinach': _food('spinach', 'spinach', words='palak'),
    'okra': _food('okra (bhindi)', 'okra', words='bhindi, ladyfinger, lady finger'),
    'cauliflower': _food('cauliflower', 'cauliflower', words='gobi'),
    'cabbage': _food('cabbage', 'cabbage'),
    'broccoli': _food('broccoli', 'broccoli'),
    'carrot': _food('carrot', 'carrot'),
    'cucumber': _food('cucumber', 'cucumber'),
    'lettuce': _food('lettuce', 'lettuce'),
    'mushroom': _food('mushrooms', 'mushroom'),
    'pumpkin': _food('pumpkin', 'pumpkin', words='squash, butternut squash, butternut'),
    'bottle_gourd': _food('bottle gourd (lauki)', 'gourd', words='lauki, dudhi, gourd'),
    'courgette': _food('courgette', 'courgette', words='zucchini'),
    'avocado': _food('avocado', 'avocado'),
    # fruit
    'banana': _food('banana', 'banana fruit', words='plantain'),
    'apple': _food('apple', 'apple fruit'),
    'orange': _food('orange', 'citrus fruit', words='mandarin, clementine'),
    'lemon': _food('lemon', 'citrus fruit', words='lime, nimbu'),
    'berries': _food('berries', 'berry fruit', words='strawberry, blueberry, raspberry, blackberry'),
    'papaya': _food('papaya', 'papaya fruit'),
    'pear': _food('pear', 'pear fruit'),
    'guava': _food('guava', 'guava fruit'),
    'pomegranate': _food('pomegranate', 'pomegranate fruit'),
    'dates': _food('dates', 'date fruit', 'sulphite tree_nut peanut'),
    'raisins': _food('raisins', 'grape fruit', 'sulphite tree_nut peanut', 'sultana, grape, currant'),
    # flavourings
    # Only an allergy to olives leaves the oil out: disliking olives says nothing about it.
    'oil': _food('olive oil', 'olive_oil', 'olive'),
    'spices': _food(
        'mild spices (cumin, turmeric, coriander)', 'spices coriander',
        'mustard celery chilli nightshade',
        'spice, cumin, jeera, turmeric, haldi, masala, garam masala, curry, curry powder',
    ),
    'cinnamon': _food('cinnamon', 'cinnamon'),
    'chilli': _food('green chilli', 'chilli nightshade', words='chilli, chili, red chilli, spicy, spicy food, paprika, cayenne'),
    'black_pepper': _food('black pepper', 'pepper'),
    'curry_leaves': _food('curry leaves', 'curry_leaf', words='curry leaf, kadi patta'),
    'coriander_leaves': _food('fresh coriander', 'coriander', words='coriander, cilantro, dhania'),
    'herbs': _food('fresh herbs (such as parsley or mint)', 'herbs', 'celery', 'herb, parsley, mint, basil, oregano, thyme, dill'),
    'tamarind': _food('tamarind', 'tamarind', words='imli'),
}

# Words for whole groups, and for foods no meal uses: an allergy to kiwi has to be understood
# (nothing to leave out) rather than mistaken for something that cannot be checked.
GROUP_WORDS: dict[str, str] = {
    'tree_nut': (
        'tree nut, cashew, kaju, pistachio, pista, hazelnut, pecan, macadamia, brazil nut, chestnut, pine nut, '
        'marzipan, praline, cashew butter'
    ),
    'peanut': 'peanut, groundnut, ground nut, monkey nut, moongphali',
    'gluten': 'gluten, wheat, barley, rye, spelt, malt, seitan, celiac, coeliac, biscuit, cake, cracker',
    'dairy': 'dairy, milk, lactose, whey, casein, cream, ice cream, butter, ghee, kheer, custard, khoya, milk protein',
    'egg': 'egg',
    'soy': 'soy, soya, soybean, soya bean, soy bean, tempeh, miso, lecithin, soy lecithin',
    'fish': 'fish, anchovy, sardine, mackerel, trout, hilsa, surmai, fish sauce',
    'shellfish': 'shellfish, shell fish, crab, lobster, crustacean, mollusc, mollusk, squid, octopus, oyster, mussel, clam, scallop',
    'sesame': 'sesame, til, gingelly, sesame seed',
    'seed': 'flax, flaxseed, linseed, poppy seed',
    'sunflower': 'sunflower, sunflower seed',
    'olive': 'olive',
    'legume': 'legume, pulse, bean, gram, bengal gram, horse gram, broad bean, fava bean, fenugreek, methi',
    'celery': 'celery, celeriac',
    'sulphite': 'sulphite, sulfite, sulphur dioxide, sulfur dioxide',
    'lupin': 'lupin',
    'yeast': 'yeast',
    'msg': 'msg, monosodium glutamate',
    'nightshade': 'nightshade',
    'citrus': 'citrus, citrus fruit, grapefruit',
    'fruit': 'fruit',
    'onion_garlic': 'allium',
    'poultry': 'poultry, turkey, duck',
    'red_meat': 'lamb, mutton, goat',
    'beef': 'beef',
    'pork': 'pork, bacon, ham, sausage',
    'honey': 'honey',
    'alcohol': 'alcohol, wine, beer',
    'caffeine': 'caffeine, coffee, tea',
    'chocolate': 'chocolate, cocoa, cocoa butter',
    'pepper': 'peppercorn',
    'chilli': 'chilli powder, chili powder',
    'spices': 'cardamom, clove, nutmeg, saffron, asafoetida, hing',
    'kiwi': 'kiwi, kiwi fruit',
    'mango': 'mango',
    'pineapple': 'pineapple',
    'stone_fruit': 'peach, plum, apricot, cherry, nectarine, stone fruit',
    'melon': 'melon, watermelon, cantaloupe',
    'fig': 'fig',
    'lychee': 'lychee, litchi',
    'jackfruit': 'jackfruit',
    'passion_fruit': 'passion fruit',
    'beetroot': 'beetroot, beet',
    'radish': 'radish, mooli',
    'kale': 'kale',
    'asparagus': 'asparagus',
    'artichoke': 'artichoke',
    'turnip': 'turnip',
    'gelatine': 'gelatine, gelatin',
}

# General words, and everything each of them can mean. Too much is fine here and too little is
# not: "dry fruits" is mostly nuts to many people, and "spices" does not stop at curry powder.
GENERAL_WORDS: dict[str, str] = {
    'nut, nut butter': 'tree_nut peanut',
    'dry fruit, dried fruit, mewa': 'tree_nut peanut coconut grape date fig sulphite',
    'seed': 'sesame seed mustard sunflower',
    'seafood, sea food': 'fish shellfish',
    'meat': 'poultry red_meat beef pork',
    'red meat': 'red_meat beef pork',
    'spice, masala, garam masala, curry, curry powder': 'spices cinnamon chilli pepper mustard ginger coriander',
    'herb': 'herbs coriander curry_leaf',
    'pepper': 'pepper bell_pepper chilli',
    'squash': 'pumpkin courgette gourd',
    'hummus': 'legume sesame',
    'idli, dosa': 'legume rice',
}

# Words that say how, how much or how badly, not what. They never make a label understood.
_FILLER = frozenset(
    'all any some every raw cooked fresh dried dry roasted fried boiled baked whole ground mixed tinned '
    'canned frozen plain and or of the in with a an product food item type kind variety allergy allergic '
    'intolerance intolerant sensitivity sensitive severe mild strong especially including green red white '
    'black brown yellow blue hard soft oil free cow'.split()
)
_WORD = re.compile(r'[^\W\d_]+')


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 4 and word.endswith(('oes', 'ches', 'shes', 'xes')):
        return word[:-2]
    if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def split_words(text: str) -> list[str]:
    """The words of a label, in a form in which "Cow's Milk" and "cow milk" are the same."""
    text = unicodedata.normalize('NFKC', text).casefold().replace('\u2019', "'").replace("'s", '')
    return [_singular(word) for word in _WORD.findall(text)]


def _build_index() -> dict[str, frozenset[str]]:
    index: dict[str, set[str]] = {}
    for ingredient in INGREDIENTS.values():
        for text in (re.sub(r'\(.*?\)', '', ingredient.name), *ingredient.words):
            index.setdefault(' '.join(split_words(text)), set()).add(ingredient.groups[0])
    for group, words in GROUP_WORDS.items():
        for text in words.split(','):
            index.setdefault(' '.join(split_words(text)), set()).add(group)
    for words, groups in GENERAL_WORDS.items():
        for text in words.split(','):
            index.setdefault(' '.join(split_words(text)), set()).update(groups.split())
    return {phrase: frozenset(groups) for phrase, groups in index.items() if phrase}


def _build_names() -> dict[str, frozenset[str]]:
    names: dict[str, set[str]] = {}
    for key, ingredient in INGREDIENTS.items():
        for text in (re.sub(r'\(.*?\)', '', ingredient.name), *ingredient.words):
            names.setdefault(' '.join(split_words(text)), set()).add(key)
    return {phrase: frozenset(keys) for phrase, keys in names.items() if phrase}


_INDEX = _build_index()
_NAMES = _build_names()
_LONGEST = max(phrase.count(' ') + 1 for phrase in _INDEX)


def find_foods(text: str) -> tuple[list[frozenset[str]], list[str]]:
    """The foods named in ``text``, each as the groups it means, and the words that were not
    understood. The longest name wins, so "peanut butter" is not butter."""
    words = split_words(text)
    found: list[frozenset[str]] = []
    unclear: list[str] = []
    i = 0
    while i < len(words):
        for size in range(min(_LONGEST, len(words) - i), 0, -1):
            groups = _INDEX.get(' '.join(words[i:i + size]))
            if groups:
                found.append(groups)
                i += size
                break
        else:
            unclear.append(words[i])
            i += 1
    return found, unclear


def groups_for(label: str) -> frozenset[str]:
    """The food groups someone means by an entry on a list, such as "groundnuts" or "all shellfish".

    Empty unless every word is understood: half an allergy is not one that can be kept out of
    a meal, so the caller has to treat it as something that cannot be checked.
    """
    found, unclear = find_foods(label)
    if any(word not in _FILLER for word in unclear):
        return frozenset()
    return frozenset().union(*found)


# ── names ───────────────────────────────────────────────────────

# What the name of a dish may have in it besides its foods. The heavy model names the dishes it
# comes up with, and a name can promise something that is not on the list ("with pesto", "kimchi
# rice"). So a name is only used when every word in it is understood. Nothing goes in here that
# stands for a food, or for something usually bought ready-made.
_DISH_WORDS = frozenset(
    'a an and or with on in of the over under two three one small large bowl plate salad slaw soup stew wrap roll '
    'parcel stir fry fried grilled roast roasted baked steamed boiled poached scrambled scramble mashed mash '
    'smashed crushed stuffed topped tossed layered loaded warm cold chilled hot fresh raw soaked overnight porridge '
    'hash handful slice stick wedge juice style home homemade simple quick easy light hearty rustic classic everyday '
    'crisp crispy crunchy creamy fluffy tender soft golden spiced mild tangy zesty smoky savoury green red white '
    'yellow vegetable veggie veg mixed rainbow garden summer winter breakfast lunch dinner supper snack brunch pan '
    'pot tray skillet sheet bake bhurji bhaji sabzi sabji tikka tikki kebab cutlet patty pancake chaat chutney raita '
    'pilaf pilau thali medley finger bite cube ribbon drizzle side plain'.split()
)
_NAME = re.compile(r"[^\W\d_](?:[^\W\d_]|[ ,&'\u2019()/-]){1,79}")
# Too little of a dish to name it after.
_SEASONING = frozenset(
    'oil spices cinnamon chilli black_pepper curry_leaves coriander_leaves herbs tamarind mustard_seeds garlic ginger '
    'lemon soy_sauce onion'.split()
)


def name_for(text, portion: dict[str, int]) -> str:
    """What to call a dish made of ``portion``: the name it was given if each word of it is either
    something that really is in the dish or says how it is made, otherwise one made of what is."""
    text = ' '.join(text.split()) if isinstance(text, str) else ''
    if _NAME.fullmatch(text):
        contains = frozenset(g for key in portion for g in INGREDIENTS[key].groups)
        foods, words = find_foods(text)
        if all(groups & contains for groups in foods) and _DISH_WORDS.issuperset(words):
            return text[0].upper() + text[1:]
    main = [key for key in portion if key not in _SEASONING] or list(portion)
    names = [re.sub(r'\s*\(.*?\)', '', INGREDIENTS[key].name) for key in sorted(main, key=portion.get, reverse=True)[:3]]
    name = f'{", ".join(names[:-1])} and {names[-1]}' if len(names) > 1 else names[0]
    return name[0].upper() + name[1:]


# ── meals ───────────────────────────────────────────────────────

COLD = frozenset()                                              # nothing to cook with
HOB = frozenset({'stovetop'})
HOB_OR_COOKER = frozenset({'stovetop', 'pressure_or_rice_cooker'})
HOT = frozenset({'stovetop', 'microwave'})
OVEN = frozenset({'oven', 'air_fryer'})
BAKED_OR_MICROWAVED = frozenset({'oven', 'air_fryer', 'microwave'})


@dataclass(frozen=True)
class Meal:
    key: str
    title: str
    kinds: frozenset[str]             # breakfast, main, snack
    ingredients: tuple[str, ...]
    minutes: int
    tools: frozenset[str]             # any one of these is enough; empty means no cooking
    flags: frozenset[str]             # protein, veg, energy; and salty, sweet, rich
    cost: int                         # 1 everyday staples, 2 in between, 3 pricier

    @cached_property
    def contains(self) -> frozenset[str]:
        return frozenset(g for key in self.ingredients for g in INGREDIENTS[key].groups)

    @cached_property
    def may_contain(self) -> frozenset[str]:
        return frozenset(g for key in self.ingredients for g in INGREDIENTS[key].traces)

    def has(self, label: str) -> bool:
        """Whether it has a food someone said they like or dislike. More literal than
        ``groups_for``: disliking milk says nothing about paneer."""
        words = split_words(label)
        keys = _NAMES.get(' '.join(words)) or _NAMES.get(' '.join(w for w in words if w not in _FILLER))
        if keys:
            return not keys.isdisjoint(self.ingredients)
        return bool(groups_for(label) & self.contains)

    @property
    def made_with(self) -> str:
        return ', '.join(INGREDIENTS[key].name for key in self.ingredients)


def _meal(key, title, kinds, ingredients, minutes, tools, cost, flags=''):
    return Meal(
        key, title, frozenset(kinds.split()), tuple(ingredients.split()), minutes, tools,
        frozenset(flags.split()), cost,
    )


ALL_MEALS = (
    # ── breakfasts ──────────────────────────────────────────────
    _meal('poha', 'Vegetable poha', 'breakfast',
          'flattened_rice onion peas carrot mustard_seeds curry_leaves spices chilli lemon coriander_leaves oil',
          20, HOB, 1, 'veg'),
    _meal('idli_sambar', 'Idli with vegetable sambar', 'breakfast',
          'rice urad_dal toor_dal carrot pumpkin tomato tamarind mustard_seeds curry_leaves spices chilli oil',
          30, HOB, 1, 'veg protein'),
    _meal('dosa_chutney', 'Plain dosa with coconut chutney', 'breakfast',
          'rice urad_dal coconut ginger mustard_seeds curry_leaves oil', 20, HOB, 1),
    _meal('upma', 'Vegetable upma', 'breakfast',
          'semolina onion carrot peas ginger mustard_seeds curry_leaves lemon oil', 20, HOB, 1, 'veg'),
    _meal('besan_chilla', 'Besan chilla with tomato and onion', 'breakfast',
          'gram_flour onion tomato coriander_leaves spices chilli oil', 20, HOB, 1, 'protein'),
    _meal('vegetable_dalia', 'Vegetable dalia', 'breakfast',
          'broken_wheat moong_dal carrot peas onion spices oil', 30, HOB_OR_COOKER, 1, 'veg'),
    _meal('savoury_oats', 'Savoury oats with vegetables', 'breakfast',
          'oats carrot peas tomato spices oil', 15, HOT, 1, 'veg'),
    _meal('banana_oats', 'Oat porridge with banana and cinnamon', 'breakfast',
          'oats milk banana cinnamon', 10, HOT, 1),
    _meal('soy_oats', 'Oats in soy milk with apple and walnuts', 'breakfast',
          'oats soy_milk apple walnuts', 10, HOT, 2, 'energy'),
    _meal('overnight_oats', 'Overnight oats with curd and berries', 'breakfast',
          'oats curd berries chia_seeds', 5, COLD, 3, 'protein'),
    _meal('curd_bowl', 'Curd bowl with banana and pumpkin seeds', 'breakfast snack',
          'curd banana pumpkin_seeds', 5, COLD, 2, 'protein'),
    _meal('scrambled_eggs', 'Scrambled eggs with tomato on toast', 'breakfast',
          'eggs tomato oil bread black_pepper', 15, HOB, 1, 'protein'),
    _meal('boiled_eggs_toast', 'Boiled eggs, toast and an orange', 'breakfast',
          'eggs bread orange', 12, HOB, 1, 'protein'),
    _meal('spinach_omelette', 'Spinach and bell pepper omelette', 'breakfast',
          'eggs spinach bell_pepper onion oil black_pepper', 15, HOB, 1, 'protein veg'),
    _meal('avocado_toast', 'Avocado and chickpea toast', 'breakfast',
          'bread avocado chickpeas lemon black_pepper', 10, COLD, 3, 'protein energy'),
    _meal('peanut_toast', 'Peanut butter and banana toast', 'breakfast',
          'bread peanut_butter banana', 5, COLD, 1, 'protein energy'),
    _meal('paneer_paratha', 'Paneer paratha with curd', 'breakfast',
          'wheat_flour paneer coriander_leaves spices oil curd', 30, HOB, 2, 'protein energy rich'),
    _meal('ragi_porridge', 'Ragi porridge with milk and banana', 'breakfast',
          'ragi milk banana', 12, HOT, 1),
    _meal('ragi_coconut', 'Ragi porridge with coconut milk and dates', 'breakfast',
          'ragi coconut_milk dates', 12, HOT, 1, 'energy'),
    _meal('coconut_rice_porridge', 'Coconut milk and rice porridge with banana', 'breakfast',
          'rice coconut_milk banana', 25, HOB_OR_COOKER, 1, 'energy'),
    _meal('sweet_potato_hash', 'Sweet potato hash with spinach and black beans', 'breakfast',
          'sweet_potato spinach black_beans spices oil', 25, HOB, 1, 'protein veg'),
    _meal('potato_pea_hash', 'Potato and pea hash with lemon', 'breakfast',
          'potato peas lemon coriander_leaves spices oil', 20, HOB, 1),
    _meal('lemon_rice', 'Lemon rice with carrot', 'breakfast main',
          'rice carrot lemon ginger curry_leaves oil', 15, HOB, 1),
    _meal('tofu_scramble', 'Tofu scramble with bell pepper on toast', 'breakfast',
          'tofu bell_pepper spinach spices oil bread', 15, HOB, 2, 'protein veg'),
    _meal('fruit_coconut_bowl', 'Fruit bowl with fresh coconut', 'breakfast snack',
          'banana apple papaya coconut lemon', 8, COLD, 2),

    _meal('apple_oats', 'Oats soaked in milk with apple', 'breakfast', 'oats milk apple cinnamon', 5, COLD, 1),
    _meal('orange_oats', 'Oats soaked in orange juice with apple', 'breakfast', 'oats orange apple', 10, COLD, 1),
    _meal('curd_poha', 'Soaked poha with curd and banana', 'breakfast', 'flattened_rice curd banana', 10, COLD, 1),
    _meal('banana_poha', 'Soaked poha with banana and papaya', 'breakfast', 'flattened_rice banana papaya', 10, COLD, 1),
    _meal('curd_papaya', 'Curd with papaya and banana', 'breakfast snack', 'curd papaya banana', 5, COLD, 1, 'protein'),

    # ── lunches and dinners ─────────────────────────────────────
    _meal('dal_rice_spinach', 'Dal, rice and spinach', 'main',
          'toor_dal rice spinach onion garlic tomato spices oil', 35, HOB_OR_COOKER, 1, 'protein veg'),
    _meal('rajma_rice', 'Rajma, rice and cucumber salad', 'main',
          'kidney_beans rice onion garlic ginger tomato spices oil cucumber lemon', 40, HOB_OR_COOKER, 1, 'protein'),
    _meal('chana_roti', 'Chana masala with roti and cucumber', 'main',
          'chickpeas wheat_flour onion garlic ginger tomato spices oil cucumber', 35, HOB, 1, 'protein'),
    _meal('chana_spinach_rice', 'Chickpea and spinach curry with rice', 'main',
          'chickpeas spinach rice onion garlic tomato spices oil', 30, HOB, 1, 'protein veg'),
    _meal('khichdi', 'Vegetable khichdi', 'main',
          'rice moong_dal carrot peas ginger spices oil', 30, HOB_OR_COOKER, 1, 'protein veg'),
    _meal('sambar_rice', 'Vegetable sambar with rice', 'main',
          'toor_dal rice carrot pumpkin okra tomato tamarind mustard_seeds curry_leaves spices oil',
          35, HOB_OR_COOKER, 1, 'protein veg'),
    _meal('okra_dal_rice', 'Okra stir-fry with dal and rice', 'main',
          'okra toor_dal rice tomato ginger spices oil', 35, HOB, 1, 'protein veg'),
    _meal('gourd_dal_rice', 'Bottle gourd and moong dal with rice', 'main',
          'bottle_gourd moong_dal rice tomato ginger spices oil', 35, HOB_OR_COOKER, 1, 'protein veg'),
    _meal('aubergine_lentil_rice', 'Aubergine and lentil curry with rice', 'main',
          'aubergine lentils rice onion garlic tomato spices oil', 40, HOB, 1, 'protein veg'),
    _meal('aloo_gobi_roti', 'Aloo gobi with roti and dal', 'main',
          'potato cauliflower ginger tomato spices oil wheat_flour moong_dal', 40, HOB, 1, 'veg'),
    _meal('potato_spinach_rice', 'Potato and spinach curry with rice', 'main',
          'potato spinach ginger tomato spices oil rice', 30, HOB, 1, 'veg'),
    _meal('pumpkin_coconut_rice', 'Pumpkin and coconut milk curry with rice', 'main',
          'pumpkin coconut_milk ginger curry_leaves spices oil rice', 30, HOB, 1, 'veg'),
    _meal('coconut_veg_curry', 'Vegetable and chickpea coconut milk curry with rice', 'main',
          'cauliflower carrot green_beans chickpeas coconut_milk ginger spices oil rice', 30, HOB, 1, 'protein veg'),
    _meal('mushroom_pea_rice', 'Mushroom and pea curry with rice', 'main',
          'mushroom peas onion garlic ginger tomato spices oil rice', 30, HOB, 2, 'veg'),
    _meal('curd_rice', 'Curd rice with cucumber and carrot', 'main',
          'rice curd cucumber carrot ginger mustard_seeds curry_leaves oil', 20, HOB_OR_COOKER, 1),
    _meal('pulao_raita', 'Vegetable pulao with cucumber raita', 'main',
          'rice carrot green_beans peas onion spices oil curd cucumber', 35, HOB_OR_COOKER, 1, 'veg'),
    _meal('palak_paneer_roti', 'Palak paneer with roti', 'main',
          'spinach paneer onion garlic ginger tomato spices oil wheat_flour', 35, HOB, 2, 'protein veg rich'),
    _meal('paneer_bhurji_roti', 'Paneer bhurji with roti', 'main',
          'paneer onion tomato bell_pepper spices oil wheat_flour', 25, HOB, 2, 'protein'),
    _meal('paneer_rice_bowl', 'Paneer and bell pepper rice bowl', 'main',
          'paneer bell_pepper onion rice lemon spices oil', 25, HOB, 2, 'protein'),
    _meal('soya_curry_rice', 'Soya chunk curry with rice', 'main',
          'soya_chunks rice onion garlic ginger tomato spices oil', 35, HOB, 1, 'protein'),
    _meal('tofu_stir_fry', 'Tofu and vegetable stir-fry with rice', 'main',
          'tofu broccoli carrot bell_pepper garlic ginger soy_sauce oil rice', 25, HOB, 2, 'protein veg salty'),
    _meal('ginger_veg_rice', 'Ginger vegetables with chickpeas and rice', 'main',
          'broccoli carrot cabbage ginger lemon oil chickpeas rice', 25, HOB, 2, 'protein veg'),
    _meal('cabbage_carrot_rice', 'Cabbage and carrot rice with lemon', 'main',
          'rice cabbage carrot ginger lemon oil', 20, HOB, 1, 'veg'),
    _meal('black_bean_bowl', 'Black bean, corn and avocado rice bowl', 'main',
          'black_beans corn avocado rice tomato lemon coriander_leaves', 20, HOB_OR_COOKER, 3, 'protein veg'),
    _meal('bean_chilli_rice', 'Kidney bean chilli with rice', 'main',
          'kidney_beans tomato bell_pepper onion garlic chilli spices oil rice', 35, HOB, 1, 'protein veg'),
    _meal('lentil_soup_bread', 'Lentil and vegetable soup with bread', 'main',
          'lentils carrot onion garlic tomato spices oil bread', 35, HOB, 1, 'protein veg'),
    _meal('lentil_sweet_potato_soup', 'Red lentil and sweet potato soup', 'main',
          'lentils sweet_potato carrot ginger coconut_milk spices oil', 30, HOB, 1, 'protein veg'),
    _meal('bean_pasta', 'Pasta with tomato, white beans and spinach', 'main',
          'pasta tomato white_beans spinach garlic oil herbs', 25, HOB, 1, 'protein veg'),
    _meal('broccoli_cheese_pasta', 'Pasta with broccoli, peas and cheese', 'main',
          'pasta broccoli peas cheese garlic oil black_pepper', 20, HOB, 2, 'protein veg rich salty'),
    _meal('couscous_chickpeas', 'Couscous with courgette, bell pepper and chickpeas', 'main',
          'couscous courgette bell_pepper chickpeas lemon oil herbs', 20, HOB, 2, 'protein veg'),
    _meal('quinoa_salad', 'Quinoa salad with chickpeas and cucumber', 'main',
          'quinoa chickpeas cucumber tomato bell_pepper lemon oil herbs', 25, HOB_OR_COOKER, 3, 'protein veg'),
    _meal('sweet_potato_quinoa', 'Roast sweet potato with quinoa and spinach', 'main',
          'sweet_potato quinoa spinach lemon oil black_pepper', 40, OVEN, 3, 'veg'),
    _meal('baked_potato_beans', 'Baked potato with white beans and salad', 'main',
          'potato white_beans tomato lettuce cucumber oil black_pepper', 30, BAKED_OR_MICROWAVED, 1, 'protein veg'),
    _meal('stuffed_peppers', 'Bell peppers stuffed with rice, black beans and corn', 'main',
          'bell_pepper rice black_beans corn tomato spices oil', 50, OVEN, 2, 'protein veg'),
    _meal('hummus_wrap', 'Hummus and vegetable wrap', 'main',
          'wrap chickpeas tahini lemon garlic carrot cucumber lettuce oil', 10, COLD, 2, 'protein veg'),
    _meal('hummus_plate', 'Hummus with vegetables and bread', 'main',
          'chickpeas tahini lemon garlic oil carrot cucumber bell_pepper bread', 10, COLD, 2, 'protein veg'),
    _meal('chickpea_salad', 'Chickpea, cucumber and tomato salad', 'main',
          'chickpeas cucumber tomato lemon coriander_leaves oil', 10, COLD, 1, 'protein veg'),
    _meal('bean_avocado_salad', 'White bean and avocado salad', 'main',
          'white_beans avocado lettuce tomato lemon oil', 10, COLD, 3, 'protein veg'),
    _meal('paneer_salad', 'Paneer and vegetable salad bowl', 'main',
          'paneer cucumber tomato lettuce carrot lemon oil', 10, COLD, 2, 'protein veg'),
    _meal('bean_corn_salad', 'Black bean, corn and tomato salad', 'main',
          'black_beans corn tomato onion lemon coriander_leaves', 10, COLD, 1, 'protein veg'),
    _meal('chickpea_curd_bowl', 'Chickpeas in curd with cucumber and tomato', 'main',
          'chickpeas curd cucumber tomato spices coriander_leaves', 10, COLD, 1, 'protein veg'),
    _meal('poha_salad', 'Soaked poha salad with cucumber, carrot and lemon', 'main',
          'flattened_rice cucumber carrot lemon coriander_leaves oil', 10, COLD, 1, 'veg'),
    _meal('egg_curry_rice', 'Egg curry with rice', 'main',
          'eggs onion garlic ginger tomato spices oil rice', 35, HOB, 1, 'protein'),
    _meal('egg_fried_rice', 'Egg fried rice with vegetables', 'main',
          'rice eggs carrot peas cabbage garlic soy_sauce oil', 20, HOB, 1, 'protein veg salty'),
    _meal('potato_omelette', 'Potato and bell pepper omelette with salad', 'main',
          'eggs potato bell_pepper onion oil lettuce tomato', 25, HOB, 1, 'protein'),
    _meal('chicken_rice_veg', 'Grilled chicken with rice and vegetables', 'main',
          'chicken rice broccoli carrot garlic lemon oil herbs', 30, HOB, 2, 'protein veg'),
    _meal('chicken_curry_roti', 'Home-style chicken curry with roti', 'main',
          'chicken onion garlic ginger tomato spices oil wheat_flour', 45, HOB, 2, 'protein'),
    _meal('chicken_spinach_rice', 'Chicken and spinach curry with rice', 'main',
          'chicken spinach onion garlic ginger tomato spices oil rice', 40, HOB, 2, 'protein veg'),
    _meal('chicken_wrap', 'Chicken, salad and curd wrap', 'main',
          'wrap chicken lettuce cucumber tomato curd lemon spices oil', 20, HOB, 2, 'protein'),
    _meal('chicken_soup', 'Chicken, vegetable and rice soup', 'main',
          'chicken rice carrot green_beans onion garlic ginger herbs oil', 35, HOB, 2, 'protein veg'),
    _meal('chicken_chickpea_salad', 'Chicken and chickpea salad', 'main',
          'chicken chickpeas lettuce cucumber tomato lemon oil black_pepper', 20, HOB, 2, 'protein veg'),
    _meal('roast_chicken_potato', 'Roast chicken with potato and carrot', 'main',
          'chicken potato carrot garlic herbs oil', 50, OVEN, 2, 'protein'),
    _meal('fish_curry_rice', 'Fish curry with rice', 'main',
          'white_fish coconut_milk tomato onion garlic ginger mustard_seeds curry_leaves spices oil rice',
          30, HOB, 2, 'protein'),
    _meal('baked_fish_potato', 'Baked fish with potato and green beans', 'main',
          'white_fish potato green_beans lemon herbs oil', 35, OVEN, 2, 'protein veg'),
    _meal('salmon_rice', 'Salmon with rice and greens', 'main',
          'salmon rice broccoli spinach lemon oil', 25, HOB, 3, 'protein veg'),
    _meal('tuna_bean_salad', 'Tuna and white bean salad', 'main',
          'tuna white_beans tomato cucumber lettuce lemon oil', 10, COLD, 2, 'protein veg'),
    _meal('prawn_noodles', 'Prawns with vegetables and rice noodles', 'main',
          'prawns rice_noodles bell_pepper carrot cabbage garlic ginger lemon oil', 20, HOB, 3, 'protein veg'),

    # ── snacks ──────────────────────────────────────────────────
    _meal('banana', 'A banana', 'snack', 'banana', 1, COLD, 1),
    _meal('orange', 'An orange', 'snack', 'orange', 1, COLD, 1),
    _meal('papaya', 'A bowl of papaya', 'snack', 'papaya', 5, COLD, 1),
    _meal('guava', 'Guava with lemon', 'snack', 'guava lemon', 5, COLD, 1),
    _meal('fruit_salad', 'Fruit salad with pomegranate', 'snack', 'apple banana pomegranate lemon', 10, COLD, 2),
    _meal('pear_dates', 'A pear and two dates', 'snack', 'pear dates', 2, COLD, 2, 'energy'),
    _meal('apple_peanut_butter', 'Apple slices with peanut butter', 'snack',
          'apple peanut_butter', 5, COLD, 2, 'protein energy'),
    _meal('nuts_raisins', 'A small handful of almonds, walnuts and raisins', 'snack',
          'almonds walnuts raisins', 1, COLD, 3, 'energy'),
    _meal('roasted_chana', 'Roasted chana', 'snack', 'roasted_chana', 1, COLD, 1, 'protein'),
    _meal('makhana', 'Roasted fox nuts (makhana)', 'snack', 'fox_nuts spices oil', 10, HOB, 2),
    _meal('curd_berries', 'Curd with berries', 'snack', 'curd berries', 5, COLD, 3, 'protein'),
    _meal('chaas', 'Buttermilk with cumin', 'snack', 'buttermilk spices', 5, COLD, 1),
    _meal('cheese_cucumber', 'Cheese with cucumber slices', 'snack',
          'cheese cucumber black_pepper', 5, COLD, 2, 'protein salty rich'),
    _meal('boiled_egg', 'A boiled egg', 'snack', 'eggs black_pepper', 12, HOB, 1, 'protein'),
    _meal('veg_sticks', 'Carrot and cucumber sticks with lemon', 'snack', 'carrot cucumber lemon', 5, COLD, 1, 'veg'),
    _meal('hummus_sticks', 'Carrot and cucumber sticks with hummus', 'snack',
          'carrot cucumber chickpeas tahini lemon garlic oil', 10, COLD, 2, 'protein veg'),
    _meal('sprout_chaat', 'Steamed sprouts with tomato and lemon', 'snack',
          'moong_sprouts tomato lemon coriander_leaves spices', 15, HOT, 1, 'protein veg'),
    _meal('edamame', 'Steamed edamame', 'snack', 'edamame', 8, HOT, 3, 'protein'),
    _meal('corn_cup', 'Warm sweetcorn with lemon', 'snack', 'corn lemon black_pepper', 10, HOT, 1),
    _meal('sweet_potato_wedges', 'Baked sweet potato wedges', 'snack', 'sweet_potato spices oil', 35, OVEN, 1),
)
MEALS: dict[str, Meal] = {meal.key: meal for meal in ALL_MEALS}
