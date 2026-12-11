---
type: subsystem
title: Conversation memory
description: The SQLite + FTS5 persistent store at ~/.make-agent/<slug>/makefile/memory.db — schema, message persistence per turn, sanitized keyword search, checkpoint storage, and the memory tools exposed to the model.
tags: [memory, sqlite, fts5, search, persistence]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-07T08:43:32.035Z
sources:
  - id: openwiki-source-6cca6065cf6f263cb939c72f
    resource: repo://make_agent/agent_core/middleware.py
  - id: openwiki-source-761d562b23155932fbf9b73a
    resource: repo://make_agent/memory/memory.py
  - id: openwiki-source-c0980d2110996a036a087852
    resource: repo://make_agent/memory/tools.py
generated: { by: "pi", at: "2026-12-07T08:43:32.035Z" }
---

# Conversation memory

`make_agent/memory/memory.py` implements `Memory`, the SQLite-backed
conversation store. The database lives at
`~/.make-agent/<project-slug>/makefile/memory.db` (path from
`make_agent/app_dirs.py`, see
[CLI startup and configuration](../cli/startup-and-configuration.md))
and is created lazily with its full schema on first use. The same database
also holds the startup-preference `sessions` table managed by
`UserSessionManager` (see
[Session preferences](session-preferences.md)).

## Schema

| Object | Kind | Contents |
|---|---|---|
| `messages` | table | `id`, `created_at` (UTC ISO-8601, default `now`), `session_id`, `sender` (`'user'`/`'agent'`, CHECK-constrained), `message` |
| `messages_fts` | FTS5 virtual table | content-table index over `messages.message` (`content='messages'`, `content_rowid='id'`) |
| `user_memory` / `agent_memory` | views | `messages` filtered by sender |
| `token_usage` | table | one row per LLM API call: `session_id`, `model`, input and output token counts |
| `conversation_state` | table | `session_id` PRIMARY KEY, `state_json` — full wire-history checkpoints |

Insert/update/delete triggers keep `messages_fts` in sync with `messages`.
In-place migrations (`Memory._migrate`) add `session_id` to older `messages`
rows and rebuild `token_usage` from a legacy `agent`-column layout, keeping
pre-existing rows searchable.

## Execution traces

The shell enables `AgentManager(..., trace_sink=memory)` for interactive and
one-shot runs. Embedded managers can omit the sink. Direct `AgenticLoop.arun`
has no recorder. Existing databases gain `execution_traces` on first open,
without backfill. Each event commits independently with an integer `id`, UTC
`created_at`, `session_id`, `turn_id`, one-based per-turn `sequence`, `kind`
and a JSON `data` object. Session and turn indexes support chronological reads.
Trace rows never enter FTS, model tools, checkpoints or exports.

```python
events = memory.get_traces(session_id=session_id)
attempts = memory.get_traces(skill="web", fingerprint=sha256_hex, outcome="success")
turn = memory.get_traces(turn_id=attempts[0]["turn_id"]) if attempts else []
```

Filters combine by equality. Results are dictionaries ordered by insertion ID
with decoded data. Skill and fingerprint filters select tool results only.
Join approval requests, decisions and tool starts to results by `data.call_id`.
A denied request has no start. Trusted execution records the launch digest,
and approval records the requested digest. Both remain subject to dispatch
rechecks. A failed recheck describes the attempted version. Missing digests
are null. No additional authorization is granted.

- `turn_start` gives the model and configured effort. Sum `usage` deltas per
  request ID, including those marked `compaction`. A `compaction` event gives
  the retry number and dropped message count. Session statistics are unchanged.
- `tool_result` outcomes are `success`, `failed`, `denied` and `cancelled`.
  Errors use categories, including invalid JSON and failed approval rechecks.
  `turn_end` records `completed`, `failed` or `cancelled`. A completed turn
  can contain failed tools. Durations use monotonic milliseconds.
- Writes are best effort. A failure logs a generic warning and can leave
  sequence gaps. An abrupt exit can leave an unfinished turn. Neither implies
  that a side effect is safe to retry.

### Retention and redaction

Rows remain in the project database until explicitly deleted. There is no
automatic expiry. Protect this file like the rest of local memory. Traces
store no prompt, reply, hidden reasoning, provider state, environment values,
raw command, file contents, error text or output text. Output is represented
by its character count. Argument metadata includes count, allowlisted keys,
bounded numeric limits, skill names and up to 32 explicit target names
(128 characters each). Empty targets can mean default, invalid or omitted.
Assignments are discarded. Unknown keys are omitted. Treat identifiers and
all derived metadata as untrusted data. Never execute them or infer approval
from them. Keep secrets out of identifiers, since arbitrary opaque secrets
cannot reliably be distinguished from names. These rules apply to the trace
table only. Conversation memory, logs and checkpoints have separate policies.

## What gets stored, and when

`SessionMiddleware.after_response` (see
[Agent sessions and middleware](../agent-core/sessions-and-middleware.md))
persists, once per turn: the user message, the agent's final reply text, and
token usage for every model call in the turn. Every row carries the launch's
session ID, so `get_recent_messages`, searches, and `/stats` are scoped to
conversations from that launch (older messages remain searchable across
sessions).

Deliberately **not** stored in the searchable surface:

- **Thinking/reasoning content** — never enters `messages` or the FTS index;
  it lives only in hidden `_provider_state` on assistant messages.
- **Full-history checkpoints** — `save_conversation` stores the complete wire
  history (including signed thinking) as JSON in `conversation_state`,
  *separate from the searchable memory*: it is excluded from FTS indexes and
  never rendered as an agent reply. Checkpoints exist only for the internal
  `SessionMiddleware(checkpoints=True)` resume path; the CLI does not restore
  conversations — each launch is a fresh conversation.

## Search: FTS5 with sanitized queries

`search_user` / `search_agent` query the sender-filtered views joined against
`messages_fts`, ordered by FTS rank, with optional `from_date`/`to_date`
(ISO-8601) range filters. Before reaching `MATCH`, every query passes through
`_sanitize_fts_query`, which strips FTS5-specific syntax: quotes (phrase
injection), `NEAR(...)`, parentheses, boolean operators (`AND`/`OR`/`NOT`),
column filters (`title:`), prefix signs, and special characters. If
sanitization leaves nothing, the search short-circuits to
`"No results found."` rather than hitting an FTS5 syntax error. Views are
additionally whitelisted (`user_memory`/`agent_memory`) as defense in depth.

Note the consequence: because `OR` is stripped, multi-keyword queries from the
model always match as FTS5's implicit AND over tokens.

### Search tips encoded in the tool schemas

The tool descriptions in `memory/tools.py` coach the model explicitly:

- use short individual keywords, not full sentences (FTS5 matches exact
  tokens, not semantics);
- combine synonyms with `OR` for broader recall;
- avoid stop words (`the`, `of`, `is`, `a`) which are not indexed;
- retry with broader/alternative keywords when a query returns nothing;
- fall back to `get_recent_messages` when no good keywords are known.

## Memory tools exposed to the model

`memory/tools.py` defines the JSON schemas (`MEMORY_SCHEMAS`) and bound
executor factories (`get_memory_executors`) for three tools, registered into
the `ToolHandler` alongside the skill and file tools (see
[Tool dispatch and built-in tools](../tools/tool-dispatch-and-builtin-tools.md)):

| Tool | Parameters | Behavior |
|---|---|---|
| `get_recent_messages` | `limit` (default 10), `from_date?`, `to_date?` | N most recent messages, returned oldest-first (query is newest-first, then reversed), formatted `[timestamp] sender: message` |
| `search_user_memory` | `query` (required), `limit?`, `from_date?`, `to_date?` | FTS5 search over past user messages via `user_memory` |
| `search_agent_memory` | `query` (required), `limit?`, `from_date?`, `to_date?` | FTS5 search over past agent replies via `agent_memory` |

Empty results render as the literal strings `"No results found."` /
`"No messages found."` so the model sees an explicit (non-tool-error) outcome.

## Shell-facing helpers

Two extra methods serve the interactive shell rather than the model:
`recent_user(limit)` returns the newest user messages as plain strings for
up-arrow history navigation (see
[Interactive shell](../shell/interactive-shell.md)), and
`get_session_stats(session_id)` aggregates a launch's token usage (input
sum, output sum, total, distinct model names) to power the `/stats` command.

## Testing

`tests/test_memory.py` (the largest test module) covers lazy schema creation,
migrations, store/search round-trips, sanitizer edge cases, date filtering,
checkpoint save/has/load, session stats, and the tool executor bindings.

## Compare observed skill attempts

Open an existing tracing database with `Memory.open_readonly(path)`. Call
`make_agent.memory.evaluation.baseline(memory)` for all groups, or
`compare(memory, "csv", ("summary",), first_digest, second_digest)` for two
exact versions. Close the reader when finished. An absent version returns
`None`. Each ordered target list identifies one invocation, even when Make
receives multiple goals. Empty or redacted targets are unknown.

A call ID within one session and turn counts once. Success rate divides
successful tool results by successful plus failed completed calls. Approval
rechecks and malformed arguments are pre-execution failures. Denials,
cancellations and incomplete attempts have separate counts. Events missing
a call ID cannot establish an attempt and are counted separately. Latency
averages observed completed-call durations in milliseconds. Model requests
have no skill-call attribution, so token usage is unknown. Different inputs,
models, sessions and approval choices can affect the observed rates. A
difference between fingerprints alone cannot establish improvement.

To inspect repeated outcomes from a manually authored Make skill, use
`make_agent skills experience FINGERPRINT --skill NAME --target TARGET`.
Repeat the target option in invocation order for a multi-target call. This
reads completed trace evidence and returns row IDs for repeated outcomes.
Only managed numeric CSV revisions support generating a header-handling draft.
