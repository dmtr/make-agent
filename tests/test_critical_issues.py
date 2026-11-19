"""Regression tests for three critical issues found in code review.

Each test describes the *correct* behaviour and is marked ``xfail(strict=True)``
while the bug exists. When a bug is fixed the test starts passing, strict xfail
turns that into a failure, and the marker must be removed — so fixes are
explicitly acknowledged.

1. Trust bypass: create_skill can rewrite a trusted skill without confirmation,
   and target-level trust entries (``skill.target``) never match.
2. execute_skill / builtin tool failures are reported with ``is_error=False``.
3. execute_skill validates inputs before starting Make.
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


# ── Issue 3: Make invocation validation ───────────────────────────────────────


@pytest.fixture
def invocation_skills(tmp_path):
    skills = tmp_path / "skills"
    _make_skill(
        skills,
        "example",
        '.PHONY: print-values\nprint-values:\n\t@printf "%s\\n" "$$SKILL_INPUT" "$$SKILL_LABEL"\n',
    )
    return skills


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("make --version", "make options are not allowed"),
        ("make -sn print-values", "make options are not allowed"),
        ("make -- print-values", "make options are not allowed"),
        ("make 'invalid target'", "is not a valid make target"),
        ("MAKEFILES=placeholder make", "is reserved"),
        ("GNUMAKEFLAGS=placeholder make", "is reserved"),
        ("make print-values MAKEFLAGS=placeholder", "is reserved"),
        ("make SHELL=placeholder", "is reserved"),
        ("make .SHELLFLAGS=placeholder", "is not a valid make variable name"),
        ("make SKILL_INPUT:=placeholder", "is not a valid make variable name"),
        ("SKILL_INPUT='price $5' make", "requires a single-line literal value"),
        ("make SKILL_INPUT='price $5'", "requires a single-line literal value"),
        ("make SKILL_INPUT='two\nlines'", "requires a single-line literal value"),
        ("make SKILL_INPUT='with\0nul'", "requires a single-line literal value"),
    ],
)
async def test_invalid_make_invocation_is_rejected(
    invocation_skills, monkeypatch, command, message
):
    spawn = AsyncMock()
    monkeypatch.setattr(
        "make_agent.builtin_tools.skill_tools.asyncio.create_subprocess_exec", spawn
    )

    out = await execute_skill("example", command, str(invocation_skills))

    assert out.startswith("Error:")
    assert message in out
    spawn.assert_not_called()


async def test_make_uses_skill_file_and_cleans_inherited_controls(
    invocation_skills, monkeypatch
):
    inherited_controls = [
        "MAKEFLAGS",
        "GNUMAKEFLAGS",
        "MFLAGS",
        "MAKEFILES",
        "MAKELEVEL",
    ]
    for name in inherited_controls:
        monkeypatch.setenv(name, "placeholder")
    monkeypatch.setenv("SKILL_INHERITED", "retained")
    proc = MagicMock(returncode=0, communicate=AsyncMock(return_value=(b"ok\n", b"")))
    spawn = AsyncMock(return_value=proc)
    monkeypatch.setattr(
        "make_agent.builtin_tools.skill_tools.asyncio.create_subprocess_exec", spawn
    )

    out = await execute_skill("example", "make print-values", str(invocation_skills))

    assert out == "ok"
    assert spawn.call_args.args == (
        "make",
        "--no-print-directory",
        "-f",
        str(invocation_skills / "example" / "skill.mk"),
        "--",
        "print-values",
    )
    assert all(name not in spawn.call_args.kwargs["env"] for name in inherited_controls)
    assert spawn.call_args.kwargs["env"]["SKILL_INHERITED"] == "retained"


async def test_make_accepts_targets_and_literal_assignments(
    invocation_skills, monkeypatch
):
    monkeypatch.delenv("SKILL_INPUT", raising=False)
    monkeypatch.delenv("SKILL_LABEL", raising=False)

    out = await execute_skill(
        "example",
        "SKILL_INPUT='a folder/file' make print-values SKILL_LABEL='name=value'",
        str(invocation_skills),
    )

    assert out == "a folder/file\nname=value"
