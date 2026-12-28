"""How the onboarding chat reaches the language model: the shared provider wrapper
(``core.llm``) with onboarding's own, shorter timeout as the default.

The onboarding code and its tests use this module (``onboarding.llm.complete`` is what the
tests replace), so the names below are part of its interface.
"""
from __future__ import annotations

from django.conf import settings

from core import llm as _provider
from core.llm import Completion, ProviderError, ToolCall  # noqa: F401  (re-exported)


def complete(messages, **kwargs) -> Completion:
    if not kwargs.get('timeout'):
        kwargs['timeout'] = settings.ONBOARDING_LLM_TIMEOUT_SECONDS
    return _provider.complete(messages, **kwargs)
