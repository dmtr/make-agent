---
type: subsystem
title: Agent sessions and middleware
description: AgentManager session lifecycle, the checkpoint/resume mechanism, and the middleware chain through which SessionMiddleware persists user messages, replies, and token usage to memory.
tags: [sessions, middleware, persistence, checkpoints, token-usage]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-084beacc92bc8845d21d9fb9
    resource: repo://make_agent/agent_core/agent.py
  - id: openwiki-source-1b7de700d5bd516e033b78cd
    resource: repo://make_agent/agent_core/export.py
  - id: openwiki-source-6cca6065cf6f263cb939c72f
    resource: repo://make_agent/agent_core/middleware.py
  - id: openwiki-source-f57e9a3f9ab0b3905184cede
    resource: repo://make_agent/protocols.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Agent sessions and middleware

`AgentManager` (`make_agent/agent_core/agent.py`) owns the mapping from session
IDs to `AgenticLoop` instances and drives turns through a middleware chain.
Storage is deliberately outside the loop: everything that persists a turn —
messages, token usage, optional conversation checkpoints — flows through
`SessionMiddleware` after the event stream is exhausted.

## Session lifecycle

- `create_session(config)` picks the session ID from
  `config.session_id` or generates a fresh UUID (`AgentManager.get_session_id`).
  A session ID already in the registry is rejected (`ValueError`), and each CLI
  launch creates exactly one new session, so every CLI start is a new
  conversation. Missing sessions raise `SessionNotFoundError` on lookup.
- **Checkpoints (internal):** with `SessionMiddleware(checkpoints=True)`, the
  full conversation state (`AgenticLoop.conversation_state()`: model, reasoning
  effort, messages — including hidden provider continuation state) is saved
  after each turn and can be restored by `create_session(config, resume=True)`.
  Resuming requires the same raw model string, and `resume=True` on a session
  that has no checkpoint raises `SessionNotFoundError`. This path exists for
  internal callers only; per the project decision recorded in
  `docs/backlog/session-resume-semantics.md`, session restore is deliberately
  **not exposed in the CLI** (open refinements there: canonical model-ID
  comparison, system-prompt replay semantics for signed thinking, and effort
  precedence on resume).
- The session ID is persisted alongside stored messages and token usage, so
  memory queries (recent messages, search, `/stats`) are scoped to the launch
  that produced them.

## Turn execution

`astream_events(session_id, message)` builds the middleware chain around
`_stream_events_core`, iterates `AgentEvent`s, and then:

1. accumulates the final content (`DoneEvent`) and token usage (`UsageEvent`)
   into a `Response`;
2. calls `after_response(request, response)` on every middleware, innermost
   first;
3. re-raises `OutputLimitError` *after* the middleware bookkeeping if the
   response was truncated (see
<!-- openwiki: broken internal link [/openwiki/agent-core/conversation-loop.md] link "/openwiki/agent-core/conversation-loop.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Agentic conversation loop](/openwiki/agent-core/conversation-loop.md)).

`_run_loop` is where callbacks become events and tools actually execute:
`AgentManager` intercepts each `ToolCallback`, enforces the untrusted-skill
confirmation round-trip (`ConfirmEvent`), serializes skill-file writes behind
`AgentManager._skill_files_lock` (execute_skill, create_skill, write_file,
edit_file), rechecks skill trust/fingerprints at dispatch time, and calls
`tool_handler.execute(...)`, then `cb.set_response(...)` to unblock the loop.

The non-interactive helper `arun_agent()` drains the same event stream but
**auto-denies** any `ConfirmEvent` — with no interactive user to approve, an
untrusted skill gets a denial message instead of deadlocking the turn.

## Middleware design

`make_agent/agent_core/middleware.py` defines the chain contract:

- `Request(session_id, message)` enters the chain; the chain is built by
  `_build_chain()` wrapping `_stream_events_core` — the **first middleware in
  the list is innermost**.
- `MiddlewareBase.__call__(request, call_next)` returns an
  `AsyncIterator[AgentEvent]`; the default is a pass-through, so subclasses
  override only what they need.
- `after_response(request, response)` runs after the stream is exhausted —
  no-op in the base class.

`SessionMiddleware` is the single concrete middleware. Its `after_response`
persists, per turn:

- the user message: `memory.store(session_id, "user", message)`;
- the agent reply: `memory.store(session_id, "agent", response.content)`;
- token usage: `memory.record_token_usage(session_id, model, prompt_tokens, output_tokens)` — the cumulative input- and output-token counts — when a model reported usage;
- optionally the conversation checkpoint (`save_conversation`) when constructed
  with `checkpoints=True`.

It also powers `AgentManager.get_token_stats()` (`/stats` in the shell) by
delegating to `memory.get_session_stats(session_id)`. The chain talks to
storage only through `MemoryProtocol` (`make_agent/protocols.py`), so any
implementation satisfying the protocol — or a mock — can be substituted.

## What is persisted — and what is not

Only visible text is persisted and exported:

- Thinking/reasoning content lives in the provider continuation state
  (`_provider_state` on assistant messages) and is **excluded** from stored
  messages and from HTML export. `SessionMiddleware` stores only the final
  reply text; `_render_html` renders only `content` and tool calls.
- Full conversation checkpoints (which *do* contain hidden provider state) are
  saved only when the internal checkpoints mode is on; they are not part of the
  default CLI flow, which stores no full-history restore data.

<!-- openwiki: broken internal link [/openwiki/memory/conversation-memory.md] link "/openwiki/memory/conversation-memory.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
See [Conversation memory](/openwiki/memory/conversation-memory.md) for the
storage side.

## Testing

`tests/test_middleware.py` pins the middleware chain order, persistence calls,
and checkpoint save/load; `tests/test_session_manager.py` covers the
`UserSessionManager` startup-preference side (a separate mechanism — see
<!-- openwiki: broken internal link [/openwiki/memory/session-preferences.md] link "/openwiki/memory/session-preferences.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Session preferences](/openwiki/memory/session-preferences.md));
`tests/test_agent.py` covers `AgentManager` turn execution, confirm flows, and
error paths.
