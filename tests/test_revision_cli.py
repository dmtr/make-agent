"""Offline CLI lifecycle using a private temporary home and a real terminal for review."""

import hashlib
import json
import os
import pty
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_revision_cli(tmp_path):
    root = tmp_path / "home"
    project = tmp_path / "project"
    project.mkdir()
    exe = Path(sys.executable).with_name("make_agent")
    env = {"HOME": str(root), "PATH": os.defpath, "LANG": "C.UTF-8"}

    def cli(*args, data="", decision=None, fail=False):
        cmd = [exe, "skills", *args]
        if decision is None:
            p = subprocess.run(
                cmd,
                input=data,
                capture_output=True,
                text=True,
                cwd=project,
                env=env,
                timeout=20,
            )
        else:
            master, slave = pty.openpty()
            try:
                os.write(master, (decision + "\n").encode())
                p = subprocess.run(
                    cmd,
                    stdin=slave,
                    capture_output=True,
                    text=True,
                    cwd=project,
                    env=env,
                    timeout=20,
                )
            finally:
                os.close(slave)
                os.close(master)
        assert (p.returncode != 0) == fail, (cmd, p.stderr)
        return p.stderr if fail else json.loads(p.stdout)

    name = "csv-total"
    spec = dict(name=name, operation="sum", header=False)

    def cases(header):
        return json.dumps(
            [
                dict(split=split, input=header + text, expected=expected)
                for split, text, expected in (
                    ("development", "1\n2\n", 3),
                    ("held_out", "-3\n8\n", 5),
                )
            ]
        )

    a = cli("draft", data=json.dumps(spec))
    dbpath = next(root.rglob("revisions.db"))
    memory = dbpath.with_name("memory.db")
    with sqlite3.connect(memory) as db:
        db.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT, message TEXT)"
        )
        db.execute("INSERT INTO messages VALUES(1,'2025','user','legacy')")
    assert cli("experience", a)["status"] == "insufficient"
    assert "Insufficient" in cli("propose", a, fail=True)
    assert name not in cli("discover")
    first = cli("evaluate", a, data=cases(""))["evaluation"]
    cli("approve", a, first, fail=True)
    cli("approve", a, first, decision="decline", fail=True)
    cli("approve", a, first, decision=f"approve {a} {first}")
    assert cli("run", name, data="2\n4\n") == 6
    for _ in range(2):
        assert "first_value_invalid" in cli(
            "run", name, data="private-heading\n8\n", fail=True
        )
    assert cli("run", name, data="7\n") == 7
    patterns = cli("experience", a)["patterns"]
    assert len(patterns["success"]) == len(patterns["first_value_invalid"]) == 2
    b = cli("propose", a)
    assert cli("show", b)["evidence"] == patterns["first_value_invalid"]
    assert [r["status"] for r in cli("compare", a, b)] == ["active", "draft"]
    record = cli("evaluate", b, data=cases("heading\n"))
    assert record["scores"] == {a: [False, False], b: [True, True]}
    second = record["evaluation"]
    assert cli("show", b)["status"] == "evaluated"
    cli("approve", b, second, decision=f"approve {b} {second}")
    assert name in cli("discover")
    # Drive the ordinary run parser and agent loop with only its provider replaced.
    repo = Path(__file__).resolve().parents[1]
    manual = dbpath.parent / "skills" / "local-example" / "skill.mk"
    manual.parent.mkdir(parents=True)
    manual.write_text("summary:\n\t@echo synthetic-output\n")
    fingerprint = hashlib.sha256(manual.read_bytes()).hexdigest()
    script = """
import json, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv.pop(1))
from tests.test_agent import MockProvider, _text_chunks, _tool_call_chunks
from make_agent.main import main
manual_call = _tool_call_chunks('manual','execute_skill',json.dumps(
    {'name':'local-example','command':'make summary LABEL=synthetic-private-value'}))
provider = MockProvider(manual_call, manual_call, _tool_call_chunks('id','execute_skill',json.dumps(
    {'name':'csv-total','command':'private-malformed-argument'})), _text_chunks('done'))
with patch('make_agent.agent_core.loop.provider_for', return_value=provider):
    main()
"""
    subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(repo),
            "run",
            "--model",
            "openai/gpt-4o",
            "--trusted-skills",
            "all",
            "--prompt",
            "synthetic request",
        ],
        cwd=project,
        env=env,
        check=True,
        capture_output=True,
        timeout=20,
    )
    with sqlite3.connect(memory) as db:
        assert (
            db.execute(
                "select count(*) from execution_traces where json_extract(data,'$.outcome')='denied'"
            ).fetchone()[0]
            == 1
        )
        assert "private-malformed" not in str(
            db.execute("select data from execution_traces").fetchall()
        )

    observed = cli(
        "experience", fingerprint, "--skill", "local-example", "--target", "summary"
    )
    assert len(observed["patterns"]["success"]) == 2
    with sqlite3.connect(memory) as db:
        trace_data = str(db.execute("select data from execution_traces").fetchall())
        assert (
            "synthetic-private-value" not in trace_data
            and "synthetic-output" not in trace_data
        )
    assert cli("run", name, data="private-heading\n8\n") == 8
    cli("rollback", a, first, decision=f"rollback {a} {first}")
    assert cli("run", name, data="2\n4\n") == 6
    cli("reject", b, decision=f"reject {b}")
    assert cli("show", b)["status"] == "rejected"
    cli("rollback", b, second, decision=f"rollback {b} {second}", fail=True)
    assert len(cli("list")) == 2
    assert cli("traces")["groups"][0]["completed"] == 5
    cli("draft", data=json.dumps({**spec, "shell": "echo X"}), fail=True)
    cli("draft", data=json.dumps({**spec, "name": "../escape"}), fail=True)
    with sqlite3.connect(memory) as db:
        rows = db.execute("select data from execution_traces").fetchall()
        assert "private-heading" not in str(rows) and "DATA=" not in str(rows)
        assert db.execute("select session_id from messages where id=1").fetchone() == (
            None,
        )
    with sqlite3.connect(dbpath) as db:
        db.execute("update versions set spec='{}' where id=?", (a,))
    assert "integrity" in cli("run", name, data="1", fail=True)
    moved = dbpath.with_suffix(".saved")
    dbpath.rename(moved)
    dbpath.symlink_to(moved)
    assert "symlink" in cli("list", fail=True)
