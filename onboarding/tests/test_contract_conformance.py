"""A real response from ``GET /api/profile/v1/`` has the shape the document promises.

The abbreviated example in docs/profile-contract.md section 5 is parsed and compared with what
the endpoint actually returns for a user in the same situation: the same keys at every level
(a ``"..."`` key in the example means "other keys omitted"), and the same kind of value.
"""
import json
import re
from pathlib import Path

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from goals.models import Goal

from .helpers import adult, answer_required, make_user, resolve_optional

DOC = Path(__file__).resolve().parents[2] / 'docs' / 'profile-contract.md'
OMITTED = '...'


def documented_example():
    text = DOC.read_text(encoding='utf-8')
    after = text.split('Abbreviated response:', 1)[1]
    block = re.search(r'```json\n(.*?)\n```', after, flags=re.DOTALL).group(1)
    return json.loads(block)


def kind(value):
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        return 'int'
    if isinstance(value, str):
        return 'str'
    if isinstance(value, list):
        return 'list'
    if isinstance(value, dict):
        return 'object'
    return 'null'


def mismatches(example, actual, path='$'):
    if example is None:  # "may be null": any value is allowed
        return
    if kind(example) != kind(actual):
        yield f'{path}: documented as {kind(example)}, returned {kind(actual)}'
        return
    if isinstance(example, dict):
        keys = {k for k in example if k != OMITTED}
        for key in sorted(keys - set(actual)):
            yield f'{path}.{key}: documented but not returned'
        if OMITTED not in example:
            for key in sorted(set(actual) - keys):
                yield f'{path}.{key}: returned but not documented'
        for key in sorted(keys & set(actual)):
            yield from mismatches(example[key], actual[key], f'{path}.{key}')
    elif isinstance(example, list) and example and example[0] != OMITTED and actual:
        yield from mismatches(example[0], actual[0], f'{path}[0]')


class ProfileContractConformanceTests(TestCase):
    def setUp(self):
        self.user = make_user()
        service = adult(self.user)
        answer_required(service)
        goal = Goal.objects.create(
            user=self.user, title='Run 5k', category='fitness', time_horizon='short', status='active',
            progress_pct=40)
        service.answer('goals.linked_goal_ids', [goal.pk])
        service.answer('body.height_cm', 172)            # sensitive: withheld, still reported
        service.answer('food.allergies', [])             # "none", said explicitly
        service.answer('activity.disliked_activities', [])
        service.skip('food.intolerances')
        resolve_optional(service)
        service.complete(service.review()['review_digest'])
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_the_documented_example_describes_a_real_response(self):
        response = self.api.get(reverse('api_profile_contract'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(mismatches(documented_example(), response.json())), [])

    def test_a_response_that_includes_sensitive_values_only_adds_the_documented_value_keys(self):
        redacted = self.api.get(reverse('api_profile_contract')).json()['fields']['body.height_cm']
        full = self.api.get(reverse('api_profile_contract'), {'include_sensitive': 'true'}).json()['fields']['body.height_cm']
        self.assertEqual(set(full) - set(redacted), {'value', 'none'})
        self.assertEqual(set(redacted) - set(full), {'redacted'})
        self.assertEqual(full['value'], 172)

    def test_the_comparison_itself_catches_drift(self):
        example = documented_example()
        actual = self.api.get(reverse('api_profile_contract')).json()
        broken = dict(actual)
        broken.pop('safety')
        broken['surprise'] = 1
        broken['onboarding'] = {**actual['onboarding'], 'complete': 'yes'}
        found = ' | '.join(mismatches(example, broken))
        self.assertIn('$.safety: documented but not returned', found)
        self.assertIn('$.surprise: returned but not documented', found)
        self.assertIn('$.onboarding.complete: documented as bool, returned str', found)
