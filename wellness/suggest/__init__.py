"""Suggesting a week of activity or meals from what someone told us about themselves.

* ``facts``: reads the confirmed profile through the documented contract.
* ``rules``: turns health and food answers into limits, or into a reason to suggest nothing.
* ``activity_library`` / ``food_library``: everything that can be suggested, with what each
  item loads or contains.
* ``activity`` / ``nutrition``: put a week together from the library, inside the limits.

Everything here runs on this server and nothing calls the language model. That is deliberate:
stored health answers are never sent to the provider (docs/privacy-and-operations.md), and
"this meal has no peanuts in it" can only be promised about a meal whose ingredients are known.
"""
