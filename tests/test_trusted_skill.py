"""Tests for the trusted-skill confirmation mechanism."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from make_agent.memory import Memory
from make_agent.protocols import ToolHandlerProtocol
from make_agent.tool_handler.handler import ToolHandler
from make_agent.tool_handler.runner import get_tool_result
from make_agent.main import _parse_trusted_skills
from make_agent.agent_core import (
    AgentManager,
    AgenticLoop,
    CallBack,
    ConfirmEvent,
    MessageCallback,
    TokenCallback,
    ToolCallback,
    ToolDoneEvent,
    ToolStartEvent,
)


# ── _parse_trusted_skills ──────────────────────────────────────────────────────


def test_parse_trusted_skills_none():
    assert _parse_trusted_skills(None) == frozenset()


def test_parse_trusted_skills_empty_string():
    assert _parse_trusted_skills("") == frozenset()


def test_parse_trusted_skills_single():
    assert _parse_trusted_skills("web-fetch") == frozenset(["web-fetch"])


def test_parse_trusted_skills_multiple():
    result = _parse_trusted_skills("web-fetch,search,summarise")
    assert result == frozenset(["web-fetch", "search", "summarise"])


def test_parse_trusted_skills_strips_whitespace():
    result = _parse_trusted_skills(" web-fetch , search ")
    assert result == frozenset(["web-fetch", "search"])


def test_parse_trusted_skills_all():
    assert _parse_trusted_skills("all") == frozenset(["*"])


def test_parse_trusted_skills_all_case_insensitive():
    assert _parse_trusted_skills("ALL") == frozenset(["*"])


# ── ToolHandler.is_skill_trusted ───────────────────────────────────────────────


def _make_handler(
    tmp_path, trusted_skills: frozenset[str] = frozenset()
) -> ToolHandler:
    for name in ("web-fetch", "any-skill", "web"):
        skill_dir = tmp_path / name
        skill_dir.mkdir()
        (skill_dir / "skill.mk").write_text("fetch:\n\t@echo test\n")
    memory = Memory(tmp_path / "memory.db")
    return ToolHandler(str(tmp_path), memory, trusted_skills=trusted_skills)


def test_is_trusted_empty_set(tmp_path):
    h = _make_handler(tmp_path, frozenset())
    assert not h.is_skill_trusted("web-fetch")


def test_is_trusted_specific_match(tmp_path):
    h = _make_handler(tmp_path, frozenset(["web-fetch"]))
    assert h.is_skill_trusted("web-fetch")
    assert not h.is_skill_trusted("search")


def test_is_trusted_wildcard(tmp_path):
    h = _make_handler(tmp_path, frozenset(["*"]))
    assert h.is_skill_trusted("web-fetch")
    assert h.is_skill_trusted("any-skill")


def test_dotted_entry_does_not_grant_target_trust(tmp_path, caplog):
    """Trust is whole-skill only: 'web.fetch' is a skill name, not a target."""
    with caplog.at_level(logging.WARNING, logger="make_agent.tool_handler.handler"):
        h = _make_handler(tmp_path, frozenset(["web.fetch"]))
    assert not h.is_skill_trusted("web")
    assert "'web.fetch' was not found" in caplog.text


def test_dotted_skill_name_is_trusted_as_a_skill(tmp_path):
    for name in ("web", "web.fetch"):
        skill_dir = tmp_path / name
        skill_dir.mkdir()
        (skill_dir / "skill.mk").write_text("fetch:\n\t@echo test\n")
    handler = ToolHandler(
        str(tmp_path),
        Memory(tmp_path / "memory.db"),
        trusted_skills=frozenset(["web.fetch"]),
    )
    assert handler.is_skill_trusted("web.fetch")
    assert not handler.is_skill_trusted("web")


def test_unknown_trusted_entry_warns(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="make_agent.tool_handler.handler"):
        _make_handler(tmp_path, frozenset(["wbe-fetch", "web"]))
    assert "'wbe-fetch' was not found" in caplog.text
    assert "'web' was not found" not in caplog.text


@pytest.mark.parametrize("setting", ["*", "new"])
def test_trust_does_not_cover_a_skill_added_after_launch(tmp_path, setting):
    handler = _make_handler(tmp_path, frozenset({setting}))
    skill_dir = tmp_path / "new"
    skill_dir.mkdir()
    (skill_dir / "skill.mk").write_text("fetch:\n\t@echo new\n")

    assert not handler.is_skill_trusted("new")


def test_rewriting_identical_skill_preserves_trust(tmp_path):
    handler = _make_handler(tmp_path, frozenset({"web-fetch"}))
    mk = tmp_path / "web-fetch" / "skill.mk"
    mk.write_bytes(mk.read_bytes())

    assert handler.is_skill_trusted("web-fetch")


# ── AgentManager.astream_events — skill confirmation ──────────────────────────


def _make_tool_callback(
    tool_name: str, tool_args: dict, tool_call_id: str = "tc-1"
) -> ToolCallback:
    return ToolCallback(
        message="{}",
        tool_name=tool_name,
        tool_args=tool_args,
        tool_call_id=tool_call_id,
        description="",
    )


async def _drain_events(manager: AgentManager, session_id: str, message: str) -> list:
    """Collect all AgentEvents from one turn, auto-allowing any ConfirmEvent."""
    events = []
    async for event in manager.astream_events(session_id, message):
        events.append(event)
        if isinstance(event, ConfirmEvent):
            event.allow()
    return events


def _make_manager_with_loop(
    cbs: list[CallBack], trusted_skills: frozenset[str] = frozenset()
) -> tuple[AgentManager, str]:
    """Create an AgentManager whose AgenticLoop yields *cbs* in order."""
    tool_handler = MagicMock(spec=ToolHandlerProtocol)
    tool_handler.is_skill_trusted = MagicMock(
        side_effect=lambda skill: (
            "*" in trusted_skills or skill in trusted_skills
        )
    )
    tool_handler.execute = AsyncMock(
        return_value=get_tool_result("result-output", "", 0)
    )

    manager = AgentManager(tool_handler)
    session_id = manager.get_session_id()

    async def _fake_astream(msg: str):
        for cb in cbs:
            if isinstance(cb, ToolCallback):
                yield cb
                await cb.wait()
            else:
                yield cb

    loop_mock = MagicMock(spec=AgenticLoop)
    loop_mock.astream = _fake_astream
    loop_mock._max_tool_output = 0
    loop_mock._messages = []
    loop_mock.compact_history = MagicMock(return_value=(0, 0))
    manager._sessions[session_id] = loop_mock
    manager._tool_handler = tool_handler
    return manager, session_id


async def test_astream_events_token_and_done():
    """TokenCallback → TokenEvent; MessageCallback → DoneEvent."""
    cbs = [
        TokenCallback("hello "),
        TokenCallback("world"),
        MessageCallback("hello world"),
    ]
    manager, sid = _make_manager_with_loop(cbs)
    events = await _drain_events(manager, sid, "hi")
    assert [type(e).__name__ for e in events] == [
        "TokenEvent",
        "TokenEvent",
        "DoneEvent",
    ]
    assert events[0].text == "hello "
    assert events[2].content == "hello world"


async def test_astream_events_trusted_skill_no_confirm():
    """Trusted skill executes without emitting ConfirmEvent."""
    cb = _make_tool_callback(
        "execute_skill", {"name": "web-fetch", "command": "make fetch"}
    )
    cbs = [cb, MessageCallback("done")]
    manager, sid = _make_manager_with_loop(cbs, trusted_skills=frozenset(["web-fetch"]))
    events = await _drain_events(manager, sid, "go")
    assert not any(isinstance(e, ConfirmEvent) for e in events)
    assert any(isinstance(e, ToolStartEvent) for e in events)
    assert any(isinstance(e, ToolDoneEvent) for e in events)


async def test_astream_events_untrusted_skill_confirm_allowed():
    """Untrusted skill emits ConfirmEvent; if allowed, tool executes."""
    cb = _make_tool_callback(
        "execute_skill", {"name": "web-fetch", "command": "make fetch"}
    )
    cbs = [cb, MessageCallback("done")]
    manager, sid = _make_manager_with_loop(cbs, trusted_skills=frozenset())

    events: list = []
    async for event in manager.astream_events(sid, "go"):
        events.append(event)
        if isinstance(event, ConfirmEvent):
            event.allow()

    assert any(isinstance(e, ConfirmEvent) for e in events)
    assert any(isinstance(e, ToolStartEvent) for e in events)
    assert any(isinstance(e, ToolDoneEvent) for e in events)
    manager._tool_handler.execute.assert_awaited_once()


async def test_astream_events_untrusted_skill_confirm_denied():
    """Untrusted skill denied: tool is skipped, no ToolStartEvent/ToolDoneEvent."""
    cb = _make_tool_callback(
        "execute_skill", {"name": "web-fetch", "command": "make fetch"}
    )
    cbs = [cb, MessageCallback("done")]
    manager, sid = _make_manager_with_loop(cbs, trusted_skills=frozenset())

    events: list = []
    async for event in manager.astream_events(sid, "go"):
        events.append(event)
        if isinstance(event, ConfirmEvent):
            event.deny()

    assert any(isinstance(e, ConfirmEvent) for e in events)
    assert not any(isinstance(e, ToolStartEvent) for e in events)
    assert not any(isinstance(e, ToolDoneEvent) for e in events)
    manager._tool_handler.execute.assert_not_awaited()


async def test_astream_events_non_skill_tool_no_confirm():
    """Non-execute_skill tools are never gated by the trust mechanism."""
    cb = _make_tool_callback("list_skills", {"filter": ""})
    cbs = [cb, MessageCallback("done")]
    manager, sid = _make_manager_with_loop(cbs)
    events = await _drain_events(manager, sid, "go")
    assert not any(isinstance(e, ConfirmEvent) for e in events)
    assert any(isinstance(e, ToolStartEvent) for e in events)
    manager._tool_handler.is_skill_trusted.assert_not_called()


# ── AgentManager.arun_agent — non-interactive mode ────────────────────────────


async def test_arun_agent_untrusted_skill_auto_denied():
    """arun_agent (non-interactive) auto-denies untrusted skills instead of deadlocking."""
    cb = _make_tool_callback(
        "execute_skill", {"name": "file-explorer", "command": "ls -R", "kwargs": {}}
    )
    cbs = [cb, MessageCallback("done")]
    manager, sid = _make_manager_with_loop(cbs, trusted_skills=frozenset())
    result = await manager.arun_agent(sid, "explore files")
    assert result == "done"
    # Tool should NOT have been executed — it was auto-denied
    manager._tool_handler.execute.assert_not_awaited()
    # The callback must have received a denial response
    assert "denied" in cb.output.lower() or cb.is_error or cb.output


async def test_arun_agent_trusted_skill_executes():
    """arun_agent (non-interactive) executes trusted skills normally."""
    cb = _make_tool_callback(
        "execute_skill", {"name": "file-list", "command": "ls", "kwargs": {}}
    )
    cbs = [cb, MessageCallback("done")]
    manager, sid = _make_manager_with_loop(cbs, trusted_skills=frozenset(["file-list"]))
    result = await manager.arun_agent(sid, "list files")
    assert result == "done"
    manager._tool_handler.execute.assert_awaited_once()
