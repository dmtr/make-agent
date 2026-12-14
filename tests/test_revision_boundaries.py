from pathlib import Path

import pytest

from make_agent.builtin_tools import ToolFailure
from make_agent.builtin_tools.file_tools import write_file
from make_agent.revisions import engine as module
from make_agent.revisions.engine import Engine, evaluate
from make_agent.revisions.store import Store, registry_path


def test_numeric_operations_and_restricted_candidates():
    engine = Engine()
    for op, expected in (("sum", 4), ("count", 3), ("count_positive", 1)):
        spec = {"name": "csv-data", "header": True, "operation": op}
        assert engine.run(spec, "numbers\n-2\n0\n6\n") == expected
    with pytest.raises(ValueError):
        engine.run({**spec, "operation": "make"}, "data")
    with pytest.raises(ValueError):
        engine.run(spec, "0" * 65537)
    cases = [{"split": "development", "input": "1", "expected": 1}]
    with pytest.raises(ValueError, match="distinct"):
        evaluate(engine, {"a": spec}, cases + [{**cases[0], "split": "held_out"}])
    with pytest.raises(ValueError, match="Both"):
        evaluate(engine, {"a": spec}, cases + [{**cases[0], "input": "2"}])


def test_modified_worker_fails_before_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "__file__", str(tmp_path / "engine.py"))
    (tmp_path / "worker.py").write_text("raise AssertionError('modified')")
    with pytest.raises(ValueError, match="implementation"):
        Engine()


def test_project_scope_and_file_tool_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    first = tmp_path / "a" / "b"
    second = tmp_path / "a_b"
    first.mkdir(parents=True)
    second.mkdir()
    monkeypatch.chdir(first)
    store = Store()
    path = registry_path()
    store.db.close()
    assert isinstance(write_file(str(path), "fake", Path.home()), ToolFailure)
    monkeypatch.chdir(second)
    with pytest.raises(ValueError, match="another project"):
        Store()


def test_indexed_experience_matches_only_complete_consistent_calls(tmp_path):
    import json
    from make_agent.memory.memory import EXPERIENCE_EVENTS_SQL, Memory
    from make_agent.revisions.experience import experience

    path = tmp_path / "memory.db"
    writer = Memory(path)
    db = writer._get_conn()
    template = dict(
        tool="execute_skill", skill="abc", fingerprint="rev", targets=["a", "b"]
    )

    def event(call, kind="tool_result", session="s", turn="t", **changes):
        data = {**template, "call_id": call, **changes}
        if kind == "tool_result":
            data.setdefault("outcome", "success")
        return db.execute(
            "INSERT INTO execution_traces(session_id,turn_id,sequence,kind,data) VALUES (?,?,1,?,?)",
            (session, turn, kind, json.dumps(data)),
        ).lastrowid

    with db:
        for i in range(4000):
            event(str(i), skill="elsewhere")
        first = event("same")
        event("same")  # duplicate result, same attempt
        second = event("same", session="another")
        event("same", turn="different", targets=["b", "a"])
        event("conflict")
        event("conflict", "tool_start", fingerprint="different")
        event("interrupted", outcome="failed", error="interrupted")
        event("recheck", outcome="failed", error="approval_recheck")
        event("unfinished", "tool_start")
    assert len(list(writer.experience_events("abc", "rev", ["a", "b"]))) == 7
    expected = {"status": "observed", "patterns": {"success": [first, second]}}
    assert experience(writer, "abc", "rev", ["a", "b"]) == expected
    params = ("abc", "rev", '["a","b"]')

    def plan(conn):
        return " ".join(
            row[3]
            for row in conn.execute(
                "EXPLAIN QUERY PLAN " + EXPERIENCE_EVENTS_SQL, params
            )
        )

    indexed = plan(db)
    assert "trace_skill_result" in indexed and "trace_call" in indexed
    db.execute("DROP INDEX trace_skill_result")
    db.execute("DROP INDEX trace_call")
    writer.close()
    reader = Memory.open_readonly(path)
    assert "SCAN execution_traces" in plan(reader._get_conn())
    assert experience(reader, "abc", "rev", ["a", "b"]) == expected
    reader.close()
    reopened = Memory(path)
    assert "trace_call" in plan(reopened._get_conn())
    reopened.close()
