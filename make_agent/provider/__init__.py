"""LLM provider package.

Exports the provider protocol, stream chunk types, and concrete provider
implementations.  Use :func:`provider_for` to get a provider instance for a
given model name.
"""

from __future__ import annotations

from .anthropic import AnthropicProvider, _parse_retry_after
from .base import (
    AssistantState,
    ContextExceededChunk,
    Provider,
    StreamChunk,
    StreamEnd,
    TextDelta,
    ToolCallDelta,
    ToolCallStart,
    UsageDelta,
    is_context_exceeded,
    is_corrupt_message_history,
)
from .openai import OpenAIProvider
from .step import StepResult, StepToolCall, read_step, stream_step


def provider_name_for(model: str) -> str:
    """Return the provider name without creating an SDK client.

    Routing rules (checked against the lower-cased model name):

    - ``openai/`` prefix or ``gpt`` / ``o1`` / ``o3`` / ``o4`` in name → :class:`OpenAIProvider`
    - ``anthropic/`` prefix or ``claude`` in name → :class:`AnthropicProvider`
    - otherwise → :exc:`NotImplementedError`
    """
    lower = model.lower()
    if lower.startswith("openai/"):
        return "openai"
    if lower.startswith("anthropic/"):
        return "anthropic"
    if any(kw in lower for kw in ("gpt", "o1", "o3", "o4")):
        return "openai"
    if "claude" in lower:
        return "anthropic"
    raise NotImplementedError(
        f"No provider for model {model!r}. "
        "Supported prefixes / names: openai/, gpt, o1, o3, o4, anthropic/, claude."
    )


def provider_for(model: str) -> Provider:
    """Return the native SDK provider appropriate for *model*."""
    return (
        OpenAIProvider()
        if provider_name_for(model) == "openai"
        else AnthropicProvider()
    )


__all__ = [
    "AnthropicProvider",
    "AssistantState",
    "ContextExceededChunk",
    "OpenAIProvider",
    "Provider",
    "StreamChunk",
    "StreamEnd",
    "TextDelta",
    "ToolCallDelta",
    "ToolCallStart",
    "UsageDelta",
    "StepResult",
    "StepToolCall",
    "is_context_exceeded",
    "read_step",
    "stream_step",
    "is_corrupt_message_history",
    "provider_for",
    "provider_name_for",
    "_parse_retry_after",
]
