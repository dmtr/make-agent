"""Execution traces use mocked providers and never dispatch a real skill."""

import asyncio
import hashlib
import json
import sqlite3
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest

from make_agent.agent_core import AgentConfig, AgentManager, ConfirmEvent
from make_agent.memory import Memory
from make_agent.provider import AssistantState, ContextExceededChunk
from make_agent.tool_handler.runner import get_tool_result
from tests.test_agent import MockProvider, _text_chunks, _tool_call_chunks
from tests.test_compact import _make_tool_handler
from tests.test_trusted_skill import _make_handler

SKILL = _tool_call_chunks(
    "id",
    "execute_skill",
    json.dumps(
        {"name": "web", "command": "TOKEN=private-env make fetch KEY='private value'"}
    ),
)


def setup_turn(memory, handler, *sequences):
    manager = AgentManager(handler, trace_sink=memory)
    sid = manager.create_session(
        AgentConfig("system", "test", provider=MockProvider(*sequences))
    )
    return manager, sid


async def test_order_redaction_failure_and_restart(tmp_path):
    path = tmp_path / "memory.db"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT, message TEXT)"
        )
        db.execute("INSERT INTO messages VALUES (1,'2026','user','legacy')")
    memory = Memory(path)
    handler = _make_tool_handler()
    calls = _tool_call_chunks(
        "a", "write_file", '{"content":"private-body","password":"private-key"}'
    )
    calls += _tool_call_chunks("b", "read_file", '{"path":"private-path"}', 1)
    calls += [AssistantState("test", {"thinking": "private-state"})]
    manager, sid = setup_turn(
        memory, handler, calls, _text_chunks("private-final", 4, 2)
    )

    async def execute(name, *args):
        reader = Memory(path)
        assert reader.get_traces(session_id=sid)[-1]["kind"] == "tool_start"
        reader.close()
        return get_tool_result(
            "private-output" * 10000, "private-error", int(name == "read_file")
        )

    handler.execute = AsyncMock(side_effect=execute)
    assert await manager.arun_agent(sid, "private-prompt") == "private-final"
    rows = memory.get_traces(session_id=sid)
    assert [r["sequence"] for r in rows] == list(range(1, 9))
    assert [r["kind"] for r in rows] == [
        "turn_start",
        "tool_start",
        "tool_result",
        "tool_start",
        "tool_result",
        "usage",
        "usage",
        "turn_end",
    ]
    data = [r["data"] for r in rows]
    assert data[0] == {"model": "test", "reasoning_effort": "auto"}
    assert (
        data[1]["call_id"]
        == data[2]["call_id"]
        != data[3]["call_id"]
        == data[4]["call_id"]
    )
    assert data[1]["arguments"] == {"content": "[redacted]"}
    assert data[2]["duration_ms"] >= 0 and data[2]["output_chars"] > 100000
    assert data[4]["outcome"] == "failed" and data[4]["error"] == "tool_error"
    assert data[5]["input_tokens"] == 4 and data[6]["output_tokens"] == 2
    assert data[-1]["outcome"] == "completed"
    assert "private" not in json.dumps(rows)
    assert memory.recent_user(10) == ["legacy"]
    assert memory.get_traces(session_id="other") == []
    memory.close()
    code = """import json,sys
from pathlib import Path
from make_agent.memory import Memory
print(json.dumps(Memory(Path(sys.argv[1])).get_traces(turn_id=sys.argv[2])))"""
    assert (
        json.loads(
            subprocess.check_output(
                [sys.executable, "-c", code, str(path), rows[0]["turn_id"]]
            )
        )
        == rows
    )


@pytest.mark.parametrize("decision", ["approved", "denied", "trusted", "changed"])
async def test_skill_version_and_approval(tmp_path, decision):
    memory = Memory(tmp_path / "db")
    handler = _make_handler(
        tmp_path, frozenset(["web"]) if decision == "trusted" else frozenset()
    )
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))
    manager, sid = setup_turn(memory, handler, SKILL, _text_chunks("done"))
    path = tmp_path / "web" / "skill.mk"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    async for event in manager.astream_events(sid, "go"):
        if isinstance(event, ConfirmEvent):
            if decision == "changed":
                path.write_text("changed")
            event.deny() if decision == "denied" else event.allow()
    rows = memory.get_traces(session_id=sid)
    assert "private" not in json.dumps(rows)
    outcome = {"changed": "failed", "denied": "denied"}.get(decision, "success")
    (result,) = memory.get_traces(skill="web", fingerprint=digest, outcome=outcome)
    assert result["data"]["targets"] == ["fetch"]
    assert memory.get_traces(skill="web", fingerprint="other") == []
    assert handler.execute.await_count == int(outcome == "success")
    decisions = [r["data"]["decision"] for r in rows if r["kind"] == "approval"]
    assert decisions == ["approved" if decision == "changed" else decision]
    assert len({r["data"]["call_id"] for r in rows if "call_id" in r["data"]}) == 1


async def test_cancel_during_approval(tmp_path):
    memory = Memory(tmp_path / "db")
    handler = _make_handler(tmp_path)
    handler.execute = AsyncMock()
    manager, sid = setup_turn(memory, handler, SKILL)
    queue = asyncio.Queue()
    from make_agent.agent_core.bridge import ApprovalRequested, Shutdown, StartTurn

    commands = asyncio.Queue()
    task = asyncio.create_task(manager.run_shell_bridge(sid, commands, queue))
    await commands.put(StartTurn("go", turn_id="bridge-id"))
    while not isinstance(await asyncio.wait_for(queue.get(), 2), ApprovalRequested):
        pass
    assert memory.get_traces(turn_id="bridge-id")[-1]["kind"] == "approval_requested"
    await commands.put(Shutdown())
    await asyncio.wait_for(task, 2)
    assert memory.get_traces(turn_id="bridge-id")[-1]["data"]["outcome"] == "cancelled"
    handler.execute.assert_not_awaited()


async def test_compaction_and_failed_turn(tmp_path):
    memory = Memory(tmp_path / "db")
    manager, sid = setup_turn(
        memory,
        _make_tool_handler(),
        [ContextExceededChunk()],
        _text_chunks("summary", 7, 3),
        _text_chunks("reply", 5, 2),
    )
    manager.get_agent(sid)._messages.extend(
        [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    )
    await manager.arun_agent(sid, "go")
    rows = memory.get_traces(session_id=sid)
    assert [
        r["data"]["input_tokens"]
        for r in rows
        if r["kind"] == "usage" and r["data"]["compaction"]
    ] == [7, 0]
    assert [r["data"]["attempt"] for r in rows if r["kind"] == "compaction"] == [1]
    manager, sid = setup_turn(memory, _make_tool_handler(), [ContextExceededChunk()])
    with pytest.raises(RuntimeError, match="no messages"):
        await manager.arun_agent(sid, "go")
    assert memory.get_traces(session_id=sid)[-1]["data"]["outcome"] == "failed"


async def test_storage_failure_does_not_replay(tmp_path):
    memory = Memory(tmp_path / "db")
    memory._get_conn().execute("""CREATE TRIGGER broken BEFORE INSERT ON execution_traces
        WHEN new.kind='tool_result' BEGIN SELECT RAISE(FAIL,'disk failure'); END""")
    handler = _make_tool_handler()
    manager, sid = setup_turn(
        memory,
        handler,
        _tool_call_chunks("a", "write_file", "{}"),
        _text_chunks("done"),
    )
    assert await manager.arun_agent(sid, "go") == "done"
    handler.execute.assert_awaited_once()
    assert [r["sequence"] for r in memory.get_traces(session_id=sid)] == [1, 2, 4]


async def test_cancel_during_execution(tmp_path):
    memory = Memory(tmp_path / "db")
    handler = _make_tool_handler()
    started = asyncio.Event()

    async def block(*args):
        started.set()
        await asyncio.Event().wait()

    handler.execute = AsyncMock(side_effect=block)
    manager, sid = setup_turn(
        memory, handler, _tool_call_chunks("id", "write_file", "{}")
    )
    task = asyncio.create_task(manager.arun_agent(sid, "go"))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    rows = memory.get_traces(session_id=sid)
    assert rows[-2]["data"]["call_id"] == rows[1]["data"]["call_id"]
    assert rows[-2]["data"]["outcome"] == rows[-1]["data"]["outcome"] == "cancelled"


@pytest.mark.parametrize("enabled", [False, True])
async def test_invalid_arguments_and_optional_sink(tmp_path, enabled):
    memory = Memory(tmp_path / "db")
    handler = _make_tool_handler()
    manager, sid = setup_turn(
        memory if enabled else None,
        handler,
        _tool_call_chunks("id", "write_file", "{private"),
        _text_chunks("done"),
    )
    assert await manager.arun_agent(sid, "go") == "done"
    handler.execute.assert_not_awaited()
    rows = memory.get_traces(session_id=sid)
    if enabled:
        assert rows[1]["data"]["error"] == "invalid_json"
        assert "private" not in json.dumps(rows)
    else:
        assert rows == []


@pytest.mark.parametrize("stage", ["precheck", "dispatch", "verified"])
async def test_managed_verification_is_per_call(tmp_path, stage):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from make_agent.agent_core.events import ToolDoneEvent

    memory = Memory(tmp_path / "db")
    handler = _make_handler(tmp_path)
    handler.managed = SimpleNamespace(selected={"web": True})
    digest = b"a" * 32
    failure = ValueError("private verifier detail")
    reads = {
        "precheck": [failure],
        "dispatch": [digest, failure],
        "verified": [digest, digest],
    }
    handler.get_skill_fingerprint = Mock(side_effect=reads[stage])
    handler.execute = AsyncMock(return_value=get_tool_result("ok", "", 0))
    manager, sid = setup_turn(
        memory,
        handler,
        SKILL,
        _tool_call_chunks("b", "list_skills", "{}"),
        _text_chunks("done"),
    )
    confirmations = []
    async for event in manager.astream_events(sid, "go"):
        if isinstance(event, ConfirmEvent):
            confirmations.append(event.fingerprint)
            event.allow()
        if (
            isinstance(event, ToolDoneEvent)
            and event.name == "execute_skill"
            and stage != "verified"
        ):
            assert event.is_error and event.error == "approval_recheck"
            assert "verify" in event.output and "private" not in event.output
    assert confirmations == ([] if stage == "precheck" else [digest])
    assert [call.args[0] for call in handler.execute.await_args_list] == (
        ["execute_skill"] if stage == "verified" else []
    ) + ["list_skills"]
    rows = memory.get_traces(session_id=sid)
    assert rows[-1]["data"]["outcome"] == "completed"
    if stage != "verified":
        (result,) = memory.get_traces(skill="web")
        assert result["data"]["error"] == "approval_recheck"
    if stage == "precheck":
        assert not any(r["kind"].startswith("approval") for r in rows)
