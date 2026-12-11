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
