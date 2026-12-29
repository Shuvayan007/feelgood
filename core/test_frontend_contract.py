"""The scripts find their elements by id and data attribute. Nothing runs them in the tests, so this
keeps the templates and the scripts agreeing about the names; a rename on either side fails here
instead of silently breaking the page."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
SCRIPTS = ('app.js', 'onboarding.js')

ELEMENT_ID = re.compile(r"getElementById\('([^']+)'\)")
DATA_READ = re.compile(r"getAttribute\('(data-[a-z0-9-]+)'\)|\[(data-[a-z0-9-]+)[\]=]")
DATA_SET = re.compile(r"setAttribute\('(data-[a-z0-9-]+)'")
# Looked up behind an ``if (element)`` guard: the page is not required to have it.
OPTIONAL_IDS = {'theme-toggle'}
# The Habits page says "Coming Soon!" for now. Its script stays for when the page is back.
PAUSED_ATTRIBUTES = {'data-habit-log'}


def script(name):
    return (ROOT / 'static' / 'js' / name).read_text(encoding='utf-8')


def templates():
    return '\n'.join(p.read_text(encoding='utf-8') for p in sorted((ROOT / 'templates').rglob('*.html')))


def has_id(html, element_id):
    """``id="x"`` in the markup, or ``json_script:"x"`` (Django writes the id itself)."""
    return re.search(rf'''(?:\bid=|json_script:)["']{re.escape(element_id)}["']''', html) is not None


class FrontendContractTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.html = templates()

    def test_the_scripts_exist_and_look_for_something(self):
        for name in SCRIPTS:
            self.assertTrue(ELEMENT_ID.search(script(name)), name)

    def test_every_element_a_script_looks_up_by_id_is_in_a_template(self):
        for name in SCRIPTS:
            for element_id in sorted(set(ELEMENT_ID.findall(script(name))) - OPTIONAL_IDS):
                with self.subTest(script=name, id=element_id):
                    self.assertTrue(has_id(self.html, element_id), f'no element with id "{element_id}"')

    def test_every_data_attribute_a_script_reads_is_provided_by_a_template(self):
        for name in SCRIPTS:
            source = script(name)
            read = {a or b for a, b in DATA_READ.findall(source)}
            for attribute in sorted(read - set(DATA_SET.findall(source)) - PAUSED_ATTRIBUTES):
                with self.subTest(script=name, attribute=attribute):
                    self.assertIn(attribute, self.html)

    def test_the_chat_page_keeps_the_ids_the_chat_script_depends_on(self):
        chat = (ROOT / 'templates' / 'mentor' / 'chat.html').read_text(encoding='utf-8')
        for element_id in ('chat-messages', 'chat-empty', 'chat-form', 'chat-input', 'conversation-id',
                           'chat-status', 'delete-dialog', 'delete-dialog-body'):
            with self.subTest(id=element_id):
                self.assertTrue(has_id(chat, element_id), f'chat.html has no element with id "{element_id}"')
