"""Showing measurements in the units someone chose. Everything is stored in kg and cm."""
from __future__ import annotations

from .models import LiftEntry
from .suggest.facts import Facts

KG_PER_LB, CM_PER_INCH = 0.45359237, 2.54
_LIFTED = {
    LiftEntry.Load.EACH: '{} each', LiftEntry.Load.PLATES: '{} plates', LiftEntry.Load.TOTAL: '{} total',
    LiftEntry.Load.MACHINE: '{}', LiftEntry.Load.BAND: '{} band', LiftEntry.Load.ADDED: '+{}',
}


def is_imperial(facts: Facts) -> bool:
    return facts.value('communication.unit_system') == 'imperial'


def body_weight(kg, imperial: bool, *, change: bool = False) -> str:
    """"80.6 kg", or as a change "\u22121.2 kg"."""
    return _shown(float(kg) / (KG_PER_LB if imperial else 1), 'lb' if imperial else 'kg', change, '.1f')


def waist(cm, imperial: bool, *, change: bool = False) -> str:
    return _shown(float(cm) / (CM_PER_INCH if imperial else 1), 'in' if imperial else 'cm', change, '.1f')


def gym_weight(kg, imperial: bool, *, change: bool = False) -> str:
    """Like ``body_weight``, as precise as plates are: "62.5 kg", "1.25 kg", "135 lb"."""
    value = round(float(kg) / KG_PER_LB, 1) if imperial else round(float(kg), 2)
    return _shown(value, 'lb' if imperial else 'kg', change, 'g')


def lift(entry: LiftEntry, imperial: bool) -> str:
    """"24 kg each \u00d7 10": the weight, how it was counted and the repetitions, as far as given."""
    if entry.weight_kg is None:
        return f'{entry.reps} reps'
    text = _LIFTED[LiftEntry.Load(entry.load)].format(gym_weight(entry.weight_kg, imperial))
    return f'{text} \u00d7 {entry.reps}' if entry.reps else text


def lift_change(now: LiftEntry, before: LiftEntry | None, imperial: bool) -> str:
    """What moved between two entries counted the same way: the weight or, at the same weight,
    the repetitions."""
    if before is None:
        return ''
    if now.weight_kg != before.weight_kg:
        return gym_weight(now.weight_kg - before.weight_kg, imperial, change=True)
    if now.reps and before.reps and now.reps != before.reps:
        return f'{now.reps - before.reps:+d} reps'.replace('-', '\u2212')
    return 'same'


def _shown(value: float, unit: str, change: bool, style: str) -> str:
    text = format(value, ('+' if change else '') + style)
    return f'{text.replace("-", chr(8722))} {unit}'
