"""Test support for the mentor's context, memory and summaries: nothing here can reach a real
language model provider."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from core.llm import Completion, ProviderError, ToolCall  # noqa: F401  (re-exported for tests)
from mentor.models import Conversation, Message
from mentor.orchestrator import MentorOrchestrator
from memory import extraction
from memory.models import MemoryEntry
from memory.services import content_key
from onboarding.tests.helpers import make_user, onboard  # noqa: F401  (re-exported for tests)

SUMMARY_TEXT = 'The user is planning evening workouts and the mentor suggested a gentle start.'


def numbered(count):
    return [f'message {i}' for i in range(count)]


class RecordingModel:
    """Stands in for the mentor's model call and records exactly what the orchestrator sends.

    ``script`` is consumed first, one item per call: a reply text, an exception to raise
    (``core.llm.ProviderError`` for "the provider is down"), or a whole answer as a dict such
    as ``{'content': None, 'tool_calls': [...]}``. Once it is empty ``reply`` is used.
    """

    def __init__(self, reply='Happy to help.'):
        self.sent = []
        self.reply = reply
        self.script = []

    def __call__(self, messages, tools=None):
        self.sent.append(messages)
        item = self.script.pop(0) if self.script else self.reply
        if isinstance(item, Exception):
            raise item
        if isinstance(item, dict):
            return item  # a whole provider answer, for replies that are not plain text
        return {'content': item, 'tool_calls': []}


def use_recording_model(testcase) -> RecordingModel:
    model = RecordingModel()
    patch = mock.patch.object(MentorOrchestrator, '_call_llm', new=model)
    patch.start()
    testcase.addCleanup(patch.stop)
    return model


class FakeProvider:
    """Stands in for ``core.llm.complete``.

    A call with ``tools`` is a memory extraction: it returns the next scripted list of items
    (or raises it if it is an exception). A call without tools is a summary: it returns the
    next scripted text. Nothing scripted means "nothing to remember" / a default summary.
    """

    def __init__(self):
        self.calls = []
        self.memory_replies = []
        self.summary_replies = []

    def __call__(self, messages, *, tools=None, tool_choice=None, **kwargs):
        self.calls.append({'messages': messages, 'tools': tools, 'tool_choice': tool_choice, **kwargs})
        if tools:
            reply = self.memory_replies.pop(0) if self.memory_replies else []
            if isinstance(reply, Exception):
                raise reply
            return Completion(None, (ToolCall(extraction.TOOL_NAME, {'memories': reply}),), 10)
        reply = self.summary_replies.pop(0) if self.summary_replies else SUMMARY_TEXT
        if isinstance(reply, Exception):
            raise reply
        return Completion(reply, (), 10)

    @property
    def extraction_calls(self):
        return [c for c in self.calls if c['tools']]

    @property
    def summary_calls(self):
        return [c for c in self.calls if not c['tools']]


def use_provider(testcase) -> FakeProvider:
    provider = FakeProvider()
    patch = mock.patch('core.llm.complete', new=provider)
    patch.start()
    testcase.addCleanup(patch.stop)
    return provider


def item(content, evidence, kind='preference', **extra):
    """One memory item as the model's tool call would carry it."""
    return {'kind': kind, 'content': content, 'evidence': evidence, 'sensitive': False, **extra}


def conversation_with(user, texts, *, purpose=Conversation.Purpose.GENERAL, start=None, step=None):
    """A conversation whose messages alternate user / assistant, written ``step`` apart.

    ``texts`` is a list of strings; even positions are the user's, odd positions the mentor's.
    Returns ``(conversation, [messages])``.
    """
    conversation = Conversation.objects.create(user=user, purpose=purpose)
    start = start or timezone.now() - timedelta(days=1)
    step = step or timedelta(seconds=30)
    messages = []
    for index, text in enumerate(texts):
        role = Message.Role.USER if index % 2 == 0 else Message.Role.ASSISTANT
        message = Message.objects.create(conversation=conversation, role=role, content=text)
        Message.objects.filter(pk=message.pk).update(created_at=start + index * step)
        message.refresh_from_db()
        messages.append(message)
    return conversation, messages


def checked_memory(user, content, *, conversation=None, message=None, kind='preference',
                   observed=None, expires=None, **extra):
    """A memory entry as the server stores it after checking it against the user's words."""
    now = timezone.now()
    observed = observed or now
    return MemoryEntry.objects.create(
        user=user, memory_type=kind, content=content, source_conversation=conversation,
        source_message=message, evidence_checked_at=observed, content_key=content_key(content),
        last_observed_at=observed, expires_at=expires or now + timedelta(days=90), **extra,
    )
