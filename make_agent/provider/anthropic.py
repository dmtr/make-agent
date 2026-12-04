"""Anthropic SDK provider implementation.

Translates OpenAI-style message dicts to Anthropic wire format at the call
boundary.  The rest of the codebase uses OpenAI-style dicts throughout.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator

import anthropic

from .base import (
    AssistantState,
    ContextExceededChunk,
    StreamChunk,
    StreamEnd,
    TextDelta,
    ToolCallDelta,
    ToolCallStart,
    UsageDelta,
    is_context_exceeded,
)

from .reasoning import (
    DEFAULT_REASONING_EFFORT,
    CustomEndpointEffortError,
    reasoning_kwargs,
    uses_effort_passthrough,
)

logger = logging.getLogger(__name__)

MAX_RETRIES = 5
BACKOFF_CAP = 60


def _parse_retry_after(exc: anthropic.RateLimitError) -> float | None:
    """Return wait time in seconds from Retry-After headers, or None."""
    try:
        headers = exc.response.headers if exc.response is not None else {}
    except Exception:
        return None
    if ms := headers.get("retry-after-ms"):
        return float(ms) / 1000
    if sec := headers.get("retry-after"):
        return float(sec)
    return None


def _openai_tools_to_anthropic(tools: list[dict]) -> list[dict]:
    """Convert OpenAI tool schemas to Anthropic format."""
    result = []
    for t in tools:
        if t.get("type") != "function":
            continue
        fn = t["function"]
        result.append(
            {
                "name": fn["name"],
                "description": fn.get("description", ""),
                "input_schema": fn.get(
                    "parameters", {"type": "object", "properties": {}}
                ),
            }
        )
    return result


def strip_invalidated_thinking(messages: list[dict]) -> list[dict]:
    """Remove Anthropic thinking after a history rewrite changes its prefix."""
    result: list[dict] = []
    for message in messages:
        state = message.get("_provider_state", {})
        if message.get("role") == "assistant" and state.get("provider") == "anthropic":
            blocks = state["data"]["content"]
            kept_blocks = [
                block
                for block in blocks
                if block["type"] not in ("thinking", "redacted_thinking")
            ]
            if len(kept_blocks) != len(blocks):
                if not kept_blocks:
                    # A thinking-only message has nothing left for the API to replay.
                    continue
                state = {**state, "data": {**state["data"], "content": kept_blocks}}
                message = {**message, "_provider_state": state}
        result.append(message)
    return result


def _openai_messages_to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    """Convert OpenAI-style messages to ``(system_text, anthropic_messages)``.

    Extracts system messages into a single string.  Converts tool_calls
    assistant messages and tool result messages to Anthropic content blocks.
    Consecutive tool result messages are merged into a single user message.
    """
    system_parts: list[str] = []
    result: list[dict] = []

    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content") or ""

        if role == "system":
            if isinstance(content, str):
                system_parts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        system_parts.append(block["text"])
            continue

        if role == "user":
            result.append({"role": "user", "content": content})

        elif role == "assistant":
            state = msg.get("_provider_state", {})
            if state.get("provider") == "anthropic":
                # Replay native blocks in their original order, including signed
                # and redacted thinking. Never reconstruct signed content.
                result.append(
                    {"role": "assistant", "content": state["data"]["content"]}
                )
                continue
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                blocks: list[dict] = []
                if content:
                    blocks.append({"type": "text", "text": content})
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    try:
                        args = json.loads(fn.get("arguments", "{}"))
                    except json.JSONDecodeError:
                        args = {}
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc["id"],
                            "name": fn["name"],
                            "input": args,
                        }
                    )
                result.append({"role": "assistant", "content": blocks})
            else:
                result.append({"role": "assistant", "content": content})

        elif role == "tool":
            tool_result_block = {
                "type": "tool_result",
                "tool_use_id": msg["tool_call_id"],
                "content": content,
            }
            # Group consecutive tool results into a single user message.
            if (
                result
                and result[-1]["role"] == "user"
                and isinstance(result[-1]["content"], list)
            ):
                result[-1]["content"].append(tool_result_block)
            else:
                result.append({"role": "user", "content": [tool_result_block]})

    return "\n\n".join(system_parts), result


def _normalize_model(model: str) -> str:
    """Strip the ``anthropic/`` provider prefix if present."""
    if model.startswith("anthropic/"):
        return model[len("anthropic/") :]
    return model


class AnthropicProvider:
    """Streaming provider backed by the native Anthropic SDK.

    Translates OpenAI-style message dicts to Anthropic wire format and
    normalises the stream back to :data:`~make_agent.provider.base.StreamChunk`
    objects.
    """

    def __init__(self) -> None:
        self._client = anthropic.AsyncAnthropic()

    async def astream(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict],
        max_tokens: int,
        use_prompt_cache: bool = False,
        reasoning_effort: str = "auto",
    ) -> AsyncIterator[StreamChunk]:
        system_text, anthropic_messages = _openai_messages_to_anthropic(messages)

        system_content: str | list[dict]
        if use_prompt_cache and system_text:
            system_content = [
                {
                    "type": "text",
                    "text": system_text,
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        else:
            system_content = system_text

        anthropic_tools = _openai_tools_to_anthropic(tools)

        kwargs: dict[str, Any] = dict(
            model=_normalize_model(model),
            max_tokens=max_tokens,
            messages=anthropic_messages,
            stream=True,
        )
        if system_content:
            kwargs["system"] = system_content
        if anthropic_tools:
            kwargs["tools"] = anthropic_tools

        passthrough = reasoning_effort not in ("", DEFAULT_REASONING_EFFORT) and (
            uses_effort_passthrough(model, "anthropic", str(self._client.base_url))
        )
        kwargs.update(
            reasoning_kwargs(
                model, "anthropic", reasoning_effort, passthrough=passthrough
            )
        )

        blocks: dict[int, dict] = {}
        tool_json: dict[int, str] = {}
        blank_prefix: dict[int, str] = {}
        stream = None
        try:
            stream = await self._create_with_retry(kwargs)
            async for event in stream:
                if event.type == "message_start":
                    usage = event.message.usage
                    yield UsageDelta(input_tokens=usage.input_tokens, output_tokens=0)
                elif event.type == "content_block_start":
                    block = event.content_block
                    blocks[event.index] = block.model_dump(exclude_none=True)
                    if block.type == "tool_use":
                        # Streamed JSON deltas are authoritative; the initial
                        # input is emitted as a fallback only if the stream
                        # ends without arguments (see fixup below).
                        yield ToolCallStart(
                            index=event.index, id=block.id, name=block.name
                        )
                    elif block.type == "text" and block.text:
                        yield TextDelta(text=block.text)
                elif event.type == "content_block_delta":
                    delta = event.delta
                    block = blocks[event.index]
                    if delta.type == "text_delta":
                        block["text"] += delta.text
                        yield TextDelta(text=delta.text)
                    elif delta.type == "thinking_delta":
                        block["thinking"] += delta.thinking
                    elif delta.type == "signature_delta":
                        block["signature"] = (
                            block.get("signature", "") + delta.signature
                        )
                    elif delta.type == "input_json_delta":
                        tool_json[event.index] = (
                            tool_json.get(event.index, "") + delta.partial_json
                        )
                        if tool_json[event.index].strip():
                            held = blank_prefix.pop(event.index, "")
                            if held:
                                # Real arguments arrived: forward the withheld
                                # blank prefix unchanged so the loop sees
                                # exactly what the wire sent.
                                yield ToolCallDelta(index=event.index, args_delta=held)
                            yield ToolCallDelta(
                                index=event.index, args_delta=delta.partial_json
                            )
                        else:
                            # Leading blank fragments (including non-JSON
                            # whitespace like NBSP) are withheld until the
                            # argument source is known: discarded if the whole
                            # stream stays blank (the initial input from
                            # content_block_start is the fallback), forwarded
                            # unchanged once real content arrives.
                            blank_prefix[event.index] = (
                                blank_prefix.get(event.index, "") + delta.partial_json
                            )
                elif event.type == "message_delta":
                    yield UsageDelta(
                        input_tokens=0, output_tokens=event.usage.output_tokens
                    )
                    stop_reason = event.delta.stop_reason
                    if stop_reason == "model_context_window_exceeded":
                        yield ContextExceededChunk()
                        return
                    if stop_reason:
                        yield StreamEnd(reason=stop_reason)
                        if stop_reason == "max_tokens":
                            return
            for index in sorted(blocks):
                block = blocks[index]
                arguments = tool_json.get(index, "")
                if arguments.strip():
                    try:
                        # Streamed JSON is authoritative when present; the
                        # initial input is never concatenated with it. Any
                        # block type that streams input JSON (client tool_use
                        # and server_tool_use) keeps the parsed input for
                        # replay.
                        block["input"] = json.loads(arguments)
                    except json.JSONDecodeError:
                        # Raw deltas still reach the loop, which rejects
                        # malformed arguments without executing the tool. Keep
                        # native history replayable so the model can receive
                        # that error and retry.
                        block["input"] = {}
                elif block.get("type") == "tool_use" and block.get("input"):
                    # No deltas, or the whole stream was blank (withheld and
                    # discarded above): fall back to the input captured at
                    # content_block_start, but only for client tool calls —
                    # server tool blocks never execute locally. Empty input
                    # stays empty so no-argument tools keep sending only a
                    # ToolCallStart and the loop normalizes blank accumulated
                    # arguments to "{}".
                    yield ToolCallDelta(
                        index=index, args_delta=json.dumps(block["input"])
                    )
            if blocks:
                yield AssistantState(
                    provider="anthropic",
                    data={"content": [blocks[index] for index in sorted(blocks)]},
                )
        except Exception as e:
            if is_context_exceeded(e):
                yield ContextExceededChunk()
            elif passthrough and getattr(e, "status_code", None) in (400, 422):
                raise CustomEndpointEffortError(model, reasoning_effort, e) from e
            else:
                raise
        finally:
            if stream is not None:
                await stream.close()

    async def _create_with_retry(self, kwargs: dict[str, Any]) -> Any:
        """Call ``client.messages.create`` with rate-limit retry logic."""
        for attempt in range(MAX_RETRIES + 1):
            try:
                return await self._client.messages.create(**kwargs)
            except anthropic.RateLimitError as e:
                if attempt == MAX_RETRIES:
                    raise
                wait = _parse_retry_after(e) or min(2**attempt, BACKOFF_CAP)
                print(
                    f"Rate limited, retrying in {wait:.0f}s"
                    f" (attempt {attempt + 1}/{MAX_RETRIES})...",
                    flush=True,
                )
                await asyncio.sleep(wait)
