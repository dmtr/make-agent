"""Project-scoped revision history and human selections. No model-facing mutations."""

import json
import os
import sqlite3
from pathlib import Path

from make_agent.app_dirs import project_slug

from .engine import canonical, identity, validate


def state_path(filename):
    home = Path.home().resolve()
    path = home / ".make-agent" / project_slug() / "makefile" / filename
    for entry in (path, *path.parents):
        if entry == home:
            break
        if entry.is_symlink():
            raise ValueError("Revision state cannot use symlinks")
    for suffix in ("-wal", "-shm", "-journal"):
        if Path(str(path) + suffix).is_symlink():
            raise ValueError("Revision sidecar cannot use symlinks")
    return path


def registry_path():
    return state_path("revisions.db")


class Store:
    def __init__(self):
        path = registry_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS scope(id INTEGER PRIMARY KEY CHECK(id=1), directory TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS versions(id TEXT PRIMARY KEY, spec TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS evaluations(id TEXT PRIMARY KEY, record TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS decisions(seq INTEGER PRIMARY KEY, name TEXT, revision TEXT, evaluation TEXT, action TEXT);
        """)

        with self.db:
            project = str(Path.cwd().resolve())
            self.db.execute("INSERT OR IGNORE INTO scope VALUES (1,?)", (project,))
            if (
                self.db.execute("SELECT directory FROM scope WHERE id=1").fetchone()[0]
                != project
            ):
                raise ValueError("Revision state belongs to another project")

    def draft(self, manifest, parent=None, evidence=()):
        validate(manifest)
        if parent and self.version(parent)["manifest"]["name"] != manifest["name"]:
            raise ValueError("Revision lineage must keep the same skill name")
        spec = dict(manifest=manifest, parent=parent, evidence=list(evidence))
        rev = identity(spec)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO versions VALUES (?,?)", (rev, canonical(spec))
            )
        return rev

    def version(self, rev):
        row = self.db.execute("SELECT spec FROM versions WHERE id=?", (rev,)).fetchone()
        if not row:
            raise ValueError("Unknown revision")
        spec = json.loads(row[0])
        if identity(spec) != rev:
            raise ValueError("Revision integrity check failed")
        validate(spec["manifest"])
        return spec

    def save_eval(self, record):
        key = identity(record)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO evaluations VALUES (?,?)",
                (key, canonical(record)),
            )
        return key

    def evaluation(self, key):
        row = self.db.execute(
            "SELECT record FROM evaluations WHERE id=?", (key,)
        ).fetchone()
        if not row or identity(record := json.loads(row[0])) != key:
            raise ValueError("Missing or altered evaluation")
        return record

    def active(self):
        return {
            row["name"]: (row["revision"], row["evaluation"])
            for row in self.db.execute(
                "SELECT * FROM decisions WHERE action IN ('approve','rollback') ORDER BY seq"
            )
        }

    def verified(self, rev, key, engine):
        spec = self.version(rev)
        record = self.evaluation(key)
        if (
            record["candidate"] != rev
            or record["engine"] != engine.version
            or not all(record["scores"][rev])
        ):
            raise ValueError(
                "An exact passing evaluation on the current engine is required"
            )
        return spec["manifest"]

    def decide(self, action, rev, key, engine):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            name = self.version(rev)["manifest"]["name"]
            active = self.active().get(name)
            approved = self.db.execute(
                "SELECT 1 FROM decisions WHERE revision=? AND evaluation=? AND action='approve'",
                (rev, key),
            ).fetchone()
            if action == "reject":
                if active and active[0] == rev:
                    raise ValueError("Rollback before rejecting an active revision")
            elif action in ("approve", "rollback"):
                manual = registry_path().parent / "skills" / name
                if manual.exists() or manual.is_symlink():
                    raise ValueError("A manual skill already owns this name")
                self.verified(rev, key, engine)
                if action == "rollback" and not approved:
                    raise ValueError("Rollback requires previous exact approval")
                if action == "approve" and self.version(rev)["parent"] != (
                    active[0] if active else None
                ):
                    raise ValueError("Candidate must descend from the active version")
                if self.db.execute(
                    "SELECT 1 FROM decisions WHERE revision=? AND action='reject'",
                    (rev,),
                ).fetchone():
                    raise ValueError("Revision rejected")
            else:
                raise ValueError("Unknown review action")
            self.db.execute(
                "INSERT INTO decisions(name,revision,evaluation,action) VALUES (?,?,?,?)",
                (name, rev, key, action),
            )

    def show(self, rev):
        spec = self.version(rev)
        history = [
            row[0]
            for row in self.db.execute(
                "SELECT id FROM evaluations WHERE json_extract(record,'$.candidate')=?",
                (rev,),
            )
        ]
        decisions = [
            dict(row)
            for row in self.db.execute(
                "SELECT seq,action,evaluation FROM decisions WHERE revision=? ORDER BY seq",
                (rev,),
            )
        ]
        status = "evaluated" if history else "draft"
        if decisions:
            status = "rejected" if decisions[-1]["action"] == "reject" else "approved"
        if self.active().get(spec["manifest"]["name"], (None,))[0] == rev:
            status = "active"
        return {
            **spec,
            "revision": rev,
            "status": status,
            "evaluations": history,
            "decisions": decisions,
        }
