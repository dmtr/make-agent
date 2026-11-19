"""Recovery from an Anthropic context-limit stop in the SDK stream."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx

from make_agent.agent_core import AgentConfig, AgentManager, CompactEvent, DoneEvent
from make_agent.memory import Memory
from make_agent.tool_handler import ToolHandler
from tests.test_reasoning import (
    _anthropic_provider,
    _text_response,
    _thinking_tool_response,
)


async def test_anthropic_streamed_context_limit_compacts_and_discards_tool_call(
    tmp_path,
):
    requests = []
    responses = iter(
        [
            _text_response("Previous answer."),
            _thinking_tool_response(stop_reason="model_context_window_exceeded"),
            _text_response("Summary of previous turn."),
            _text_response("Recovered answer."),
        ]
    )

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=next(responses)
        )

    provider = _anthropic_provider(handle)
    memory = Memory(tmp_path / "memory.db")
    tools = ToolHandler(str(tmp_path), memory, base_dir=tmp_path)
    tools.execute = AsyncMock(return_value=tools.get_tool_result("ok", "", 0))
    manager = AgentManager(tools)
    session_id = manager.create_session(
        AgentConfig("System prompt.", "claude-haiku-5-5", provider=provider)
    )
    try:
        assert await manager.arun_agent(session_id, "Previous question.") == (
            "Previous answer."
        )
        events = [
            event
            async for event in manager.astream_events(session_id, "Current question.")
        ]
    finally:
        memory.close()
        await provider._client.close()

    tools.execute.assert_not_awaited()
    assert [event for event in events if isinstance(event, CompactEvent)] == [
        CompactEvent(attempt=1, messages_dropped=1)
    ]
    assert [event for event in events if isinstance(event, DoneEvent)] == [
        DoneEvent(content="Recovered answer.")
    ]

    _, interrupted, summary, retry = requests
    current_message = {"role": "user", "content": "Current question."}
    assert interrupted["messages"] == [
        {"role": "user", "content": "Previous question."},
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "Previous answer."}],
        },
        current_message,
    ]
    assert (
        "User: Previous question.\nAssistant: Previous answer."
        in (summary["messages"][0]["content"])
    )
    assert retry["system"] == (
        "System prompt.\n\nPrior conversation summary:\nTurn 1: Summary of previous turn."
    )
    assert retry["messages"] == [current_message]
