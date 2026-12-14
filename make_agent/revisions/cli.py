"""Operator CLI for local declarative skill revisions."""

import asyncio
import base64
import json
import sqlite3
import sys
import time
from uuid import uuid4

from make_agent.agent_core.events import ToolDoneEvent, ToolStartEvent
from make_agent.agent_core.tracing import TurnTrace
from make_agent.app_dirs import default_skills_dir
from make_agent.memory import Memory
from make_agent.memory.evaluation import baseline
from make_agent.tool_handler import ToolHandler

from .dispatch import ManagedSkills
from .engine import Engine, evaluate
from .experience import experience
from .store import Store, state_path


def configure(parser):
    commands = parser.add_subparsers(dest="action", required=True)
    for action, fields in {
        "draft": [],
        "list": [],
        "show": ["revision"],
        "compare": ["first", "second"],
        "evaluate": ["revision"],
        "experience": ["revision"],
        "propose": ["revision"],
        "approve": ["revision", "evaluation"],
        "rollback": ["revision", "evaluation"],
        "reject": ["revision"],
        "run": ["name"],
        "discover": [],
        "traces": [],
    }.items():
        command = commands.add_parser(action)
        for field in fields:
            command.add_argument(field)
        if action == "experience":
            command.add_argument(
                "--skill", help="Analyze an existing Make skill by its source digest"
            )
            command.add_argument(
                "--target", action="append", help="Recorded target, repeat in order"
            )
        if action == "draft":
            command.add_argument("--parent")


def stdin_text(limit):
    data = sys.stdin.buffer.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input too large")
    return data.decode()


def operator_run(args, memory):
    skills = default_skills_dir("makefile")
    managed = ManagedSkills(skills)
    handler = ToolHandler(skills, memory, managed=managed)
    if args.action == "discover":
        return asyncio.run(handler.execute("list_skills", {})).output
    if args.name not in managed.selected:
        raise ValueError("No active reviewed revision")
    text = stdin_text(65536)
    command = "apply DATA=" + base64.b64encode(text.encode()).decode()
    arguments = {"name": args.name, "command": command}
    fingerprint = handler.get_skill_fingerprint(args.name)
    trace = TurnTrace(memory, str(uuid4()), str(uuid4()), "local-cli", "none")
    start = time.monotonic()
    trace.observe(ToolStartEvent("execute_skill", arguments, fingerprint=fingerprint))
    result = asyncio.run(handler.execute("execute_skill", arguments))
    category = (
        result.output
        if result.output in ("first_value_invalid", "value_invalid")
        else "tool_error"
    )
    trace.observe(
        ToolDoneEvent(
            "execute_skill",
            result.output,
            result.is_error,
            (time.monotonic() - start) * 1000,
            category if result.is_error else None,
        )
    )
    trace.finish("completed")
    if result.is_error:
        raise ValueError(category)
    return int(result.output)


def perform(args, store):
    action = args.action
    if action == "draft":
        return store.draft(json.loads(stdin_text(4096)), args.parent)
    if action == "list":
        return [
            store.show(r[0])
            for r in store.db.execute("SELECT id FROM versions ORDER BY rowid")
        ]
    if action == "show":
        result = store.show(args.revision)
        result["records"] = [store.evaluation(key) for key in result["evaluations"]]
        return result
    if action == "compare":
        return [store.show(args.first), store.show(args.second)]
    if action in ("run", "discover", "traces", "experience", "propose"):
        path = state_path("memory.db")
        read_only = action in ("traces", "experience", "propose")
        if read_only and not path.exists():
            if action == "traces":
                return {"groups": [], "unidentified_events": 0}
            if not getattr(args, "skill", None):
                store.version(args.revision)
            if action == "experience":
                return {"status": "insufficient", "patterns": {}}
            raise ValueError("Insufficient evidence for a header-handling draft")
        memory = Memory.open_readonly(path) if read_only else Memory(path)
        try:
            if action in ("run", "discover"):
                return operator_run(args, memory)
            if action == "traces":
                return baseline(memory)
            if action == "experience" and args.skill:
                return experience(memory, args.skill, args.revision, args.target or ())
            if action == "experience" and args.target:
                raise ValueError("--target requires --skill")
            manifest = store.version(args.revision)["manifest"]
            data = experience(memory, manifest["name"], args.revision)
            if action == "experience":
                return data
            refs = data["patterns"].get("first_value_invalid")
            if manifest["header"] or not refs:
                raise ValueError("Insufficient evidence for a header-handling draft")
            return store.draft({**manifest, "header": True}, args.revision, refs)
        finally:
            memory.close()
    rev = args.revision
    spec = store.version(rev)
    engine = Engine()
    if action == "evaluate":
        parent = spec["parent"]
        manifests = {rev: spec["manifest"]}
        if parent:
            manifests[parent] = store.version(parent)["manifest"]
        record = evaluate(engine, manifests, json.loads(stdin_text(4 * 1024 * 1024)))
        record.update(candidate=rev, baseline=parent)
        return {"evaluation": store.save_eval(record), **record}
    key = getattr(args, "evaluation", None)
    if action != "reject":
        store.verified(rev, key, engine)
    if not sys.stdin.isatty():
        raise ValueError("Interactive terminal approval required")
    print(
        json.dumps(
            {"revision": spec, "evaluation": store.evaluation(key) if key else None}
        ),
        file=sys.stderr,
    )
    phrase = " ".join(filter(None, (action, rev, key)))
    print("Type " + phrase, file=sys.stderr, flush=True)
    if input() != phrase:
        raise ValueError("Decision declined")
    store.decide(action, rev, key, Engine())
    return store.show(rev)


def run(args):
    try:
        store = Store()
        try:
            print(json.dumps(perform(args, store), sort_keys=True))
        finally:
            store.db.close()
    except (ValueError, EOFError, OSError, sqlite3.Error) as exc:
        raise SystemExit(f"make-agent skills: {exc}") from None
