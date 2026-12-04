---
type: subsystem
title: Session preferences
description: How make-agent persists startup parameters per launch in memory.db's sessions table and recalls them on the next launch — last-session defaults and the per-model reasoning-effort resolution chain.
tags: [sessions, preferences, persistence, reasoning-effort, cli]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-ee8f26b22c25fedc3f5808ba
    resource: repo://docs/backlog/session-resume-semantics.md
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
  - id: openwiki-source-22e9235dee29a983a1d275e1
    resource: repo://make_agent/memory/session.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Session preferences

`UserSessionManager` (`make_agent/memory/session.py`) records one row per CLI
launch in the same `memory.db` used by conversation memory (see
<!-- openwiki: broken internal link [/openwiki/memory/conversation-memory.md] link "/openwiki/memory/conversation-memory.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Conversation memory](/openwiki/memory/conversation-memory.md)). The CLI uses
it for two things: recalling last-session defaults on startup, and remembering
per-model reasoning-effort choices.

## The `sessions` table

```
sessions(
  id          INTEGER PRIMARY KEY,
  session_id  TEXT NOT NULL UNIQUE,
  started_at  TEXT DEFAULT now (UTC),
  ended_at    TEXT,            -- NULL until the session ends
  model       TEXT NOT NULL,
  params_json TEXT NOT NULL    -- JSON blob of other CLI/AgentConfig params
)
```

`params_json` stores whatever the caller passes — the schema is open and
unknown keys are ignored on read, so it stays forward-compatible as flags are
added. The CLI currently persists `reasoning_effort`,
`reasoning_effort_explicit`, the max-tokens limit, `max_tool_output`,
`tool_timeout`, and `use_prompt_cache`. (The module docstring also lists
`skills_dir`/`enabled_skills`/`trusted_skills`/`disabled_builtin_tools` as
candidates, but `_cmd_run` does not save them today.)

## API

| Method | Purpose |
|---|---|
| `save_session_params(session_id, model, params)` | Insert/replace the launch's row (idempotent on duplicate `session_id`, resetting `ended_at` to NULL) |
| `update_session_ended(session_id)` | Stamp `ended_at` with the current UTC time; safe no-op if the row is missing |
| `get_last_session_params() -> dict \| None` | Most recently *started* session's `model` plus parsed `params_json`; `None` on an empty table |
| `iter_reasoning_preferences()` | Yield `(model, effort, explicit)` tuples, newest first, from every session that stored a `reasoning_effort`; `explicit` is true only when `reasoning_effort_explicit` was set (passthrough efforts are not stored as explicit) |
| `close()` | Close the lazily-opened SQLite connection |

## Startup flow in the CLI

`main.py::_cmd_run` (see
<!-- openwiki: broken internal link [/openwiki/cli/startup-and-configuration.md] link "/openwiki/cli/startup-and-configuration.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[CLI startup and configuration](/openwiki/cli/startup-and-configuration.md)):

1. Opens a `UserSessionManager` on the mode's `memory.db`.
2. Calls `get_last_session_params()`; if a previous launch exists, computes
   which flags the user actually passed by mapping every `-`-prefixed
   `sys.argv` token to its argparse dest (`_dest_from_option`, handling both
   `--flag value` and `--flag=value`) and applies `_apply_last_session_defaults`:
   `model`, max-tokens, `max_tool_output`, `tool_timeout`, and `prompt_cache`
   are overwritten from the saved values **only** when the corresponding flag
   was absent from the command line.
3. If `--model` is still unset after that, the CLI exits
   (`--model is required (no previous session found)`).
4. Persists the *resolved* values under a fresh UUID session ID, marking the
   effort explicit only when `-e` was passed with a concrete level (not `auto`,
   not custom-endpoint passthrough).
5. On exit — normal, error, or `KeyboardInterrupt` — a `finally` block calls
   `update_session_ended` and `close`, so the row always records the end time.

## Reasoning-effort resolution chain

When `-e` is not passed, `_resolve_saved_effort(model, sessions)` walks
`iter_reasoning_preferences()` newest-first and returns:

1. the saved effort for the **exact same model ID** (after provider/model-id
   normalization and re-validation against current capabilities — invalid
   saved levels are skipped rather than failing);
2. otherwise the most recent **explicit** choice from another model of the
   **same provider** (this is the "provider-level preference");
3. otherwise `DEFAULT_REASONING_EFFORT` (`auto`).

An explicit `-e` is validated immediately and saved as the new preference for
that model — so the next launch without `-e` picks it up at step 1.
Custom-endpoint passthrough efforts are validated but deliberately not
persisted as explicit preferences. Details of the capability registry itself
<!-- openwiki: broken internal link [/openwiki/providers/reasoning-effort.md] link "/openwiki/providers/reasoning-effort.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
are in [Reasoning effort configuration](/openwiki/providers/reasoning-effort.md).

## Relationship to conversation restore

The `sessions` table stores **startup parameters**, not conversation history.
Session IDs are persisted on messages (via `SessionMiddleware`) and on session
rows, but the CLI intentionally exposes no conversation-restore command —
per the project decision and `docs/backlog/session-resume-semantics.md`,
session restore remains an internal `AgentManager` capability (see
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md)).
Each CLI launch is a new conversation that simply *inherits configuration*
from the last one.

## Testing

`tests/test_session_manager.py` covers save/update/get round-trips,
idempotent re-saves, ended-stamping, JSON tolerance (corrupt blobs are
skipped), newest-first preference iteration, and explicit-flag semantics;
`tests/test_reasoning_cli.py` and `tests/test_main.py` cover the CLI-side
default application and effort resolution.
