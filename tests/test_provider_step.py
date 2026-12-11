"""Tests for the shared one-step reader (make_agent.provider.step)."""

from __future__ import annotations

import asyncio

import pytest
from make_agent.agent_core import AgentConfig, AgenticLoop
from make_agent.memory import Memory
from make_agent.provider import (
    AssistantState,
    ContextExceededChunk,
    StreamEnd,
    TextDelta,
    ToolCallDelta,
    ToolCallStart,
    UsageDelta,
)
from make_agent.provider.step import StepToolCall, read_step
from make_agent.tool_handler import ToolHandler


class ScriptedProvider:
    """Yields canned chunk sequences and records what the reader consumes."""

    def __init__(self, *sequences: list) -> None:
        self._sequences = list(sequences)
        self._calls = 0
        self.consumed_chunks: list = []
        self.calls: list[dict] = []

    async def astream(self, model, messages, tools, max_tokens, **kwargs):
        self._calls += 1
        self.calls.append(
            {
                "model": model,
                "messages": messages,
                "tools": tools,
                "max_tokens": max_tokens,
                "kwargs": kwargs,
            }
        )
        for chunk in self._sequences[(self._calls - 1) % len(self._sequences)]:
            self.consumed_chunks.append(chunk)
            yield chunk


class TestReadStepProse:
    def _chunks(self):
        return [
            TextDelta(text="Hello"),
            TextDelta(text=" world"),
            StreamEnd(reason="end_turn"),
        ]

    async def test_prose_content_and_token_streaming(self):
        tokens: list[str] = []
        provider = ScriptedProvider(self._chunks())
        result = await read_step(
            provider,
            "claude-3-5-haiku-20241022",
            [{"role": "user", "content": "hi"}],
            [],
            1024,
            on_token=tokens.append,
        )
        assert result.content == "Hello world"
        assert result.tool_calls == []
        assert result.stop_reason == "end_turn"
        assert result.output_limited is False
        assert result.context_exceeded is False
        assert result.provider_state is None
        assert tokens == ["Hello", " world"]

    async def test_prose_without_token_callback(self):
        provider = ScriptedProvider(self._chunks())
        result = await read_step(provider, "claude-3-5-haiku-20241022", [], [], 1024)
        assert result.content == "Hello world"


class TestReadStepToolCalls:
    async def test_fragmented_arguments_assembled_byte_for_byte(self):
        raw = '{"target": "build", "args": {"jobs": 2}}'
        pieces = [
            '{"target": ',
            '"build", "arg',
            's": {"jobs": 2}}',
        ]
        provider = ScriptedProvider(
            [
                TextDelta(text="Running build."),
                ToolCallStart(index=0, id="tc_1", name="make"),
                *[ToolCallDelta(index=0, args_delta=p) for p in pieces],
                StreamEnd(reason="tool_use"),
            ]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.content == "Running build."
        assert len(result.tool_calls) == 1
        tc = result.tool_calls[0]
        assert isinstance(tc, StepToolCall)
        assert tc.id == "tc_1"
        assert tc.name == "make"
        assert tc.arguments == raw, "arguments must be the raw string, byte-for-byte"

    async def test_multiple_calls_ordered_by_index(self):
        provider = ScriptedProvider(
            [
                ToolCallStart(index=2, id="c2", name="tool_c"),
                ToolCallStart(index=0, id="c0", name="tool_a"),
                ToolCallDelta(index=2, args_delta='{"x": 2}'),
                ToolCallStart(index=1, id="c1", name="tool_b"),
                ToolCallDelta(index=0, args_delta='{"x": 0}'),
                ToolCallDelta(index=1, args_delta='{"x": 1}'),
                StreamEnd(reason="tool_use"),
            ]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert [(tc.id, tc.name, tc.arguments) for tc in result.tool_calls] == [
            ("c0", "tool_a", '{"x": 0}'),
            ("c1", "tool_b", '{"x": 1}'),
            ("c2", "tool_c", '{"x": 2}'),
        ]

    async def test_empty_arguments_preserved_not_normalized(self):
        provider = ScriptedProvider(
            [
                ToolCallStart(index=0, id="tc_1", name="list"),
                StreamEnd(reason="tool_use"),
            ]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.tool_calls == [StepToolCall(id="tc_1", name="list", arguments="")]

    async def test_whitespace_arguments_preserved(self):
        provider = ScriptedProvider(
            [
                ToolCallStart(index=0, id="tc_1", name="list"),
                ToolCallDelta(index=0, args_delta="   "),
                StreamEnd(reason="tool_use"),
            ]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.tool_calls[0].arguments == "   "

    async def test_delta_before_start_flags_malformed_stream(self):
        provider = ScriptedProvider(
            [
                ToolCallDelta(index=7, args_delta='{"orphan": true}'),
                ToolCallStart(index=0, id="tc_1", name="list"),
                StreamEnd(reason="tool_use"),
            ]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0].arguments == ""
        assert result.stream_error is not None

    @pytest.mark.parametrize("same_index,same_id", [(True, False), (False, True)])
    async def test_conflicting_starts_are_flagged_and_all_proposals_kept(
        self,
        same_index,
        same_id,
    ):
        second_index = 0 if same_index else 1
        second_id = "first" if same_id else "second"
        provider = ScriptedProvider(
            [
                ToolCallStart(0, "first", "add"),
                ToolCallDelta(0, '{"content":"one"}'),
                ToolCallStart(second_index, second_id, "add"),
                ToolCallDelta(second_index, '{"content":"two"}'),
                StreamEnd("tool_use"),
            ]
        )
        result = await read_step(provider, "fake", [], [], 100)
        assert result.stream_error is not None
        assert len(result.tool_calls) == 2
        assert [call.arguments for call in result.tool_calls] == [
            '{"content":"one"}',
            '{"content":"two"}',
        ]


class TestReadStepUsageStateLimits:
    async def test_usage_deltas_are_summed(self):
        provider = ScriptedProvider(
            [
                TextDelta(text="hi"),
                UsageDelta(input_tokens=10, output_tokens=0),
                UsageDelta(input_tokens=0, output_tokens=5),
                StreamEnd(reason="end_turn"),
            ]
        )
        result = await read_step(provider, "claude-3-5-haiku-20241022", [], [], 512)
        assert result.input_tokens == 10
        assert result.output_tokens == 5

    async def test_provider_state_captured_last_wins(self):
        provider = ScriptedProvider(
            [
                AssistantState(provider="anthropic", data={"first": 1}),
                TextDelta(text="hi"),
                AssistantState(provider="anthropic", data={"second": 2}),
                StreamEnd(reason="end_turn"),
            ]
        )
        result = await read_step(provider, "claude-3-5-haiku-20241022", [], [], 512)
        assert result.provider_state == {"provider": "anthropic", "data": {"second": 2}}

    @pytest.mark.parametrize("reason", ["length", "max_tokens"])
    async def test_output_limit_flags(self, reason):
        provider = ScriptedProvider([TextDelta(text="trunc"), StreamEnd(reason=reason)])
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.stop_reason == reason
        assert result.output_limited is True

    async def test_normal_stop_is_not_output_limited(self):
        provider = ScriptedProvider(
            [TextDelta(text="done"), StreamEnd(reason="end_turn")]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.stop_reason == "end_turn"
        assert result.output_limited is False

    async def test_conflicting_stop_reasons_flag_malformed_stream(self):
        provider = ScriptedProvider(
            [
                StreamEnd("content_filter"),
                StreamEnd("tool_use"),
            ]
        )
        result = await read_step(provider, "fake", [], [], 100)
        assert result.stream_error == "Conflicting stop reasons in provider stream"

    async def test_no_stream_end_leaves_reason_unset(self):
        provider = ScriptedProvider([TextDelta(text="done")])
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.stop_reason is None
        assert result.output_limited is False

    async def test_context_exceeded_stops_consuming_early(self):
        provider = ScriptedProvider(
            [
                TextDelta(text="partial "),
                TextDelta(text="reply"),
                ContextExceededChunk(),
                TextDelta(text="never"),
                StreamEnd(reason="end_turn"),
            ]
        )
        result = await read_step(provider, "gpt-4o", [], [], 512)
        assert result.context_exceeded is True
        assert result.content == "partial reply"
        assert result.stop_reason is None
        # The reader must not pull chunks after ContextExceededChunk.
        assert len(provider.consumed_chunks) == 3


class TestReadStepRequestPassthrough:
    async def test_request_parameters_forwarded_unchanged(self):
        provider = ScriptedProvider([StreamEnd(reason="end_turn")])
        messages = [{"role": "user", "content": "hi"}]
        tools = [{"type": "function", "function": {"name": "t"}}]
        await read_step(
            provider,
            "anthropic/claude-3-5-haiku-20241022",
            messages,
            tools,
            777,
            use_prompt_cache=True,
            reasoning_effort="high",
        )
        call = provider.calls[0]
        assert call["model"] == "anthropic/claude-3-5-haiku-20241022"
        assert call["messages"] == messages
        assert call["tools"] == tools
        assert call["max_tokens"] == 777
        assert call["kwargs"] == {
            "use_prompt_cache": True,
            "reasoning_effort": "high",
        }
        # read_step must not mutate or retain history.
        assert messages == [{"role": "user", "content": "hi"}]


class GatedProvider:
    """Waits for the consumer to observe the first token before finishing.

    If the loop buffered the response instead of streaming it live, this
    deadlocks and the test times out.
    """

    def __init__(self) -> None:
        self.token_seen = asyncio.Event()

    async def astream(self, model, messages, tools, max_tokens, **kwargs):
        yield TextDelta(text="hello ")
        await self.token_seen.wait()
        yield TextDelta(text="world")
        yield StreamEnd(reason="end_turn")


def _make_agent(tmp_path, provider):
    memory = Memory(tmp_path / "memory.db")
    tool_handler = ToolHandler(str(tmp_path), memory, base_dir=tmp_path)
    agent = AgenticLoop(
        AgentConfig(
            system_prompt="You are a helper.",
            model="claude-3-5-haiku-20241022",
            skills_dir=str(tmp_path),
            provider=provider,
        ),
        tool_handler,
    )
    return agent


class TestLoopUsesReadStep:
    async def test_tokens_stream_live_while_provider_runs(self, tmp_path):
        provider = GatedProvider()
        agent = _make_agent(tmp_path, provider)

        async def consume():
            events = []
            async for cb in agent.astream("say hi"):
                events.append(cb)
                if type(cb).__name__ == "TokenCallback":
                    provider.token_seen.set()
            return events

        events = await asyncio.wait_for(consume(), timeout=5.0)
        message_cbs = [cb for cb in events if type(cb).__name__ == "MessageCallback"]
        assert len(message_cbs) == 1
        assert message_cbs[0].message == "hello world"

    async def test_empty_arguments_still_normalized_for_makefile(self, tmp_path):
        """Makefile semantics: the loop (not the reader) turns '' into '{}'."""
        provider = ScriptedProvider(
            [ToolCallStart(index=0, id="toolu_1", name="list_skills")],
            [TextDelta(text="done"), StreamEnd(reason="end_turn")],
        )
        agent = _make_agent(tmp_path, provider)
        agent._tool_handler._schemas.append(  # noqa: SLF001
            {
                "type": "function",
                "function": {
                    "name": "list_skills",
                    "description": "List skills.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                },
            }
        )
        agent._tool_handler._executors["list_skills"] = lambda **_: "s1"  # noqa: SLF001

        result = await agent.arun("list skills")

        assert result == "done"
        assistant_msgs = [
            m
            for m in agent.messages
            if m.get("role") == "assistant" and "tool_calls" in m
        ]
        assert assistant_msgs
        assert assistant_msgs[0]["tool_calls"][0]["function"]["arguments"] == "{}"
