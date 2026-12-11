import sqlite3

import pytest

from make_agent.memory import Memory
from make_agent.memory.evaluation import baseline, compare


def test_attempts_and_boundaries(tmp_path):
    path = tmp_path / "trace.db"
    writer = Memory(path)

    def event(turn, call, kind, version="a", session="s", **data):
        writer.append_trace(
            session,
            turn,
            1,
            kind,
            dict(
                call_id=call,
                tool="execute_skill",
                skill="csv",
                targets=["summary"],
                fingerprint=version,
                **data,
            ),
        )

    event("t", "1", "approval_requested")
    event("t", "1", "tool_start")
    event("t", "1", "tool_result", outcome="success", duration_ms=0)
    event("t", "1", "tool_result", outcome="success", duration_ms=0)
    event("u", "1", "tool_result", outcome="failed", error="tool_error", duration_ms=10)
    event("t", "1", "approval", session="other", decision="denied")
    event("t", "2", "tool_start")
    event("t", "3", "tool_result", outcome="cancelled", duration_ms=100)
    event("t", "4", "tool_result", outcome="failed", error="approval_recheck")
    event("t", "5", "tool_result", outcome="failed", error="interrupted")
    event("t", "6", "tool_result", version="b", outcome="failed")
    event("t", None, "tool_start")
    writer.append_trace("s", "t", 3, "usage", {"input_tokens": 500})
    writer.close()
    reader = Memory.open_readonly(path)
    data = compare(reader, "csv", ("summary",), "a", "b")
    a = data["a"]
    assert (a["attempts"], a["completed"], a["successes"], a["success_rate"]) == (
        7,
        2,
        1,
        0.5,
    )
    assert a["outcomes"] == dict(
        success=1,
        failed=1,
        denied=1,
        incomplete=2,
        cancelled=1,
        pre_execution_failure=1,
    )
    assert a["failure_categories"] == dict(tool_error=1, approval_recheck=1)
    assert (a["mean_latency_ms"], a["latency_samples"], a["token_usage"]) == (
        5,
        2,
        None,
    )
    assert data["b"]["mean_latency_ms"] is None
    assert data["b"]["failure_categories"] == {"unknown": 1}
    assert baseline(reader, session_id="other")["groups"][0]["success_rate"] is None
    assert baseline(reader)["unidentified_events"] == 1
    assert compare(reader, "csv", ("missing",), "a", "b") == {"a": None, "b": None}
    with pytest.raises(sqlite3.OperationalError):
        reader.append_trace("s", "t", 1, "usage", {})
    reader.close()
    # Memory supports reuse after close; the reader must reopen in read-only mode.
    with pytest.raises(sqlite3.OperationalError):
        reader.append_trace("s", "t", 1, "usage", {})
    reader.close()
