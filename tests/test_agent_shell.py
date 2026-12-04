"""Shell event-handling regressions."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from make_agent.agent_core import (
    HistoryCompacted,
    ManagerError,
    StatusChanged,
    TokenEmitted,
    TurnCancelled,
    TurnStarted,
)
from make_agent.agent_shell.shell import AgentStatus, MakeAgentShell


def _make_shell() -> MakeAgentShell:
    return MakeAgentShell(
        agent_manager=MagicMock(),
        session_id="sid",
        model="claude-sonnet-4-5",
        memory=None,
    )


@pytest.mark.asyncio
async def test_compact_event_keeps_shell_streaming_when_turn_active():
    shell = _make_shell()
    turn = shell._state.new_turn("hello")
    shell._state.status = AgentStatus.IDLE
    seen_statuses: list[AgentStatus] = []
    shell._refresh = lambda: seen_statuses.append(shell._state.status)

    await shell._event_queue.put(
        HistoryCompacted(turn_id="t1", attempt=1, messages_dropped=2)
    )
    await shell._event_queue.put(TurnCancelled(turn_id="t1"))
    await shell._consume_turn_events(turn, "t1")

    assert AgentStatus.STREAMING in seen_statuses


@pytest.mark.asyncio
async def test_turn_started_restores_streaming_if_status_went_idle():
    shell = _make_shell()
    turn = shell._state.new_turn("hello")
    shell._state.status = AgentStatus.IDLE
    seen_statuses: list[AgentStatus] = []
    shell._refresh = lambda: seen_statuses.append(shell._state.status)

    await shell._event_queue.put(TurnStarted(turn_id="t1"))
    await shell._event_queue.put(TurnCancelled(turn_id="t1"))
    await shell._consume_turn_events(turn, "t1")

    assert AgentStatus.STREAMING in seen_statuses


@pytest.mark.asyncio
async def test_busy_status_event_restores_streaming_if_status_went_idle():
    shell = _make_shell()
    turn = shell._state.new_turn("hello")
    shell._state.status = AgentStatus.IDLE
    seen_statuses: list[AgentStatus] = []
    shell._refresh = lambda: seen_statuses.append(shell._state.status)

    await shell._event_queue.put(StatusChanged(is_busy=True))
    await shell._event_queue.put(TurnCancelled(turn_id="t1"))
    await shell._consume_turn_events(turn, "t1")

    assert AgentStatus.STREAMING in seen_statuses


@pytest.mark.asyncio
async def test_output_limit_keeps_streamed_text_and_attributes_recorded_usage():
    shell = _make_shell()
    shell._agent_manager.get_token_stats.return_value = {"total_tokens": 25}
    shell._state.total_tokens = 10
    turn = shell._state.new_turn("hello")
    message = "Model response was truncated at --max-tokens."

    await shell._event_queue.put(TokenEmitted(turn_id="t1", text="Partial reply."))
    await shell._event_queue.put(ManagerError(turn_id="t1", message=message))
    await shell._consume_turn_events(turn, "t1")

    assert turn.state == "failed"
    assert turn.response_lines == ["Partial reply."]
    assert turn.tokens == 15
    assert shell._state.total_tokens == 25
    assert shell._state.current_alert.message == message
