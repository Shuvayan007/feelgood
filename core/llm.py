"""The one place the application talks to the language model provider.

Deliberately narrow: send a prompt, get text or tool calls back. It never logs prompts or
replies (they contain what users tell us), only the class of any failure. Onboarding and the
mentor's memory and summaries all go through it, so a provider problem looks the same
everywhere: a ``ProviderError`` that callers turn into "nothing was saved" or "skip it".
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from django.conf import settings

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """The provider could not be reached, timed out, refused, or returned nothing usable."""


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict | None  # None when the model sent something that is not a JSON object


@dataclass(frozen=True)
class Completion:
    content: str | None
    tool_calls: tuple[ToolCall, ...]
    tokens: int | None


def complete(
    messages, *, tools=None, tool_choice=None, max_tokens: int = 400, temperature: float = 0.0,
    timeout: float | None = None, max_retries: int = 1,
) -> Completion:
    endpoint = settings.AZURE_OPENAI_ENDPOINT
    api_key = settings.AZURE_OPENAI_API_KEY
    if not endpoint or not api_key:
        raise ProviderError('not_configured')
    try:
        from openai import OpenAI

        client = OpenAI(
            base_url=endpoint, api_key=api_key, max_retries=max_retries,
            timeout=timeout or settings.LLM_TIMEOUT_SECONDS,
        )
        kwargs = {
            'model': settings.AZURE_OPENAI_DEPLOYMENT, 'messages': messages,
            'temperature': temperature, 'max_tokens': max_tokens,
        }
        if tools:
            kwargs['tools'] = tools
            if tool_choice:
                kwargs['tool_choice'] = tool_choice
        response = client.chat.completions.create(**kwargs)
        message = response.choices[0].message
    except Exception as error:  # network, timeout, auth, rate limit, malformed response...
        logger.warning('llm.failed error=%s', type(error).__name__)
        raise ProviderError(type(error).__name__) from None

    calls = []
    for call in message.tool_calls or []:
        try:
            arguments = json.loads(call.function.arguments)
        except (TypeError, ValueError):
            arguments = None
        calls.append(ToolCall(
            call.function.name, arguments if isinstance(arguments, dict) else None,
        ))
    tokens = getattr(getattr(response, 'usage', None), 'total_tokens', None)
    return Completion(
        message.content, tuple(calls), tokens if isinstance(tokens, int) else None,
    )
