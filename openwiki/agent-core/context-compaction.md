---
type: subsystem
title: Context compaction
description: How the agent reacts when a model request exceeds the context window — snapshot-and-retry with summarize-based compaction, bounded attempts, and preserved in-progress turns.
tags: [compaction, context-window, retry, summarization, agent-loop]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-760f0d74a645283526ba2df3
    resource: repo://make_agent/agent_core/constants.py
  - id: openwiki-source-d04c7800d89331d58a121752
    resource: repo://make_agent/agent_core/loop.py
  - id: openwiki-source-f18a3a08519844e0597c0ee5
    resource: repo://make_agent/provider/anthropic.py
  - id: openwiki-source-73973915022a0f5d6250a8d3
    resource: repo://make_agent/provider/reasoning.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Context compaction

When a provider reports that the conversation no longer fits in the model's
context window, `AgenticLoop` compacts the in-memory history and retries the
request instead of failing. Compaction is **reactive** (triggered by the
provider's overflow signal during a turn) and **summarize-based**: prior turns
are replaced by LLM-generated summaries while the current turn is kept
verbatim. A bounded number of attempts is made before the request is aborted.

> **Note:** the `--compact-mode` flag documented in `README.md` (choosing
> between `drop` and `summarize`) does not exist in the current CLI. The
> drop policy survives only as the `AgenticLoop.compact_history()` method,
> which is no longer part of the live overflow path. `docs/auto-compact-fix-plan.md`
> describes an older design (proactive token-threshold triggers in
> `AgentManager`) that has since been simplified into the loop-only flow below.

## Trigger: provider overflow signal

Providers do not raise on a context overflow. The provider stream emits a
`ContextExceededChunk`, which the loop treats as an in-band signal. In
`AgenticLoop._run`:

1. Before every model call the loop takes a **snapshot** of
   `self._messages`, so any partial streaming state from the doomed request
   can be discarded.
2. If `ContextExceededChunk` arrives, the loop abandons the response
   accumulation, restores the snapshot, and calls `self._smart_compact()`.
3. If compaction drops nothing (`dropped == 0`), the turn aborts with
   `RuntimeError("aborted: context window exceeded and no messages can be compacted")` —
   there is nothing left to shrink (e.g. a single short turn).
4. Otherwise the loop retries the request. At most `MAX_COMPACT_RETRIES = 3`
   compaction attempts are made per turn; a further overflow aborts with
   `RuntimeError("aborted: context window exceeded after 3 compact attempts")`.

The compaction result is surfaced to consumers as a
`CompactCallback(attempt, messages_dropped, turns_kept)` from the loop, which
`AgentManager._run_loop` translates to a `CompactEvent`, and the shell bridge
to a `HistoryCompacted` shell event. The interactive shell shows a
compaction notice but keeps the streaming status alive, since the turn is
still in progress.

## The summarize strategy (`_smart_compact`)

`_smart_compact()` splits non-system messages into turns (a turn starts at
each `user` message and includes its assistant/tool messages) and then:

- **Normal case (multiple turns):** all turns except the last are summarized
  concurrently (capped at `MAX_COMPACT_PARALLEL_SUMMARIES = 4` via an
  `asyncio.Semaphore`), combined into one `system` message
  (`"Prior conversation summary:"` followed by `Turn N: …` lines), and
  prepended before the *current* turn, which is kept verbatim. The current
  turn's text and tool exchanges therefore survive byte-for-byte.
- **Single-turn case:** when only one turn exists but it has accumulated
  tool calls, the turn is summarized into a `"Prior work summary:"` system
  message and the history restarts from the original user message — giving
  the agent a fresh attempt with knowledge of work already done. A
  single-turn history with no tool calls has nothing to compact and returns
  `(0, 0)`.
- **Idempotency:** previously injected summary messages are recognized by
  their sentinel prefixes (`"Prior conversation summary:"` /
  `"Prior work summary:"`) and stripped before each compaction, so repeated
  compactions replace the old summary instead of stacking nested ones.
- **Thinking invalidation:** retained messages are passed through
  `strip_invalidated_thinking()` (from `make_agent.provider.anthropic`), which
  removes Anthropic `thinking`/`redacted_thinking` blocks whose signature was
  invalidated by the rewritten history prefix. A thinking-only assistant
  message is dropped entirely, since the API has nothing left to replay.

## Summarization calls

Each turn is summarized by a dedicated provider call (`_summarize_turn`) with
a one-paragraph-summary prompt built from the turn's user, assistant (with
tool-call names), and truncated tool-result lines. Constraints:

- **Effort:** compaction uses the *lowest* native effort registered for the
  model in `reasoning.json` (`compaction_reasoning_effort`), independent of
  the main turn's `--reasoning-effort`. Unknown models keep reasoning controls
  unset rather than inventing a level. See
<!-- openwiki: broken internal link [/openwiki/providers/reasoning-effort.md] link "/openwiki/providers/reasoning-effort.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  [Reasoning effort configuration](/openwiki/providers/reasoning-effort.md).
- **Token budget:** summaries are generated with the escalating budget
  sequence `COMPACT_SUMMARY_TOKEN_BUDGETS = (512, 4096)`. A `length` stop
  reason retries with the next budget; exhausting the sequence fails
  compaction.
- **Fail-closed:** an empty summary, a context overflow during the summary
  call, or an unexpected stop reason raises `RuntimeError` **without replacing
  the history** — a failed compaction never corrupts the conversation.

## The residual drop policy (`compact_history`)

`compact_history()` implements the older *drop* strategy: keep the last 2
turns when more than 2 exist, else the last 1; system messages are never
touched; return `(0, len(turns))` when there is one turn or none. It is
retained as public API (covered directly in `tests/test_compact.py`, mocked in
`tests/test_middleware.py`) but is not called by the overflow path.

## Testing

`tests/test_compact.py` pins the contract with fake providers: `ContextExceededChunk`
followed by success (compact-and-retry), the `MAX_COMPACT_RETRIES` abort, the
`dropped == 0` abort, system-message preservation, `_smart_compact` turn
splitting/replacement, summary stacking prevention, and the single-turn
restart. `tests/test_reasoning.py` additionally asserts that compaction calls
use the low effort and that `usage` accounting excludes compaction calls.
