"""Shared fixtures for the onboarding tests."""
from dataclasses import replace
from itertools import count
from unittest import mock

from django.contrib.auth import get_user_model

from onboarding import catalog as catalog_registry
from onboarding import extraction
from onboarding.catalog import get_catalog
from onboarding.catalog.schema import Catalog, Field, Requirement
from onboarding.catalog.types import DAYS, Choice
from onboarding.llm import Completion, ToolCall
from onboarding.services import ProfileService

User = get_user_model()
_emails = count(1)

REQUIRED_ANSWERS = {
    'communication.timezone': 'Asia/Kolkata',
    'goals.focus_areas': ['build_muscle', 'eat_healthier'],
    'schedule.weekly_availability': {
        day: (30 if day in ('mon', 'wed', 'fri') else 0) for day in DAYS
    },
    'activity.current_level': 'lightly_active',
    'food.dietary_pattern': 'vegetarian',
}


def make_user(prefix='user'):
    # No password: tests authenticate with force_login / force_authenticate, and hashing is slow.
    return User.objects.create_user(email=f'{prefix}{next(_emails)}@example.com', password=None)


def adult(user):
    """A user who has explicitly confirmed they are 18 or older."""
    service = ProfileService(user)
    service.answer('eligibility.adult_confirmed', True)
    return service


def answer_required(service):
    for field_id, value in REQUIRED_ANSWERS.items():
        service.answer(field_id, value)


def resolve_optional(service, *, decline=('health_safety',)):
    """Skip (or decline) every unresolved optional question, section by section."""
    for section in get_catalog().sections:
        if section.id in decline:
            service.decline_section(section.id)
        else:
            service.skip_section(section.id)


def onboard(user):
    """Drive a user all the way through review and completion."""
    service = adult(user)
    answer_required(service)
    resolve_optional(service)
    service.complete(service.review()['review_digest'])
    return service


def make_v2_catalog():
    """A hypothetical next release: one question changed incompatibly, one added."""
    v1 = get_catalog(1)
    fields = [
        replace(f, compatible_since=2) if f.id == 'activity.current_level' else f
        for f in v1.fields
    ]
    fields.append(Field(
        'habits.hydration', 'habits_barriers', Choice({'low': 'Low', 'ok': 'OK'}),
        'How is your hydration?', Requirement.OPTIONAL,
    ))
    return Catalog(2, v1.sections, tuple(fields), v1.safety_topics)


def switch_to_v2(testcase, catalog=None):
    """Make v2 the current questionnaire for the duration of one test."""
    patches = (
        mock.patch.dict(catalog_registry.CATALOGS, {2: catalog or make_v2_catalog()}),
        mock.patch.object(catalog_registry, 'CURRENT_VERSION', 2),
    )
    for patch in patches:
        patch.start()
        testcase.addCleanup(patch.stop)


def v2_where_incompatible(*field_ids):
    """A next release in which the given questions changed meaning (answers need reconfirming)."""
    v1 = get_catalog(1)
    fields = [replace(f, compatible_since=2) if f.id in field_ids else f for f in v1.fields]
    return Catalog(2, v1.sections, tuple(fields), v1.safety_topics)


class FakeModel:
    """Stands in for ``onboarding.llm.complete``: nothing here can reach a real provider.

    ``reads`` scripts what the model returns for each free-text reply (a list of tool calls,
    or an exception to raise); with nothing scripted it answers "no answer". ``lead_in`` is
    the acknowledgement text (or an exception to raise).
    """

    def __init__(self, reads=(), lead_in='Great, thank you.'):
        self.reads = list(reads)
        self.lead_in = lead_in
        self.calls = []

    def __call__(self, messages, *, tools=None, tool_choice=None, **kwargs):
        self.calls.append({'messages': messages, 'tools': tools, 'tool_choice': tool_choice, **kwargs})
        if tools:
            result = self.reads.pop(0) if self.reads else [ToolCall(extraction.NO_ANSWER, {})]
            if isinstance(result, Exception):
                raise result
            return Completion(None, tuple(result), 25)
        if isinstance(self.lead_in, Exception):
            raise self.lead_in
        return Completion(self.lead_in, (), 4)

    @property
    def extraction_calls(self):
        return [c for c in self.calls if c['tools']]

    @property
    def lead_in_calls(self):
        return [c for c in self.calls if not c['tools']]


def tool_call(field_id, value, unit=None):
    arguments = {'value': value}
    if unit is not None:
        arguments['unit'] = unit
    return ToolCall(extraction.tool_name(field_id), arguments)


def use_model(testcase, model=None):
    """Route the onboarding chat's provider calls to ``model`` for one test."""
    model = model or FakeModel()
    patch = mock.patch('onboarding.llm.complete', new=model)
    patch.start()
    testcase.addCleanup(patch.stop)
    return model
