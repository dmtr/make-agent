---
type: subsystem
title: Agentic conversation loop
description: AgenticLoop's streaming turn engine — provider chunk accumulation, tool-call dispatch via blocking callbacks, per-request safety rails, output-limit semantics, and rate-limit retry behavior.
tags: [agent-loop, streaming, tool-calls, retries, safety-limits]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-760f0d74a645283526ba2df3
    resource: repo://make_agent/agent_core/constants.py
  - id: openwiki-source-d04c7800d89331d58a121752
    resource: repo://make_agent/agent_core/loop.py
  - id: openwiki-source-234047d385c36d15fd42a8e9
    resource: repo://make_agent/agent_shell/run.py
  - id: openwiki-source-f5fd24cb28728f5fbcca6e88
    resource: repo://make_agent/builtin_tools/skill_tools.py
  - id: openwiki-source-f18a3a08519844e0597c0ee5
    resource: repo://make_agent/provider/anthropic.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Agentic conversation loop

`AgenticLoop` (`make_agent/agent_core/loop.py`) is the conversation engine. It
owns the in-memory message history, drives the provider stream, executes tool
calls, and decides when a turn is finished. It communicates progress outward
through a callback-based protocol (`CallBack` objects yielded from an async
generator) which `AgentManager` translates into events — the loop itself never
touches storage or the UI.

## The callback protocol

`astream(user_input)` begins a turn and returns the loop as an async iterator.
Each yielded callback is a subclass of `CallBack`:

| Callback | Meaning | Blocking? |
|---|---|---|
| `TokenCallback` | Partial text token streamed from the LLM | No |
| `ToolCallback` | LLM requested a tool call | **Yes** — the loop awaits `set_response()` (via `wait()`) before continuing |
| `MessageCallback` | Final text response, no tool calls — terminal for the turn | No |
| `CompactCallback` | History was compacted due to context overflow | No |
| `UsageCallback` | Token usage for one model turn | No |

This is the seam where tool execution is delegated: `AgentManager._run_loop`
intercepts each `ToolCallback`, executes the tool through the
`ToolHandlerProtocol`, and calls `cb.set_response(output, is_error=...)` to
unblock the loop. The convenience wrapper `AgenticLoop.arun()` does the same
inline for scripts and tests and returns the final `MessageCallback` text.

## One model turn

`_run()` appends the user message, then loops over model calls:

1. **Snapshot** `self._messages` (so a context-overflow request can be rolled back —
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   see [Context compaction](/openwiki/agent-core/context-compaction.md)).
2. **Stream** `provider.astream(model, messages, tools, max_tokens, use_prompt_cache=..., reasoning_effort=...)`, folding the provider-neutral chunk types from
   folding the provider-neutral chunk types from
   `make_agent/provider/base.py`:
   - `TextDelta` → accumulate text and yield a `TokenCallback`;
   - `ToolCallStart` / `ToolCallDelta` → accumulate tool-call id/name/argument
     JSON by stream index;
   - `UsageDelta` → accumulate token usage (emitted as one `UsageCallback` per
     model turn);
   - `AssistantState` → opaque provider continuation state (e.g. Anthropic
     signed-thinking content blocks) stored on the assistant message as
     `_provider_state` for later replay;
   - `StreamEnd` → stop reason; `reason in ("length", "output_tokens")` marks an
     output-limited response;
   - `ContextExceededChunk` → context overflow; the turn falls back to the
     snapshot and compacts.
3. **Dispatch tools.** If the model requested tool calls: argument deltas that
   are empty/whitespace-only are normalized to `"{}"`; an assistant message with
   OpenAI-style `tool_calls` (plus `_provider_state` when present) is appended;
   each tool call is yielded as a `ToolCallback` and awaited. The tool result
   message (`{"role": "tool", "tool_call_id": ..., "content": ...}`) is
   appended, and the loop makes another model call.
4. **Finish.** A model response with no tool calls is appended as the assistant
   message and yielded as a terminal `MessageCallback`.

Malformed tool-call JSON never executes the tool: the loop appends a tool
message carrying the JSON error so the model can retry, and counts it toward
the repeated-failure rail (below).

## Per-request safety rails

All rails are constants in `agent_core/constants.py`, checked inside `_run`:

- `MAX_MODEL_TURNS_PER_REQUEST = 100` — model round-trips in one user turn.
- `MAX_TOOL_CALLS_PER_REQUEST = 256` — tool executions in one user turn.
- `MAX_RUN_SECONDS_PER_REQUEST = 900` — wall-clock budget for one turn.
- `MAX_REPEATED_FAILURES = 8` — if the *same* tool call (same name and
  arguments) fails this many times consecutively, a system message is injected
  telling the model to change approach, and the failure counter resets.

Each rail aborts the turn with `RuntimeError`.

## OutputLimitError contract

When the model response is truncated at `--max-tokens` (`StreamEnd.reason` of
`"length"` / `"output_tokens"`), the loop raises `OutputLimitError` **after**
appending any non-empty partial text as the assistant message. Tool calls from
an incomplete response are discarded — they are never executed. The error
carries `partial_content`; reasoning effort never increases the token
allowance, so thinking and the visible reply share `--max-tokens`
<!-- openwiki: broken internal link [/openwiki/providers/reasoning-effort.md] link "/openwiki/providers/reasoning-effort.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
(see [Reasoning effort configuration](/openwiki/providers/reasoning-effort.md)).
`AgentManager.astream_events` converts the exception into its post-stream
middleware bookkeeping and re-raises it to the consumer.

## Retries and timeouts

- **Rate limits** are retried inside the Anthropic provider
  (`AnthropicProvider._create_with_retry`): up to `MAX_RETRIES = 5` retries with
  `Retry-After` header precedence (`retry-after-ms` then `retry-after`) and
  exponential backoff capped at `BACKOFF_CAP = 60` seconds. The OpenAI SDK
  applies its own transport-level retries. Note that the CLI's
  `--max-retries` flag is plumbed through `run()` into `AgentConfig.max_retries`
  but is currently only stored there — the Anthropic provider uses its own
  module-level `MAX_RETRIES`, and the loop implements no retry of its own.
- **Tool timeout** (`DEFAULT_TOOL_TIMEOUT = 600s`) is not enforced by the loop
  itself: it is threaded from `AgentConfig`/`ToolHandler` into
  `execute_makefile_skill`, which wraps the `make` subprocess in
  `asyncio.wait_for` and returns a `ToolFailure` on expiry.
- **Tool output truncation** (`DEFAULT_MAX_TOOL_OUTPUT = 32000` characters,
  `0` = unlimited) is applied by the tool handler at execute time
  (`execute(..., max_tool_output)`) before the result is fed back to the model.

## Relationship map

- Upstream: `AgentManager` (and the shell bridge) consume callbacks — see
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  [Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md)
<!-- openwiki: broken internal link [/openwiki/architecture/bridge-and-events.md] link "/openwiki/architecture/bridge-and-events.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  and [Bridge protocol and agent events](/openwiki/architecture/bridge-and-events.md).
- Downstream: providers (`make_agent/provider/`) supply the stream chunks;
  the tool handler dispatches built-in and skill tools — see
<!-- openwiki: broken internal link [/openwiki/tools/tool-dispatch-and-builtin-tools.md] link "/openwiki/tools/tool-dispatch-and-builtin-tools.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  [Tool dispatch and built-in tools](/openwiki/tools/tool-dispatch-and-builtin-tools.md).
- The loop's constructor validates the reasoning effort up front and resolves
  the compaction effort via `compaction_reasoning_effort`, refusing to start a
  session whose effort is invalid for the model.

## Testing

`tests/test_agent.py` pins turn/tool/finish behavior with fake providers;
`tests/test_tools.py` covers tool-result plumbing through `arun`;
`tests/test_reasoning.py` exercises output-limit, tool-continuation, and
partial-content contracts with mocked SDK transports;
`tests/test_compact.py` covers the context-overflow path (see the
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[compaction page](/openwiki/agent-core/context-compaction.md)).
