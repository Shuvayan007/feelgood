"""Suggesting a week of activity or meals from what someone told us about themselves.

* ``facts``: reads the confirmed profile through the documented contract.
* ``rules``: turns health and food answers into limits, or into a reason to suggest nothing.
* ``activity_library`` / ``food_library``: everything that can be suggested, with what each
  item loads or contains.
* ``activity`` / ``nutrition``: put a week together from the library, inside the limits.
* ``ai_activity`` / ``ai_meals``: the same with the heavy model: what to ask it, and what is
  usable of its answer.

Nothing here calls a model; ``wellness.services`` does, with the request made here. Two things
hold for every request and every answer. Stored health answers are never sent to the provider,
only what they leave to choose from (docs/wellness.md section 2). And "this meal has no peanuts in
it" can only be promised about a meal whose ingredients are known, so a model composes dishes of
those and nothing else.
"""
