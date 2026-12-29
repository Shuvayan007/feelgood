"""Shared fixtures for the wellness tests."""
from onboarding.catalog import get_catalog
from onboarding.tests.helpers import (
    REQUIRED_ANSWERS, adult, answer_required, make_user, resolve_optional,
)

from wellness.suggest.facts import Facts

# Every question that bears on safety, answered "none".
NOTHING_TO_REPORT = {
    'food.allergies': [], 'food.intolerances': [], 'health.injuries': [], 'health.conditions': [],
    'health.medication_categories': [], 'health.clinician_activity_advice': [],
    'health.clinician_dietary_advice': [],
}


def facts(answers=None, *, stale=(), ready=True) -> Facts:
    """What is known about someone, without a database. ``None`` leaves a question unanswered;
    everything about safety is "none" unless it is given."""
    values = {**REQUIRED_ANSWERS, **NOTHING_TO_REPORT, **(answers or {})}
    return Facts({
        'fields': {
            field_id: {'status': 'confirmed', 'value': value, 'stale': field_id in stale}
            for field_id, value in values.items() if value is not None
        },
        'questionnaire': {'version': get_catalog().version},
        'onboarding': {'complete': ready},
    })


def person(answers=None, prefix='user'):
    """Someone who has finished onboarding with these answers (same rules as ``facts``)."""
    user = make_user(prefix)
    service = adult(user)
    answer_required(service)
    for field_id, value in {**NOTHING_TO_REPORT, **(answers or {})}.items():
        if value is not None:
            service.answer(field_id, value)
    resolve_optional(service)
    service.complete(service.review()['review_digest'])
    return user


def options(field_id) -> list[str]:
    """Every option the questionnaire offers for a question."""
    return [value for value, _ in get_catalog().field(field_id).type.options]
