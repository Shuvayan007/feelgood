"""The one place the application talks to the language model provider.

There are two models, each a deployment of its own in the settings:

* the light one (``complete``) for conversation: send a prompt, get text or tool calls back.
  The mentor, onboarding, memory and summaries use it;
* the heavy one (``write_json``) for planning a week of exercise or meals: slow, paid by the
  thought, and always asked for an answer in a fixed shape.

Deliberately narrow. It never logs prompts or replies (they contain what users tell us), only
the class of any failure, so a provider problem looks the same everywhere: a ``ProviderError``
that callers turn into "nothing was saved", "skip it" or another way of doing it.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from django.conf import settings

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """The provider could not be reached, timed out, refused, or returned nothing usable."""

    tokens: int | None = None  # what it took all the same, when the provider said so


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict | None  # None when the model sent something that is not a JSON object


@dataclass(frozen=True)
class Completion:
    content: str | None
    tool_calls: tuple[ToolCall, ...]
    tokens: int | None


@dataclass(frozen=True)
class Written:
    data: dict
    tokens: int | None


def complete(
    messages, *, tools=None, tool_choice=None, max_tokens: int = 400, temperature: float = 0.0,
    timeout: float | None = None, max_retries: int = 1,
) -> Completion:
    request = {
        'model': settings.AZURE_OPENAI_DEPLOYMENT, 'messages': messages,
        'temperature': temperature, 'max_tokens': max_tokens,
    }
    if tools:
        request['tools'] = tools
        if tool_choice:
            request['tool_choice'] = tool_choice
    message, _, tokens = _ask(
        settings.AZURE_OPENAI_ENDPOINT, settings.AZURE_OPENAI_API_KEY, request,
        timeout=timeout or settings.LLM_TIMEOUT_SECONDS, max_retries=max_retries,
    )
    calls = []
    for call in message.tool_calls or []:
        try:
            arguments = json.loads(call.function.arguments)
        except (TypeError, ValueError):
            arguments = None
        calls.append(ToolCall(
            call.function.name, arguments if isinstance(arguments, dict) else None,
        ))
    return Completion(message.content, tuple(calls), tokens)


def has_heavy_model() -> bool:
    """Whether a heavy model is set up. Whether it answers is only known by asking."""
    return bool(settings.AZURE_OPENAI_HEAVY_DEPLOYMENT and all(_heavy_access()))


def write_json(
    messages, *, name: str, schema: dict, max_tokens: int = 25_000, timeout: float | None = None,
) -> Written:
    """Ask the heavy model for one JSON object in the shape of ``schema``.

    It is a reasoning model, which changes the request: no temperature, a token limit that has
    to cover its thinking too, and a schema for the answer, because it refuses tools on this
    API. It is asked once: every attempt is slow and paid for, and callers can do without.

    A schema settles the shape of an answer and nothing else. What is in it is still only what a
    model came up with, and for the caller to check.
    """
    request = {
        'model': settings.AZURE_OPENAI_HEAVY_DEPLOYMENT, 'messages': messages,
        'max_completion_tokens': max_tokens,
        'response_format': {
            'type': 'json_schema', 'json_schema': {'name': name, 'strict': True, 'schema': schema},
        },
    }
    if settings.AZURE_OPENAI_HEAVY_REASONING_EFFORT:
        request['reasoning_effort'] = settings.AZURE_OPENAI_HEAVY_REASONING_EFFORT
    message, finish_reason, tokens = _ask(
        *_heavy_access(), request, timeout=timeout or settings.AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS,
        max_retries=0, heavy=True,
    )
    if finish_reason != 'stop' or getattr(message, 'refusal', None):
        # Out of tokens half-way, stopped by a content filter, or declined.
        raise _failure('Incomplete' if finish_reason == 'length' else 'Refused', heavy=True, tokens=tokens)
    try:
        data = json.loads(message.content)
    except (TypeError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise _failure('NotJSON', heavy=True, tokens=tokens)
    return Written(data, tokens)


def _heavy_access() -> tuple[str, str]:
    """The heavy model's endpoint and key: its own, or those of the light model."""
    return (
        settings.AZURE_OPENAI_HEAVY_ENDPOINT or settings.AZURE_OPENAI_ENDPOINT,
        settings.AZURE_OPENAI_HEAVY_API_KEY or settings.AZURE_OPENAI_API_KEY,
    )


def _ask(endpoint, api_key, request: dict, *, timeout, max_retries, heavy=False):
    """The message that came back, why it ended there, and the tokens it took."""
    if not endpoint or not api_key:
        raise ProviderError('not_configured')
    try:
        from openai import OpenAI

        client = OpenAI(base_url=endpoint, api_key=api_key, max_retries=max_retries, timeout=timeout)
        response = client.chat.completions.create(**request)
        message, finish_reason = response.choices[0].message, response.choices[0].finish_reason
    except Exception as error:  # network, timeout, auth, rate limit, malformed response...
        raise _failure(type(error).__name__, heavy) from None
    tokens = getattr(getattr(response, 'usage', None), 'total_tokens', None)
    return message, finish_reason, tokens if isinstance(tokens, int) else None


def _failure(reason: str, heavy: bool, tokens: int | None = None) -> ProviderError:
    logger.warning('llm.failed error=%s%s', reason, ' model=heavy' if heavy else '')
    error = ProviderError(reason)
    error.tokens = tokens
    return error
