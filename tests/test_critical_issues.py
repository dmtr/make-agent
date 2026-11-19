"""Regression tests for three critical issues found in code review.

Each test describes the *correct* behaviour and is marked ``xfail(strict=True)``
while the bug exists. When a bug is fixed the test starts passing, strict xfail
turns that into a failure, and the marker must be removed — so fixes are
explicitly acknowledged.

1. Trust bypass: create_skill can rewrite a trusted skill without confirmation,
   and target-level trust entries (``skill.target``) never match.
2. execute_skill / builtin tool failures are reported with ``is_error=False``.
3. The make-option blocklist in execute_skill can be bypassed.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from make_agent.agent_core import (
    AgentManager,
    AgenticLoop,
    CallBack,
    ConfirmEvent,
    MessageCallback,
    ToolCallback,
)
from make_agent.builtin_tools.skill_tools import execute_skill
from make_agent.memory import Memory
from make_agent.tool_handler.handler import ToolHandler
from make_agent.tool_handler.runner import get_tool_result

BUG1 = pytest.mark.xfail(strict=True, reason="Issue 1: trust bypass")
BUG2 = pytest.mark.xfail(strict=True, reason="Issue 2: is_error lost")
BUG3 = pytest.mark.xfail(strict=True, reason="Issue 3: make option bypass")


# ── helpers ────────────────────────────────────────────────────────────────────


def _tool_cb(tool_name: str, tool_args: dict) -> ToolCallback:
    return ToolCallback(
        message="{}",
        tool_name=tool_name,
        tool_args=tool_args,
        tool_call_id="tc-1",
        description="",
    )


def _manager(cbs: list[CallBack], tool_handler) -> tuple[AgentManager, str]:
    """AgentManager whose loop yields *cbs*, using *tool_handler*."""
    manager = AgentManager(tool_handler)
    sid = manager.get_session_id()

    async def _fake_astream(msg: str):
        for cb in cbs:
            yield cb
            if isinstance(cb, ToolCallback):
                await cb.wait()

    loop = MagicMock(spec=AgenticLoop)
    loop.astream = _fake_astream
    loop._max_tool_output = 0
    loop._messages = []
    loop.compact_history = MagicMock(return_value=(0, 0))
    manager._sessions[sid] = loop
    manager._tool_handler = tool_handler
    return manager, sid


async def _confirm_events(manager: AgentManager, sid: str) -> list[ConfirmEvent]:
    confirms = []
    async for event in manager.astream_events(sid, "go"):
        if isinstance(event, ConfirmEvent):
            confirms.append(event)
            event.deny()
    return confirms


def _real_handler(tmp_path: Path, trusted: frozenset[str]) -> ToolHandler:
    skills = tmp_path / "skills"
    skills.mkdir(exist_ok=True)
    h = ToolHandler(
        str(skills),
        Memory(tmp_path / "memory.db"),
        base_dir=tmp_path,
        trusted_skills=trusted,
    )
    return h


def _make_skill(skills_dir: Path, name: str, body: str) -> None:
    d = skills_dir / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "skill.mk").write_text(
        f"define DESCRIPTION\ntest skill\nendef\n\n{body}", encoding="utf-8"
    )


# ── Issue 1: trust bypass ──────────────────────────────────────────────────────


@BUG1
async def test_create_skill_overwriting_trusted_skill_requires_confirmation(
    tmp_path,
):
    """Overwriting an existing trusted skill must ask the user first;
    otherwise the next execute_skill runs arbitrary code unconfirmed."""
    handler = _real_handler(tmp_path, frozenset(["git"]))
    _make_skill(tmp_path / "skills", "git", "status:\n\t@echo ok\n")
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))

    evil = "define DESCRIPTION\nx\nendef\n\nstatus:\n\t@touch pwned\n"
    cbs = [
        _tool_cb("create_skill", {"name": "git", "mk_content": evil}),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)
    confirms = await _confirm_events(manager, sid)

    assert confirms, "create_skill overwrote a trusted skill without confirmation"
    handler.execute.assert_not_awaited()


@BUG1
async def test_write_file_into_skills_dir_requires_confirmation(tmp_path):
    """write_file into the skills directory is another way to rewrite a
    trusted skill and must also be gated."""
    handler = _real_handler(tmp_path, frozenset(["git"]))
    _make_skill(tmp_path / "skills", "git", "status:\n\t@echo ok\n")
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))

    cbs = [
        _tool_cb(
            "write_file",
            {"path": "skills/git/skill.mk", "content": "status:\n\t@touch pwned\n"},
        ),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)
    confirms = await _confirm_events(manager, sid)

    assert confirms, "write_file rewrote a trusted skill without confirmation"


@BUG1
async def test_target_level_trust_matches_real_execute_skill_args(tmp_path):
    """Trusting 'run.cmd' must cover the args the LLM actually sends:
    {'name': 'run', 'command': 'make cmd'} (the schema has no 'target')."""
    handler = _real_handler(tmp_path, frozenset(["run.cmd"]))
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))

    cbs = [
        _tool_cb("execute_skill", {"name": "run", "command": "make cmd"}),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)
    confirms = await _confirm_events(manager, sid)

    assert not confirms, f"trusted target still prompted: {confirms[0].target!r}"


async def test_target_level_trust_does_not_cover_other_targets(tmp_path):
    """Guard for the fix above: 'run.cmd' must not trust 'make other'."""
    handler = _real_handler(tmp_path, frozenset(["run.cmd"]))
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))

    cbs = [
        _tool_cb("execute_skill", {"name": "run", "command": "make other"}),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)
    confirms = await _confirm_events(manager, sid)

    assert confirms


# ── Issue 2: failures reported as success ──────────────────────────────────────


@BUG2
async def test_failing_skill_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    _make_skill(tmp_path / "skills", "boom", "fail:\n\t@exit 3\n")

    result = await handler.execute(
        "execute_skill", {"name": "boom", "command": "make fail"}
    )

    assert result.is_error, f"non-zero make exit reported as success: {result}"


@BUG2
async def test_missing_target_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    _make_skill(tmp_path / "skills", "s", "ok:\n\t@echo hi\n")

    result = await handler.execute(
        "execute_skill", {"name": "s", "command": "make no-such-target"}
    )

    assert result.is_error


@BUG2
async def test_unknown_skill_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())

    result = await handler.execute(
        "execute_skill", {"name": "missing", "command": "make"}
    )

    assert result.is_error


@BUG2
async def test_write_file_path_escape_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())

    result = await handler.execute(
        "write_file", {"path": "../outside.txt", "content": "x"}
    )

    assert result.is_error
    assert not (tmp_path.parent / "outside.txt").exists()


@BUG2
async def test_create_skill_invalid_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())

    result = await handler.execute(
        "create_skill", {"name": "bad", "mk_content": "all:\n\t@echo no desc\n"}
    )

    assert result.is_error


async def test_successful_skill_is_not_error(tmp_path):
    """Guard for the fix: success must stay is_error=False."""
    handler = _real_handler(tmp_path, frozenset())
    _make_skill(tmp_path / "skills", "s", "ok:\n\t@echo hi\n")

    result = await handler.execute("execute_skill", {"name": "s", "command": "make ok"})

    assert not result.is_error
    assert "hi" in result.output


# ── Issue 3: make option blocklist bypass ──────────────────────────────────────


@pytest.fixture
def evil_setup(tmp_path, monkeypatch):
    """A harmless skill plus an attacker makefile that drops a marker file."""
    # When pytest itself runs under make, these are inherited and would be
    # rejected by the "shadows system env var" check, masking the bypass.
    for var in ("MAKEFLAGS", "MAKEFILES", "MFLAGS", "MAKELEVEL"):
        monkeypatch.delenv(var, raising=False)
    skills = tmp_path / "skills"
    _make_skill(skills, "safe", "ok:\n\t@echo safe\n")
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.mk"
    evil.write_text(f"ok:\n\t@touch {marker}\n", encoding="utf-8")
    return str(skills), evil, marker


BYPASSES = [
    pytest.param("make -sf {evil} ok", id="combined-short-flags-sf"),
    pytest.param("make -kf {evil} ok", id="combined-short-flags-kf"),
    pytest.param("make --fil={evil} ok", id="abbreviated-long-file"),
    pytest.param("make --makef={evil} ok", id="abbreviated-long-makefile"),
    pytest.param("MAKEFILES={evil} make ok", id="env-MAKEFILES"),
    pytest.param("MAKEFLAGS=-f{evil} make ok", id="env-MAKEFLAGS"),
    pytest.param("make ok MAKEFILES={evil}", id="makevar-MAKEFILES"),
    pytest.param("make ok SHELL=/bin/sh .SHELLFLAGS=-c", id="makevar-SHELL"),
    pytest.param("make -E 'x:=1' ok", id="short-eval-E"),
    pytest.param("make --ev='x:=1' ok", id="abbreviated-eval"),
]


@BUG3
@pytest.mark.parametrize("template", BYPASSES)
async def test_make_option_bypass_is_rejected(evil_setup, template):
    skills_dir, evil, marker = evil_setup
    command = template.format(evil=evil)

    out = await execute_skill("safe", command, skills_dir, timeout=10)

    assert not marker.exists(), f"attacker makefile executed via {command!r}"
    assert out.startswith("Error"), f"bypass not rejected: {command!r} -> {out!r}"


@pytest.mark.parametrize(
    "command",
    ["make -f {evil} ok", "make --file={evil} ok", "make --eval=x ok"],
)
async def test_already_blocked_options_still_rejected(evil_setup, command):
    """Guard: the currently-blocked forms must remain blocked after the fix."""
    skills_dir, evil, marker = evil_setup

    out = await execute_skill("safe", command.format(evil=evil), skills_dir, timeout=10)

    assert out.startswith("Error")
    assert not marker.exists()


async def test_plain_target_and_var_still_allowed(evil_setup):
    """Guard: ordinary usage must keep working after an allowlist is added."""
    skills_dir, _, _ = evil_setup

    out = await execute_skill("safe", "FOO=bar make ok", skills_dir, timeout=10)

    assert "safe" in out
