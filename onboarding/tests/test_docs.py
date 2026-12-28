import inspect
import re
from pathlib import Path

from django.test import SimpleTestCase

from onboarding import errors
from onboarding.catalog import get_catalog
from onboarding.contract import CONTRACT_NAME, CONTRACT_VERSION
from onboarding.messages import CONTRACT_DISCLAIMER

DOC = Path(__file__).resolve().parents[2] / 'docs' / 'profile-contract.md'
ROW = re.compile(r'^\| `([a-z_]+\.[a-z_]+)` \|(.+)\|\s*$')


def appendix_rows(text):
    rows = {}
    for line in text.splitlines():
        match = ROW.match(line)
        if not match:
            continue
        cells = [c.strip() for c in match.group(2).split('|')]
        if len(cells) == 5:  # requirement, sensitive, unit, stale after, value
            rows[match.group(1)] = cells
    return rows


class ProfileContractDocumentationTests(SimpleTestCase):
    """The contract document is part of the contract: it must not drift from the code."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.text = DOC.read_text(encoding='utf-8')
        # Phrase checks ignore line wrapping and blockquote markers.
        unquoted = (re.sub(r'^>\s?', '', line) for line in cls.text.splitlines())
        cls.flat = ' '.join(' '.join(unquoted).split())
        cls.catalog = get_catalog()

    def assertDocumented(self, needle):
        # assertIn would print the whole document on failure.
        self.assertTrue(needle in self.flat, f'docs/profile-contract.md does not mention {needle!r}')

    def test_every_question_is_in_the_appendix_with_the_right_classification(self):
        rows = appendix_rows(self.text)
        self.assertEqual(set(rows), {f.id for f in self.catalog.fields})
        for field in self.catalog.fields:
            requirement, sensitive, unit, stale_after, _ = rows[field.id]
            with self.subTest(field.id):
                self.assertEqual(requirement, field.requirement.value)
                self.assertEqual(sensitive, 'yes' if field.is_sensitive else 'no')
                self.assertEqual(unit, field.unit or '-')
                expected = f'{field.refresh_after_days} days' if field.refresh_after_days else 'never'
                self.assertEqual(stale_after, expected)

    def test_the_appendix_lists_sections_in_catalog_order(self):
        documented = re.findall(r'^\*\*.+\*\* \(`([a-z_]+)`\)$', self.text, flags=re.MULTILINE)
        self.assertEqual(documented, [s.id for s in self.catalog.sections])

    def test_the_contract_name_version_and_fingerprint_example_match_the_code(self):
        self.assertDocumented(f'"name": "{CONTRACT_NAME}", "version": {CONTRACT_VERSION}')
        self.assertDocumented(f'/api/profile/v{CONTRACT_VERSION}/')
        self.assertDocumented(f'"fingerprint": "{self.catalog.fingerprint()[:8]}...')
        self.assertDocumented(f'**questionnaire v{self.catalog.version}**')

    def test_every_error_code_the_api_can_return_is_documented(self):
        codes = {
            cls.code for _, cls in inspect.getmembers(errors, inspect.isclass)
            if issubclass(cls, errors.OnboardingError) and cls is not errors.OnboardingError
            and cls is not errors.ProfileEditRejected  # only used by the profile page/API
        }
        codes.add('invalid_request')
        for code in codes:
            self.assertDocumented(f'`{code}`')

    def test_every_endpoint_is_documented(self):
        for endpoint in (
            'GET /api/profile/v1/', 'GET /api/onboarding/`', '/api/onboarding/questionnaire/',
            '/api/onboarding/review/', '/api/onboarding/answers/<field_id>/',
            '/api/onboarding/sections/<id>/skip/', '/api/onboarding/drafts/<field_id>/confirm/',
            '/api/onboarding/drafts/<field_id>/', '/api/onboarding/complete/',
            '/api/onboarding/conversation/', '/api/onboarding/chat/',
        ):
            self.assertDocumented(endpoint)

    def test_the_document_states_what_the_layer_does_not_provide(self):
        for phrase in ('never a medical assessment', 'No consent has been captured', 'release prerequisite'):
            self.assertDocumented(phrase)
        # The disclaimer the contract actually returns is quoted in the example.
        self.assertDocumented(f'"disclaimer": "{CONTRACT_DISCLAIMER.split(".")[0]}.')
