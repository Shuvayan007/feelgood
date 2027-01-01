"""The safety rules: from what someone told us to what may be suggested to them.

One principle covers everything about health: **apply what can be checked here, and step aside
where it cannot.** "No dairy" can be checked against a list of ingredients; "low sodium" cannot,
so for that nothing is suggested and the person is pointed to whoever gave the advice. Not
knowing is never read as "nothing to report": it makes activity suggestions milder and meals
plainer, and for food allergies it means asking first.

None of this is a medical assessment and none of it clears anyone for anything. The tables are
meant to be read by a clinician: docs/wellness.md lists them in plain language.
"""
from __future__ import annotations

from dataclasses import dataclass

from .activity_library import GENTLE, HARD, MODERATE, Item
from .facts import Facts
from .food_library import Meal, groups_for

FINISH_ONBOARDING = 'onboarding'


@dataclass(frozen=True)
class Stop:
    """A reason to suggest nothing. ``fix`` names the question that would clear it, if any."""

    text: str
    fix: str = ''


@dataclass(frozen=True)
class Unknown:
    """Something relevant the person has not told us, which made the limits tighter."""

    field_id: str
    label: str


@dataclass(frozen=True)
class Limits:
    stops: tuple[Stop, ...] = ()
    # What was applied, in words for the person it applies to.
    notes: tuple[str, ...] = ()
    unknown: tuple[Unknown, ...] = ()


NOT_READY = Stop('Finish getting started first, so there is something to base this on.', FINISH_ONBOARDING)
PREGNANCY = Stop(
    'During pregnancy, after a birth and while breastfeeding your needs are your own, and we '
    "can't judge them, so we don't suggest anything here. Your doctor or midwife can."
)


def _list(words, last='and') -> str:
    words = list(words)
    return f'{", ".join(words[:-1])} {last} {words[-1]}' if len(words) > 1 else ''.join(words)


def _unknown(facts: Facts, questions) -> tuple[Unknown, ...]:
    return tuple(Unknown(fid, label) for fid, label in questions if not facts.knows(fid))


# ── activity ────────────────────────────────────────────────────

AREA_NAMES = {
    'neck': 'neck', 'shoulder': 'shoulders', 'elbow': 'elbows', 'wrist_or_hand': 'wrists and hands',
    'upper_back': 'upper back', 'lower_back': 'lower back', 'hip': 'hips', 'knee': 'knees',
    'ankle_or_foot': 'ankles and feet',
}
MOBILITY_AREAS = {
    'limited_knee_mobility': ('knee',), 'limited_hip_mobility': ('hip',),
    'limited_back_mobility': ('upper_back', 'lower_back'),
    'limited_neck_or_shoulder_mobility': ('neck', 'shoulder'),
    'limited_wrist_or_hand_use': ('wrist_or_hand',), 'limited_ankle_or_foot_mobility': ('ankle_or_foot',),
}
SEATED = frozenset({'uses_mobility_aid', 'prefers_seated_exercise'})


@dataclass(frozen=True)
class Care:
    """How far to go with a given condition or medicine."""

    effort: int = HARD
    impact: bool = True
    heavy: bool = True
    contact: bool = True


CAREFUL = Care(GENTLE, impact=False, heavy=False, contact=False)
CONDITION_CARE = {
    'heart_or_circulatory': CAREFUL,
    'high_blood_pressure': Care(MODERATE, heavy=False),
    'diabetes_or_blood_sugar': Care(MODERATE),
    'breathing_or_asthma': Care(MODERATE),
    'bone_or_joint': Care(MODERATE, impact=False, heavy=False),
    'digestive': Care(),
    'kidney': Care(MODERATE),
    'thyroid_or_hormonal': Care(MODERATE),
    'disordered_eating_history': Care(MODERATE),
    'other': CAREFUL,
}
MEDICINE_CARE = {
    'blood_pressure': Care(MODERATE, heavy=False),
    'blood_thinners': Care(MODERATE, contact=False),
    'diabetes_or_insulin': Care(MODERATE),
    'heart': CAREFUL,
    'asthma_or_inhaler': Care(MODERATE),
    'other': Care(MODERATE, impact=False, heavy=False),
}
# A clinician's advice is the limit. These are applied; any other advice stops suggestions.
ADVICE_CARE = {
    'avoid_high_impact': (Care(impact=False), 'nothing high-impact'),
    'avoid_heavy_lifting': (Care(heavy=False), 'no heavy lifting'),
    'low_intensity_only': (Care(GENTLE), 'gentle effort only'),
    'heart_rate_limit': (Care(GENTLE), 'gentle effort only'),
    'avoid_heat': (Care(), ''),
}
SUPERVISED = Stop(
    'You told us a clinician advised exercising only with supervision, so we leave the planning to them.'
)
ACTIVITY_ADVICE_WE_CANNOT_CHECK = Stop(
    "You told us about advice from a clinician that we can't check a plan against, so we don't "
    'suggest one. The person who gave you the advice can.'
)
ACTIVITY_QUESTIONS = (
    ('health.injuries', 'injuries'), ('health.conditions', 'health conditions'),
    ('health.medication_categories', 'regular medicines'),
    ('health.clinician_activity_advice', 'advice from a clinician about exercise'),
)


@dataclass(frozen=True)
class ActivityLimits(Limits):
    effort: int = HARD
    impact: bool = True
    heavy: bool = True
    contact: bool = True
    balance: bool = True
    seated: bool = False
    cool: bool = False
    avoid: frozenset[str] = frozenset()   # body areas not to load at all
    spare: frozenset[str] = frozenset()   # body areas to keep impact and heavy weights off

    def allows(self, item: Item) -> bool:
        """Whether an item from the activity library may be suggested."""
        return not (
            item.effort > self.effort
            or item.loads & self.avoid
            or ((item.impact or item.heavy) and item.loads & self.spare)
            or (item.impact and not self.impact)
            or (item.heavy and not self.heavy)
            or (item.contact and not self.contact)
            or (item.balance and not self.balance)
            or (self.seated and not item.seated)
        )


def _care_note(care: Care) -> str:
    parts = []
    if care.effort < HARD:
        parts.append('gentle effort only' if care.effort == GENTLE else 'no harder than moderate')
    if not care.impact:
        parts.append('nothing high-impact')
    if not care.heavy:
        parts.append('no heavy lifting')
    if not care.contact:
        parts.append('no contact sports or bike rides')
    text = _list(parts)
    return (
        f'{text[0].upper()}{text[1:]}, because of a health condition or medicine you told us about. '
        'Talk to your doctor before doing more than you do now.'
    )


def activity_limits(facts: Facts) -> ActivityLimits:
    if not facts.ready:
        return ActivityLimits(stops=(NOT_READY,))
    stops, notes, cares = [], [], []
    avoid, spare = set(), set()

    advice = facts.items('health.clinician_activity_advice')
    if 'supervised_only' in advice:
        stops.append(SUPERVISED)
    elif any(item not in ADVICE_CARE for item in advice):
        stops.append(ACTIVITY_ADVICE_WE_CANNOT_CHECK)
    if facts.value('health.pregnancy_considerations', 'not_applicable') != 'not_applicable':
        stops.append(PREGNANCY)

    applied = [ADVICE_CARE[item] for item in advice if item in ADVICE_CARE]
    cares += [care for care, _ in applied]
    words = dict.fromkeys(word for _, word in applied if word)
    if words:
        notes.append(f'Within the advice you said a clinician gave you: {_list(words)}.')
    if 'heart_rate_limit' in advice:
        notes.append("Stay under the heart-rate limit you were given. We can't measure it.")
    if 'avoid_heat' in advice:
        notes.append('Choose a cool place and a cool time of day, as you were advised.')

    # An option this table does not know (a later questionnaire) gets the most careful treatment.
    health = [CONDITION_CARE.get(c, CAREFUL) for c in facts.items('health.conditions')]
    health += [MEDICINE_CARE.get(m, CAREFUL) for m in facts.items('health.medication_categories')]
    health = [care for care in health if care != Care()]
    if health:
        combined = _combine(health)
        cares.append(combined)
        notes.append(_care_note(combined))

    for injury in facts.items('health.injuries'):
        past = injury['status'] == 'past'
        if injury['area'] in AREA_NAMES:
            (spare if past else avoid).add(injury['area'])
        elif past:
            cares.append(Care(impact=False, heavy=False))
        else:
            cares.append(CAREFUL)
            notes.append("Gentle movement only, because we can't tell what affects the injury you listed as somewhere else.")
    limitations = facts.items('activity.mobility_limitations')
    for limitation in limitations:
        avoid.update(MOBILITY_AREAS.get(limitation, ()))
        if limitation not in MOBILITY_AREAS and limitation not in SEATED and limitation != 'balance_difficulty':
            cares.append(CAREFUL)
    spare -= avoid
    if avoid:
        notes.append(
            f'Nothing that loads your {_list((AREA_NAMES[a] for a in AREA_NAMES if a in avoid), "or")}, '
            'because of what you told us about injuries or movement.'
        )
    if spare:
        notes.append(
            f'Nothing high-impact or heavy for your {_list((AREA_NAMES[a] for a in AREA_NAMES if a in spare), "or")}, '
            'because of a past injury.'
        )
    seated = bool(SEATED & set(limitations))
    if seated:
        notes.append('Seated movements only, as you told us suits you.')
    steady = 'balance_difficulty' not in limitations
    if not steady:
        notes.append('Nothing that depends on steady balance.')

    unknown = _unknown(facts, ACTIVITY_QUESTIONS)
    hurts_somewhere = (
        'pain_or_injury' in facts.items('habits.barriers')
        and not facts.items('health.injuries') and not limitations
    )
    if hurts_somewhere and not any(u.field_id == 'health.injuries' for u in unknown):
        unknown = (Unknown('health.injuries', 'where the pain or injury you mentioned is'), *unknown)
    if unknown:
        cares.append(Care(MODERATE, impact=False, heavy=False, contact=False))
        notes.append('Low-impact and no harder than moderate, because there are things we don\'t know (below).')

    overall = _combine(cares)
    return ActivityLimits(
        stops=tuple(stops), notes=tuple(notes), unknown=unknown,
        effort=overall.effort, impact=overall.impact, heavy=overall.heavy, contact=overall.contact,
        balance=steady, seated=seated, cool='avoid_heat' in advice,
        avoid=frozenset(avoid), spare=frozenset(spare),
    )


def _combine(cares) -> Care:
    """The strictest of each."""
    cares = list(cares) or [Care()]
    return Care(
        min(c.effort for c in cares), all(c.impact for c in cares),
        all(c.heavy for c in cares), all(c.contact for c in cares),
    )


# ── nutrition ───────────────────────────────────────────────────

_MEAT = frozenset({'poultry', 'red_meat', 'beef', 'pork'})
_FISH = frozenset({'fish', 'shellfish'})
_VEGAN = _MEAT | _FISH | {'egg', 'dairy', 'honey'}
# What each way of eating leaves out. Anything unrecognised is treated as plant-based.
DIET_AVOIDS = {
    'omnivore': frozenset(), 'flexitarian': frozenset(), 'pescatarian': _MEAT,
    'eggetarian': _MEAT | _FISH, 'vegetarian': _MEAT | _FISH | {'egg'}, 'vegan': _VEGAN,
}
CULTURE_AVOIDS = {
    'halal': frozenset({'pork', 'alcohol'}), 'kosher': frozenset({'pork', 'shellfish'}),
    'no_pork': frozenset({'pork'}), 'no_beef': frozenset({'beef'}), 'no_alcohol': frozenset({'alcohol'}),
    'no_onion_or_garlic': frozenset({'onion_garlic'}),
}
# Advice that can be checked against a list of ingredients. Any other advice stops suggestions.
DIET_ADVICE_AVOIDS = {'gluten_free': 'gluten', 'dairy_free': 'dairy'}
DIET_ADVICE_WELCOMES = frozenset({'high_protein'})
# Food is part of how these are looked after, so meals are left to someone who knows the person.
FOOD_IS_TREATMENT = frozenset({'diabetes_or_blood_sugar', 'kidney', 'disordered_eating_history'})
FOOD_INTERACTS_WITH = frozenset({'diabetes_or_insulin', 'blood_thinners'})
# Any other condition or medicine keeps meals plain, except these.
NO_EFFECT_ON_FOOD = frozenset({'breathing_or_asthma', 'bone_or_joint', 'asthma_or_inhaler'})
NOT_PLAIN = frozenset({'salty', 'sweet', 'rich'})

FOOD_NEEDS_A_PROFESSIONAL = Stop(
    "Food is part of looking after something you told us about your health, and we can't judge what "
    'is right for you, so we don\'t suggest meals. A doctor or dietitian who knows you can.'
)
FOOD_ADVICE_WE_CANNOT_CHECK = Stop(
    "You told us a clinician gave you advice about food that we can't check a meal against, so we "
    'leave meals to them.'
)
NUTRITION_QUESTIONS = (
    ('food.intolerances', 'food intolerances'), ('health.conditions', 'health conditions'),
    ('health.medication_categories', 'regular medicines'),
    ('health.clinician_dietary_advice', 'advice from a clinician about food'),
)


@dataclass(frozen=True)
class NutritionLimits(Limits):
    avoid: frozenset[str] = frozenset()    # food groups a meal must not contain
    strict: frozenset[str] = frozenset()   # food groups it must not contain even as traces
    plain: bool = False
    meat_apart_from_dairy: bool = False

    def allows(self, meal: Meal) -> bool:
        """Whether a meal from the food library may be suggested."""
        return not (
            meal.contains & (self.avoid | self.strict)
            or meal.may_contain & self.strict
            or (self.plain and meal.flags & NOT_PLAIN)
            or (self.meat_apart_from_dairy and meal.contains & _MEAT and 'dairy' in meal.contains)
        )


def _quoted(labels) -> str:
    return _list(f'\u201c{label}\u201d' for label in labels)


def _allergies(facts: Facts, stops: list, notes: list) -> set[str]:
    """Food groups to keep out completely. Not knowing, or not understanding, means asking."""
    question = 'food.allergies'
    labels = facts.items(question)
    if not facts.knows(question):
        stops.append(Stop(
            'It has been a while since you told us about food allergies. Please check your answer is '
            'still right and save it again before we suggest any food.'
            if facts.value(question) is not None else
            'Before suggesting any food we need to know about food allergies. If you have none, say so there.',
            question,
        ))
    found = {label: groups_for(label) for label in labels}
    unclear = [label for label, groups in found.items() if not groups]
    if unclear:
        stops.append(Stop(
            f"We can't check meals against {_quoted(unclear)} in your list of allergies. Try the everyday "
            'name of the food.', question,
        ))
    clear = [label for label, groups in found.items() if groups]
    if clear:
        notes.append(
            f'No {_list(clear, "or")}, and nothing packaged that often carries traces. Always read the label yourself.'
        )
    return set().union(*(groups for groups in found.values() if groups))


def food_health_stops(facts: Facts) -> list[Stop]:
    """What in someone's health means food is for a professional to decide: no suggested
    meals, and no calorie or macro targets."""
    stops = []
    advice = facts.items('health.clinician_dietary_advice')
    if any(a not in DIET_ADVICE_AVOIDS and a not in DIET_ADVICE_WELCOMES for a in advice):
        stops.append(FOOD_ADVICE_WE_CANNOT_CHECK)
    conditions = set(facts.items('health.conditions'))
    medicines = set(facts.items('health.medication_categories'))
    if conditions & FOOD_IS_TREATMENT or medicines & FOOD_INTERACTS_WITH:
        stops.append(FOOD_NEEDS_A_PROFESSIONAL)
    if facts.value('health.pregnancy_considerations', 'not_applicable') != 'not_applicable':
        stops.append(PREGNANCY)
    return stops


def nutrition_limits(facts: Facts) -> NutritionLimits:
    if not facts.ready:
        return NutritionLimits(stops=(NOT_READY,))
    stops, notes = [], []
    strict = _allergies(facts, stops, notes)
    avoid: set[str] = set()

    advice = facts.items('health.clinician_dietary_advice')
    for item in advice:
        if item in DIET_ADVICE_AVOIDS:
            strict.add(DIET_ADVICE_AVOIDS[item])
    conditions = set(facts.items('health.conditions'))
    medicines = set(facts.items('health.medication_categories'))
    stops += food_health_stops(facts)

    labels = facts.items('food.intolerances')
    found = {label: groups_for(label) for label in labels}
    for groups in found.values():
        avoid |= groups
    if any(found.values()):
        notes.append(f'No {_list((label for label, groups in found.items() if groups), "or")}.')
    unclear = [label for label, groups in found.items() if not groups]
    if unclear:
        notes.append(f"We couldn't check for {_quoted(unclear)}, so look each meal over for that.")
    if 'gluten' in avoid | strict:
        notes.append('Check that spice mixes, stock and sauces are gluten-free too.')

    pattern = facts.value('food.dietary_pattern')
    avoid |= DIET_AVOIDS.get(pattern, _VEGAN)
    if pattern not in DIET_AVOIDS:
        notes.append(
            "You eat in a way we don't have a list for, so everything here is plant-based. Change whatever doesn't fit."
        )
    customs = facts.items('food.cultural_preferences')
    for custom in customs:
        avoid |= CULTURE_AVOIDS.get(custom, frozenset())
    if {'halal', 'kosher'} & set(customs) and not _MEAT <= avoid:
        kind = 'halal' if 'halal' in customs else 'kosher'
        notes.append(f'Choose {kind} meat, and check that anything packaged is {kind} too.')
    if 'fasting_days' in customs:
        notes.append('Move or skip meals on the days you fast.')
    if 'other' in customs:
        notes.append('You mentioned another food practice. Change anything that does not fit it.')

    unknown = _unknown(facts, NUTRITION_QUESTIONS)
    health = (conditions | medicines) - NO_EFFECT_ON_FOOD
    if health:
        notes.append(
            'Nothing salty, sweet or rich, because of a health condition or medicine you told us about. '
            'Check with your doctor or pharmacist whether it affects what you can eat.'
        )
    elif unknown:
        notes.append("Nothing salty, sweet or rich, because there are things we don't know (below).")

    return NutritionLimits(
        stops=tuple(stops), notes=tuple(notes), unknown=unknown,
        avoid=frozenset(avoid), strict=frozenset(strict), plain=bool(health or unknown),
        meat_apart_from_dairy='kosher' in customs,
    )
