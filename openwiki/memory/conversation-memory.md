---
type: subsystem
title: Conversation memory
description: The SQLite + FTS5 persistent store at ~/.make-agent/<slug>/makefile/memory.db — schema, message persistence per turn, sanitized keyword search, checkpoint storage, and the memory tools exposed to the model.
tags: [memory, sqlite, fts5, search, persistence]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-6cca6065cf6f263cb939c72f
    resource: repo://make_agent/agent_core/middleware.py
  - id: openwiki-source-761d562b23155932fbf9b73a
    resource: repo://make_agent/memory/memory.py
  - id: openwiki-source-c0980d2110996a036a087852
    resource: repo://make_agent/memory/tools.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Conversation memory

`make_agent/memory/memory.py` implements `Memory`, the SQLite-backed
conversation store. The database lives at
`~/.make-agent/<project-slug>/makefile/memory.db` (path from
`make_agent/app_dirs.py`, see
<!-- openwiki: broken internal link [/openwiki/cli/startup-and-configuration.md] link "/openwiki/cli/startup-and-configuration.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[CLI startup and configuration](/openwiki/cli/startup-and-configuration.md))
and is created lazily with its full schema on first use. The same database
also holds the startup-preference `sessions` table managed by
`UserSessionManager` (see
<!-- openwiki: broken internal link [/openwiki/memory/session-preferences.md] link "/openwiki/memory/session-preferences.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Session preferences](/openwiki/memory/session-preferences.md)).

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

## What gets stored, and when

`SessionMiddleware.after_response` (see
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md))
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
<!-- openwiki: broken internal link [/openwiki/tools/tool-dispatch-and-builtin-tools.md] link "/openwiki/tools/tool-dispatch-and-builtin-tools.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Tool dispatch and built-in tools](/openwiki/tools/tool-dispatch-and-builtin-tools.md)):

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
<!-- openwiki: broken internal link [/openwiki/shell/interactive-shell.md] link "/openwiki/shell/interactive-shell.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Interactive shell](/openwiki/shell/interactive-shell.md)), and
`get_session_stats(session_id)` aggregates a launch's token usage (input
sum, output sum, total, distinct model names) to power the `/stats` command.

## Testing

`tests/test_memory.py` (the largest test module) covers lazy schema creation,
migrations, store/search round-trips, sanitizer edge cases, date filtering,
checkpoint save/has/load, session stats, and the tool executor bindings.
