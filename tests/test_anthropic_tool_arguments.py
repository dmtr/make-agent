"""Anthropic tool-input streaming edge cases and continuation-state replay."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from make_agent.agent_core import AgentConfig, AgenticLoop
from make_agent.memory import Memory
from make_agent.provider import AssistantState, ToolCallDelta, ToolCallStart
from make_agent.tool_handler import ToolHandler
from tests.test_reasoning import _anthropic_events, _anthropic_provider, _text_response


@pytest.mark.parametrize(
    "fragments,initial_input,expected_input",
    [
        ([], {}, {}),
        ([""], {}, {}),
        (["", ""], {}, {}),
        ([" \n"], {}, {}),
        (["", "{", "}", ""], {}, {}),
        (["", '{"name"', ': "test"}', ""], {}, {"name": "test"}),
        ([], {"name": "initial"}, {"name": "initial"}),
        ([""], {"name": "initial"}, {"name": "initial"}),
        (["", " \n"], {"name": "initial"}, {"name": "initial"}),
        # Streamed JSON is authoritative when present; the populated initial
        # input must not be concatenated with it.
        (['{"name": "streamed"}'], {"name": "initial"}, {"name": "streamed"}),
        (['{"name": ', '"streamed"}'], {"name": "initial"}, {"name": "streamed"}),
        (["", '{"name": "streamed"}', ""], {"name": "initial"}, {"name": "streamed"}),
        # Non-JSON whitespace is blank for str.strip: withheld from the loop
        # and discarded, so the initial input is the sole fallback.
        (["\u00a0"], {"name": "initial"}, {"name": "initial"}),
        # Explicit JSON null values survive identically to execution and replay.
        (['{"name": null}'], {}, {"name": None}),
    ],
)
async def test_tool_input_fragments_execute_and_replay_without_losing_thinking(
    tmp_path, fragments, initial_input, expected_input
):
    await _run_tool_response(tmp_path, fragments, initial_input, expected_input)


@pytest.mark.parametrize(
    "fragments,initial_input",
    [
        (["{"], {}),
        (["not json"], {}),
        (['{"name":'], {}),
        # A leading NBSP fragment is blank for str.strip but not for
        # json.loads; it is forwarded unchanged before real content, so the
        # streamed JSON stays malformed and execution is still blocked.
        (["\u00a0", '{"name": "streamed"}'], {"name": "initial"}),
    ],
)
async def test_malformed_tool_input_returns_error_to_model_without_execution(
    tmp_path, fragments, initial_input
):
    await _run_tool_response(tmp_path, fragments, initial_input, None)


async def test_server_tool_block_keeps_streamed_input_without_client_tool_call():
    """A server_tool_use block is replayed, never executed as a tool call.

    The SDK tracks input_json_delta for server tool blocks too; their streamed
    JSON must be parsed into the replayed AssistantState while no
    ToolCallStart is emitted for them.
    """
    response = _anthropic_events(
        [
            (
                {
                    "type": "server_tool_use",
                    "id": "servertoolu_1",
                    "name": "web_search",
                    "input": {},
                },
                [
                    {
                        "type": "input_json_delta",
                        "partial_json": '{"query": "hello"}',
                    }
                ],
            ),
            ({"type": "text", "text": ""}, [{"type": "text_delta", "text": "Done."}]),
        ],
        stop_reason="end_turn",
    )

    def handle(request):
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=response
        )

    provider = _anthropic_provider(handle)
    chunks = []
    try:
        async for chunk in provider.astream(
            "claude-haiku-5-5", [{"role": "user", "content": "Search."}], [], 32000
        ):
            chunks.append(chunk)
    finally:
        await provider._client.close()
    assert not any(isinstance(chunk, ToolCallStart) for chunk in chunks)
    state = next(chunk for chunk in chunks if isinstance(chunk, AssistantState))
    server_block = state.data["content"][0]
    assert server_block["type"] == "server_tool_use"
    assert server_block["input"] == {"query": "hello"}


async def test_nbsp_only_fragment_withheld_and_fallback_emitted_alone():
    """A blank-only argument stream never reaches the loop unchanged.

    The withheld NBSP fragment is discarded and only the initial input from
    content_block_start is emitted, so the loop's accumulated arguments parse
    cleanly. The fallback delta must precede AssistantState.
    """
    response = _anthropic_events(
        [
            (
                {
                    "type": "tool_use",
                    "id": "tc1",
                    "name": "list_skills",
                    "input": {"name": "initial"},
                },
                [{"type": "input_json_delta", "partial_json": "\u00a0"}],
            ),
        ],
        stop_reason="tool_use",
    )

    def handle(request):
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=response
        )

    provider = _anthropic_provider(handle)
    arg_deltas = []
    saw_assistant_state = False
    try:
        async for chunk in provider.astream(
            "claude-haiku-5-5", [{"role": "user", "content": "List."}], [], 32000
        ):
            if isinstance(chunk, ToolCallDelta):
                assert not saw_assistant_state
                arg_deltas.append(chunk.args_delta)
            elif isinstance(chunk, AssistantState):
                saw_assistant_state = True
    finally:
        await provider._client.close()
    accumulated = "".join(arg_deltas)
    assert accumulated == json.dumps({"name": "initial"})
    assert "\u00a0" not in accumulated


async def _run_tool_response(tmp_path, fragments, initial_input, expected_input):
    requests = []
    thinking = {
        "type": "thinking",
        "thinking": "hidden reasoning",
        "signature": "proof",
    }
    response = _anthropic_events(
        [
            (thinking, []),
            (
                {
                    "type": "tool_use",
                    "id": "tc1",
                    "name": "list_skills",
                    "input": initial_input,
                },
                [
                    {"type": "input_json_delta", "partial_json": fragment}
                    for fragment in fragments
                ],
            ),
        ],
        stop_reason="tool_use",
    )

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=response if len(requests) == 1 else _text_response(),
        )

    provider = _anthropic_provider(handle)
    memory = Memory(tmp_path / "memory.db")
    handler = ToolHandler(str(tmp_path), memory, base_dir=tmp_path)
    handler.execute = AsyncMock(return_value=handler.get_tool_result("ok", "", 0))
    loop = AgenticLoop(AgentConfig("", "claude-haiku-5-5", provider=provider), handler)
    try:
        assert await loop.arun("List the skills.") == "Done."
        assistant = next(
            message
            for message in requests[1]["messages"]
            if message["role"] == "assistant"
        )
        assert assistant["content"][0] == thinking
        tool_result = requests[1]["messages"][-1]["content"][0]
        assert tool_result["tool_use_id"] == "tc1"
        if expected_input is None:
            handler.execute.assert_not_awaited()
            assert "malformed JSON arguments" in tool_result["content"]
            assert assistant["content"][1]["input"] == {}
        else:
            handler.execute.assert_awaited_once_with(
                "list_skills", expected_input, 32000
            )
            assert assistant["content"][1]["input"] == expected_input
            assert tool_result["content"] == "ok"
    finally:
        memory.close()
        await provider._client.close()
