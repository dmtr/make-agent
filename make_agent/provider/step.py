"""One model step: pull-driven streaming or a fully assembled response.

Neither entry point dispatches tools or retains conversation history.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import AsyncIterator, Callable

from .base import (
    AssistantState,
    ContextExceededChunk,
    Provider,
    StreamEnd,
    TextDelta,
    ToolCallDelta,
    ToolCallStart,
    UsageDelta,
)

OUTPUT_LIMIT_REASONS = ("length", "max_tokens")


@dataclass
class StepToolCall:
    """An assembled call with byte-for-byte, unparsed argument text."""

    id: str
    name: str
    arguments: str


@dataclass
class StepResult:
    """Completed response, or a flagged partial/invalid provider stream."""

    content: str = ""
    tool_calls: list[StepToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str | None = None
    provider_state: dict | None = None
    output_limited: bool = False
    context_exceeded: bool = False
    stream_error: str | None = None


async def stream_step(
    provider: Provider,
    model: str,
    messages: list[dict],
    tools: list[dict],
    max_tokens: int,
    *,
    use_prompt_cache: bool = False,
    reasoning_effort: str = "auto",
    on_usage: Callable[[UsageDelta], None] | None = None,
) -> AsyncIterator[TextDelta | StepResult]:
    """Yield prose as pulled by the consumer, then exactly one StepResult.

    No background reader is started. Consumers that stop early should close the
    iterator. Context overflow ends consumption and closes the provider stream.
    Raw arguments (even empty or malformed JSON) are left to the caller's policy.
    """
    result = StepResult()
    content_parts: list[str] = []
    calls: list[tuple[int, StepToolCall]] = []
    active: dict[int, StepToolCall] = {}
    call_ids: set[str] = set()
    stream = provider.astream(
        model,
        messages,
        tools,
        max_tokens,
        use_prompt_cache=use_prompt_cache,
        reasoning_effort=reasoning_effort,
    )
    try:
        async for chunk in stream:
            if isinstance(chunk, TextDelta):
                content_parts.append(chunk.text)
                yield chunk
            elif isinstance(chunk, AssistantState):
                result.provider_state = {"provider": chunk.provider, "data": chunk.data}
            elif isinstance(chunk, StreamEnd):
                if (
                    result.stop_reason is not None
                    and result.stop_reason != chunk.reason
                ):
                    result.stream_error = "Conflicting stop reasons in provider stream"
                result.stop_reason = chunk.reason
                result.output_limited |= chunk.reason in OUTPUT_LIMIT_REASONS
            elif isinstance(chunk, ContextExceededChunk):
                result.context_exceeded = True
                break
            elif isinstance(chunk, ToolCallStart):
                if chunk.index in active or chunk.id in call_ids:
                    result.stream_error = (
                        "Duplicate tool-call index or ID in provider stream"
                    )
                call = StepToolCall(chunk.id, chunk.name, "")
                calls.append((chunk.index, call))
                active[chunk.index] = call
                call_ids.add(chunk.id)
            elif isinstance(chunk, ToolCallDelta):
                if chunk.index not in active:
                    result.stream_error = (
                        "Tool arguments arrived before a tool-call start"
                    )
                else:
                    active[chunk.index].arguments += chunk.args_delta
            elif isinstance(chunk, UsageDelta):
                if on_usage is not None:
                    on_usage(chunk)
                result.input_tokens += chunk.input_tokens
                result.output_tokens += chunk.output_tokens
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            await close()

    result.content = "".join(content_parts)
    # Stable sorting preserves every proposal, even invalid duplicate indices.
    result.tool_calls = [call for _, call in sorted(calls, key=lambda item: item[0])]
    yield result


async def read_step(
    provider: Provider,
    model: str,
    messages: list[dict],
    tools: list[dict],
    max_tokens: int,
    *,
    use_prompt_cache: bool = False,
    reasoning_effort: str = "auto",
    on_token: Callable[[str], None] | None = None,
) -> StepResult:
    """Collect one step, optionally forwarding prose to a synchronous callback.

    Provider/callback exceptions propagate after stream cleanup. Stop reasons,
    limits, malformed streams, and argument validation are consumer policy.
    """
    stream = stream_step(
        provider,
        model,
        messages,
        tools,
        max_tokens,
        use_prompt_cache=use_prompt_cache,
        reasoning_effort=reasoning_effort,
    )
    try:
        async for event in stream:
            if isinstance(event, TextDelta):
                if on_token is not None:
                    on_token(event.text)
            else:
                return event
    finally:
        await stream.aclose()
    raise RuntimeError("Step reader ended without a result")
