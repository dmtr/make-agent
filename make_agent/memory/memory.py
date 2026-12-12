"""Persistent conversation memory backed by SQLite with FTS5 full-text search.

The database lives at ``~/.make-agent/<project-slug>/<mode>/memory.db``.

Schema overview:
- ``messages``      — base table (id, created_at, session_id, sender, message)
- ``messages_fts``  — FTS5 content table over ``messages``
- ``user_memory``   — view: messages WHERE sender = 'user'
- ``agent_memory``  — view: messages WHERE sender = 'agent'
- ``token_usage``   — per-LLM-call token counts (session_id, model, input/output tokens)
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

EXPERIENCE_EVENTS_SQL = """
    WITH candidates AS (
        SELECT DISTINCT session_id, turn_id, json_extract(data, '$.call_id') AS call_id
        FROM execution_traces
        WHERE kind = 'tool_result' AND json_extract(data, '$.tool') = 'execute_skill'
          AND json_extract(data, '$.skill') = ?
          AND json_extract(data, '$.fingerprint') = ?
          AND coalesce(json_extract(data, '$.targets'), '[]') = ?
          AND json_extract(data, '$.call_id') IS NOT NULL
    )
    SELECT e.id, e.session_id, e.turn_id, e.kind, e.data
    FROM candidates c JOIN execution_traces e ON
        e.session_id = c.session_id AND e.turn_id = c.turn_id
        AND json_extract(e.data, '$.call_id') = c.call_id
    ORDER BY e.id
"""

_SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS execution_traces (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        session_id TEXT NOT NULL,
        turn_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        kind TEXT NOT NULL,
        data TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS trace_skill_result ON execution_traces(
        json_extract(data, '$.skill'), json_extract(data, '$.fingerprint'),
        coalesce(json_extract(data, '$.targets'), '[]'))
        WHERE kind = 'tool_result' AND json_extract(data, '$.tool') = 'execute_skill'""",
    """CREATE INDEX IF NOT EXISTS trace_call ON execution_traces(
        session_id, turn_id, json_extract(data, '$.call_id'))
        WHERE json_extract(data, '$.call_id') IS NOT NULL""",
    "CREATE INDEX IF NOT EXISTS trace_session ON execution_traces(session_id,id)",
    "CREATE INDEX IF NOT EXISTS trace_turn ON execution_traces(turn_id,id)",
    """
    CREATE TABLE IF NOT EXISTS conversation_state (
        session_id TEXT PRIMARY KEY,
        state_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id         INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        session_id TEXT NOT NULL,
        sender     TEXT NOT NULL CHECK(sender IN ('user', 'agent')),
        message    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS token_usage (
        id            INTEGER PRIMARY KEY,
        created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        session_id    TEXT NOT NULL,
        model         TEXT NOT NULL,
        input_tokens  INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
        message,
        content='messages',
        content_rowid='id'
    )
    """,
    """
    CREATE VIEW IF NOT EXISTS user_memory AS
        SELECT * FROM messages WHERE sender = 'user'
    """,
    """
    CREATE VIEW IF NOT EXISTS agent_memory AS
        SELECT * FROM messages WHERE sender = 'agent'
    """,
    """
    CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
        INSERT INTO messages_fts(rowid, message) VALUES (new.id, new.message);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
        INSERT INTO messages_fts(messages_fts, rowid, message)
            VALUES ('delete', old.id, old.message);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
        INSERT INTO messages_fts(messages_fts, rowid, message)
            VALUES ('delete', old.id, old.message);
        INSERT INTO messages_fts(rowid, message) VALUES (new.id, new.message);
    END
    """,
]


class Memory:
    """Persistent agent memory stored in a SQLite database.

    The database and schema are created lazily on first use.
    """

    def __init__(self, db_path: Path) -> None:
        self._readonly = False
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None

    @classmethod
    def open_readonly(cls, db_path: Path) -> Memory:
        """Open an existing database without initializing or migrating its schema."""
        memory = cls(db_path)
        memory._readonly = True
        memory._get_conn()
        return memory

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            if self._readonly:
                self._conn = sqlite3.connect(
                    self._db_path.resolve().as_uri() + "?mode=ro", uri=True
                )
                self._conn.row_factory = sqlite3.Row
                return self._conn
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self._db_path))
            self._conn.row_factory = sqlite3.Row
            for stmt in _SCHEMA_STATEMENTS:
                self._conn.execute(stmt)
            self._migrate(self._conn)
            self._conn.commit()
        return self._conn

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Apply in-place schema migrations for existing databases."""
        if not any(
            row[1] == "session_id"
            for row in conn.execute("PRAGMA table_info(messages)")
        ):
            # Older messages have no reliable session attribution. Keep them searchable.
            conn.execute("ALTER TABLE messages ADD COLUMN session_id TEXT")
        col_names = {
            row[1] for row in conn.execute("PRAGMA table_info(token_usage)").fetchall()
        }
        if "agent" in col_names:
            conn.execute(
                "CREATE TABLE token_usage_new AS SELECT id, created_at, session_id, model,"
                " input_tokens, output_tokens FROM token_usage"
            )
            conn.execute("DROP TABLE token_usage")
            conn.execute("ALTER TABLE token_usage_new RENAME TO token_usage")

    def append_trace(
        self, session_id: str, turn_id: str, sequence: int, kind: str, data: dict
    ) -> None:
        """Commit a single projected event independently of turn completion."""
        with self._get_conn() as conn:
            conn.execute(
                "INSERT INTO execution_traces(session_id,turn_id,sequence,kind,data) VALUES(?,?,?,?,?)",
                (session_id, turn_id, sequence, kind, json.dumps(data)),
            )

    def _missing_trace_table(self):
        return (
            self._readonly
            and not self._get_conn()
            .execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_traces'"
            )
            .fetchone()
        )

    def experience_events(self, name, revision, targets):
        """Yield correlated evidence, including rows that contradict a matching result."""
        if self._missing_trace_table():
            return
        params = (name, revision, json.dumps(targets, separators=(",", ":")))
        for row in self._get_conn().execute(EXPERIENCE_EVENTS_SQL, params):
            yield {**row, "data": json.loads(row["data"])}

    def get_traces(
        self,
        *,
        session_id: str | None = None,
        turn_id: str | None = None,
        skill: str | None = None,
        fingerprint: str | None = None,
        outcome: str | None = None,
    ) -> list[dict]:
        """Ordered events. Skill/version filters return one result per attempt."""
        if self._missing_trace_table():
            return []
        clauses = []
        params = []
        for column, value in (("session_id", session_id), ("turn_id", turn_id)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if skill is not None or fingerprint is not None:
            clauses.append("kind = 'tool_result'")
        for key, value in (
            ("skill", skill),
            ("fingerprint", fingerprint),
            ("outcome", outcome),
        ):
            if value is not None:
                clauses.append(f"json_extract(data, '$.{key}') = ?")
                params.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self._get_conn().execute(
            "SELECT * FROM execution_traces" + where + " ORDER BY id", params
        )
        return [{**row, "data": json.loads(row["data"])} for row in rows]

    def store(self, session_id: str, sender: str, message: str) -> None:
        """Store a message from *sender* (``'user'`` or ``'agent'``)."""
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO messages (session_id, sender, message) VALUES (?, ?, ?)",
            (session_id, sender, message),
        )
        conn.commit()

    def save_conversation(self, session_id: str, state: dict) -> None:
        """Checkpoint wire history separately from searchable/displayed memory.

        State can contain signed thinking required for continuation. It is not
        added to FTS indexes or rendered as an agent reply.
        """
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO conversation_state (session_id, state_json) VALUES (?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET state_json = excluded.state_json",
            (session_id, json.dumps(state)),
        )
        conn.commit()

    def has_conversation(self, session_id: str) -> bool:
        """Check for a checkpoint without reading its wire history."""
        row = (
            self._get_conn()
            .execute(
                "SELECT 1 FROM conversation_state WHERE session_id = ?", (session_id,)
            )
            .fetchone()
        )
        return row is not None

    def load_conversation(self, session_id: str) -> dict | None:
        """Return the complete checkpoint for an explicitly resumed session."""
        row = (
            self._get_conn()
            .execute(
                "SELECT state_json FROM conversation_state WHERE session_id = ?",
                (session_id,),
            )
            .fetchone()
        )
        return json.loads(row["state_json"]) if row else None

    @staticmethod
    def _sanitize_fts_query(query: str) -> str:
        """Sanitize an FTS5 MATCH query by removing dangerous syntax.

        This function strips out FTS5-specific operators and special characters
        that could be used to inject malicious queries. The result is a safe,
        keyword-only search string.

        :param query: Raw user-supplied FTS5 query string
        :returns: Sanitized query containing only safe keywords, or empty string if nothing remains
        """
        # Step 1: Remove quote characters (prevents phrase injection)
        sanitized = query.replace('"', "").replace("'", "")

        # Step 2: Remove NEAR() function calls BEFORE removing parentheses
        sanitized = re.sub(r"NEAR\s*\([^)]*\)", "", sanitized, flags=re.IGNORECASE)

        # Step 3: Remove parentheses (prevents grouping attacks)
        sanitized = sanitized.replace("(", "").replace(")", "")

        # Step 4: Remove FTS5 boolean operators as standalone words
        for op in ["AND", "OR", "NOT"]:
            sanitized = re.sub(r"\b" + op + r"\b", "", sanitized, flags=re.IGNORECASE)

        # Step 5: Remove column filters (e.g., "title:")
        sanitized = re.sub(r"\w+:", "", sanitized)

        # Step 6: Remove plus and minus signs (prefix operators)
        sanitized = sanitized.replace("+", "").replace("-", "")

        # Step 7: Remove characters that FTS5 doesn't handle well
        for ch in "{}[]<>!@#$%^&*+=\\|~`":
            sanitized = sanitized.replace(ch, "")

        # Step 8: Collapse multiple spaces and strip
        sanitized = re.sub(r"\s+", " ", sanitized).strip()

        return sanitized

    def _search(
        self,
        view: str,
        query: str,
        limit: int = 10,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> str:
        conn = self._get_conn()

        # Validate view against whitelist (defense in depth)
        allowed_views = {"user_memory", "agent_memory"}
        if view not in allowed_views:
            raise ValueError(f"Invalid view: {view}. Must be one of {allowed_views}")

        # Sanitize the query before passing to FTS5 MATCH
        safe_query = self._sanitize_fts_query(query)

        # If sanitization removes everything, return early to avoid FTS5 syntax errors
        if not safe_query:
            return "No results found."

        sql = f"""
            SELECT v.created_at, v.message
            FROM {view} v
            JOIN messages_fts ON v.id = messages_fts.rowid
            WHERE messages_fts MATCH ?
        """
        params: list = [safe_query]
        if from_date:
            sql += " AND v.created_at >= ?"
            params.append(from_date)
        if to_date:
            sql += " AND v.created_at <= ?"
            params.append(to_date)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return "No results found."
        return "\n".join(f"[{row['created_at']}] {row['message']}" for row in rows)

    def search_user(
        self,
        query: str,
        limit: int = 10,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> str:
        """Search past user messages using FTS5 via the ``user_memory`` view."""
        return self._search("user_memory", query, limit, from_date, to_date)

    def search_agent(
        self,
        query: str,
        limit: int = 10,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> str:
        """Search past agent replies using FTS5 via the ``agent_memory`` view."""
        return self._search("agent_memory", query, limit, from_date, to_date)

    def recent_user(
        self,
        limit: int = 10,
    ) -> list[str]:
        """Return the *limit* most recent user messages as plain strings, newest first.

        Used by the shell for UP/DOWN arrow navigation through past user messages.
        """
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT message FROM messages WHERE sender = 'user' ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [row["message"] for row in rows]

    def recent(
        self,
        limit: int = 10,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> str:
        """Return the *limit* most recent messages, optionally filtered by date range."""
        conn = self._get_conn()
        sql = "SELECT created_at, sender, message FROM messages WHERE 1=1"
        params: list = []
        if from_date:
            sql += " AND created_at >= ?"
            params.append(from_date)
        if to_date:
            sql += " AND created_at <= ?"
            params.append(to_date)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return "No messages found."
        rows = list(reversed(rows))
        return "\n".join(
            f"[{row['created_at']}] {row['sender']}: {row['message']}" for row in rows
        )

    def record_token_usage(
        self,
        session_id: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        """Insert one row into ``token_usage`` for a single LLM API call."""
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO token_usage (session_id, model, input_tokens, output_tokens)"
            " VALUES (?, ?, ?, ?)",
            (session_id, model, input_tokens, output_tokens),
        )
        conn.commit()

    def get_session_stats(self, session_id: str) -> dict:
        """Return aggregated token usage totals for *session_id*.

        Returns a dict with keys ``input_tokens``, ``output_tokens``,
        ``total_tokens``, and ``models`` (list of distinct model names used),
        or an empty dict when no rows exist for that session.
        """
        conn = self._get_conn()
        row = conn.execute(
            "SELECT SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens"
            " FROM token_usage WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if row is None or row["input_tokens"] is None:
            return {}
        models = [
            r["model"]
            for r in conn.execute(
                "SELECT DISTINCT model FROM token_usage WHERE session_id = ? ORDER BY model",
                (session_id,),
            ).fetchall()
        ]

        return {
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "total_tokens": row["input_tokens"] + row["output_tokens"],
            "models": models,
        }

    def close(self) -> None:
        """Close the underlying database connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
