"""Anthropic tool-input streaming edge cases and continuation-state replay."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from make_agent.agent_core import AgentConfig, AgenticLoop
from make_agent.memory import Memory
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
    ],
)
async def test_tool_input_fragments_execute_and_replay_without_losing_thinking(
    tmp_path, fragments, initial_input, expected_input
):
    await _run_tool_response(tmp_path, fragments, initial_input, expected_input)


@pytest.mark.parametrize("arguments", ["{", "not json", '{"name":'])
async def test_malformed_tool_input_returns_error_to_model_without_execution(
    tmp_path, arguments
):
    await _run_tool_response(tmp_path, [arguments], {}, None)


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
