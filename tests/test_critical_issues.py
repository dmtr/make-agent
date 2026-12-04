"""Regression tests for critical issues found in code review.

1. Skill trust must be bound to Makefile contents and covers whole skills.
2. execute_skill / builtin tool failures must report ``is_error=True``.
3. execute_skill validates inputs before starting Make.
"""

from __future__ import annotations

import asyncio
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
    ToolStartEvent,
)
from make_agent.builtin_tools.skill_tools import execute_skill
from make_agent.memory import Memory
from make_agent.tool_handler.handler import ToolHandler
from make_agent.tool_handler.runner import get_tool_result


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


@pytest.mark.parametrize("writer", ["create_skill", "write_file", "edit_file"])
async def test_changed_trusted_skill_requires_approval_to_execute(tmp_path, writer):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "demo", "show:\n\t@echo before\n")
    handler = _real_handler(tmp_path, frozenset({"demo"}))
    run_skill = AsyncMock(return_value="before")
    handler._executors["execute_skill"] = run_skill

    skill_path = "skills/demo/skill.mk"
    original = (tmp_path / skill_path).read_text()
    updated = original.replace("before", "after")
    writes = {
        "create_skill": {"name": "demo", "mk_content": updated},
        "write_file": {"path": skill_path, "content": updated},
        "edit_file": {"path": skill_path, "old_text": "before", "new_text": "after"},
    }
    run_args = {"name": "demo", "command": "make show"}
    manager, sid = _manager(
        [
            _tool_cb("execute_skill", run_args),
            _tool_cb(writer, writes[writer]),
            _tool_cb("execute_skill", run_args),
            MessageCallback("done"),
        ],
        handler,
    )

    confirms = await _confirm_events(manager, sid)
    assert [(event.skill_name, event.target) for event in confirms] == [
        ("demo", "make show")
    ]
    assert (tmp_path / skill_path).read_text() == updated
    run_skill.assert_awaited_once_with(**run_args)


@pytest.mark.parametrize("approved_at_launch", [True, False])
async def test_skill_change_before_dispatch_requires_fresh_approval(
    tmp_path, approved_at_launch
):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "demo", "show:\n\t@echo first\n")
    handler = _real_handler(
        tmp_path, frozenset({"demo"}) if approved_at_launch else frozenset()
    )
    run_skill = AsyncMock(return_value="second")
    handler._executors["execute_skill"] = run_skill
    run_args = {"name": "demo", "command": "make show"}
    first = _tool_cb("execute_skill", run_args)
    second = _tool_cb("execute_skill", run_args)
    manager, sid = _manager([first, second, MessageCallback("done")], handler)
    changed = False

    async for event in manager.astream_events(sid, "go"):
        can_change = (
            isinstance(event, ToolStartEvent)
            if approved_at_launch
            else isinstance(event, ConfirmEvent)
        )
        if can_change and not changed:
            _make_skill(skills_dir, "demo", "show:\n\t@echo second\n")
            changed = True
        if isinstance(event, ConfirmEvent):
            event.allow()

    assert first.is_error
    assert "fresh approval" in first.output
    assert second.output == "second"
    run_skill.assert_awaited_once_with(**run_args)


async def test_concurrent_tool_write_waits_for_running_skill(tmp_path):
    skills_dir = tmp_path / "skills"
    _make_skill(skills_dir, "demo", "show:\n\t@echo first\n")
    skill_file = skills_dir / "demo" / "skill.mk"
    original = skill_file.read_text()
    updated = original.replace("first", "second")
    handler = _real_handler(tmp_path, frozenset({"demo"}))
    skill_started = asyncio.Event()
    writer_started = asyncio.Event()

    async def run_skill(**_kwargs):
        skill_started.set()
        await writer_started.wait()
        assert skill_file.read_text() == original
        return "first"

    handler._executors["execute_skill"] = AsyncMock(side_effect=run_skill)
    manager, sid = _manager(
        [_tool_cb("execute_skill", {"name": "demo", "command": "make show"})], handler
    )
    other_manager, writer_sid = _manager(
        [
            _tool_cb(
                "write_file",
                {"path": "skills/demo/skill.mk", "content": updated},
            )
        ],
        handler,
    )
    manager._sessions[writer_sid] = other_manager._sessions[writer_sid]

    async def run_writer():
        await skill_started.wait()
        async for event in manager.astream_events(writer_sid, "edit the skill"):
            if isinstance(event, ToolStartEvent):
                writer_started.set()

    confirms, _ = await asyncio.wait_for(
        asyncio.gather(_confirm_events(manager, sid), run_writer()), timeout=5
    )

    assert not confirms
    assert skill_file.read_text() == updated
    assert not handler.is_skill_trusted("demo")


async def test_missing_skill_at_approval_cannot_execute(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    run_skill = AsyncMock()
    handler._executors["execute_skill"] = run_skill
    cb = _tool_cb("execute_skill", {"name": "demo", "command": "make show"})
    manager, sid = _manager([cb, MessageCallback("done")], handler)

    async for event in manager.astream_events(sid, "go"):
        if isinstance(event, ConfirmEvent):
            _make_skill(tmp_path / "skills", "demo", "show:\n\t@echo ready\n")
            event.allow()

    assert cb.is_error
    run_skill.assert_not_awaited()


async def test_dotted_entry_does_not_trust_a_target(tmp_path):
    """'run.cmd' is not target-level trust; 'make cmd' on skill 'run' prompts."""
    _make_skill(tmp_path / "skills", "run", "cmd:\n\t@echo cmd\n")
    handler = _real_handler(tmp_path, frozenset(["run.cmd"]))
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))
    cbs = [
        _tool_cb("execute_skill", {"name": "run", "command": "make cmd"}),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)

    confirms = await _confirm_events(manager, sid)
    assert [(event.skill_name, event.target) for event in confirms] == [
        ("run", "make cmd")
    ]
    handler.execute.assert_not_awaited()


@pytest.mark.parametrize("command", ["make", "make cmd", "make other VALUE=x"])
async def test_trusted_skill_covers_every_invocation(tmp_path, command, monkeypatch):
    monkeypatch.delenv("VALUE", raising=False)
    _make_skill(
        tmp_path / "skills", "run", "cmd:\n\t@echo cmd\nother:\n\t@echo other\n"
    )
    handler = _real_handler(tmp_path, frozenset(["run"]))
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))
    cbs = [
        _tool_cb("execute_skill", {"name": "run", "command": command}),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)

    assert not await _confirm_events(manager, sid)
    handler.execute.assert_awaited_once()


async def test_confirmation_shows_executed_command_not_legacy_target(tmp_path):
    """An extra legacy 'target' arg must not mask the command that will run."""
    _make_skill(tmp_path / "skills", "run", "other:\n\t@echo other\n")
    handler = _real_handler(tmp_path, frozenset())
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))
    cbs = [
        _tool_cb(
            "execute_skill",
            {"name": "run", "target": "cmd", "command": "make other"},
        ),
        MessageCallback("done"),
    ]
    manager, sid = _manager(cbs, handler)

    confirms = await _confirm_events(manager, sid)
    assert [(event.skill_name, event.target) for event in confirms] == [
        ("run", "make other")
    ]


# ── Issue 2: failures reported as success ──────────────────────────────────────


async def test_failing_skill_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    _make_skill(
        tmp_path / "skills",
        "boom",
        "fail:\n\t@echo partial output; echo recipe failed >&2; exit 3\n",
    )

    result = await handler.execute(
        "execute_skill", {"name": "boom", "command": "make fail"}
    )

    assert result.is_error, f"non-zero make exit reported as success: {result}"
    assert "partial output" in result.output
    assert "recipe failed" in result.output


async def test_missing_target_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    _make_skill(tmp_path / "skills", "s", "ok:\n\t@echo hi\n")

    result = await handler.execute(
        "execute_skill", {"name": "s", "command": "make no-such-target"}
    )

    assert result.is_error
    assert "no-such-target" in result.output


@pytest.mark.parametrize("tool", ["execute_skill", "read_skill", "validate_skill"])
async def test_unknown_skill_reports_is_error(tmp_path, tool):
    handler = _real_handler(tmp_path, frozenset())
    arguments = {"name": "missing"}
    if tool == "execute_skill":
        arguments["command"] = "make"

    result = await handler.execute(tool, arguments)

    assert result.is_error
    assert "Skill 'missing' not found" in result.output


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("write_file", {"content": "x"}),
        ("edit_file", {"old_text": "x", "new_text": "y"}),
    ],
)
async def test_file_path_escape_reports_is_error(tmp_path, tool, arguments):
    handler = _real_handler(tmp_path, frozenset())

    result = await handler.execute(tool, {"path": "../outside.txt", **arguments})

    assert result.is_error
    assert "escapes the working directory" in result.output
    assert not (tmp_path.parent / "outside.txt").exists()


async def test_create_skill_invalid_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())

    result = await handler.execute(
        "create_skill", {"name": "bad", "mk_content": "all:\n\t@echo no desc\n"}
    )

    assert result.is_error
    assert "define DESCRIPTION" in result.output


async def test_validate_skill_invalid_reports_is_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    skill_dir = tmp_path / "skills" / "bad"
    skill_dir.mkdir()
    (skill_dir / "skill.mk").write_text("all:\n\t@echo no description\n")

    result = await handler.execute("validate_skill", {"name": "bad"})

    assert result.is_error
    assert "define DESCRIPTION" in result.output


async def test_successful_skill_with_stderr_is_not_error(tmp_path):
    handler = _real_handler(tmp_path, frozenset())
    _make_skill(
        tmp_path / "skills",
        "s",
        "ok:\n\t@echo 'Error: example text'; echo recipe warning >&2\n",
    )

    result = await handler.execute("execute_skill", {"name": "s", "command": "make ok"})

    assert not result.is_error
    assert result.output == "Error: example text\nrecipe warning"


async def test_truncating_builtin_failure_preserves_status(tmp_path):
    handler = _real_handler(tmp_path, frozenset())

    result = await handler.execute(
        "read_skill", {"name": "missing-" + "x" * 100}, max_output=60
    )

    assert result.is_error
    assert len(result.output) == 60
    assert result.output.startswith("Skill 'missing-")
    assert "omitted_chars" in result.output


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
