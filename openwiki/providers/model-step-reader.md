---
type: subsystem
title: Model step reader
description: The shared pull-driven model-step reader (stream_step/read_step, StepResult/StepToolCall) that assembles one provider response with raw tool-call arguments and usage, without dispatching tools or retaining history.
tags: [streaming, provider, model-step, pull-driven, development-api]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-881c51995cf58f46c3d91737
    resource: repo://make_agent/provider/step.py
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Model step reader

`make_agent/provider/step.py` is the single place where a provider stream is
assembled into **one model step**. Neither entry point dispatches tools,
retains conversation history, or imposes conversation policy — argument
validation, stop-reason and limit handling are all **consumer policy**. This
makes it the reusable seam between the raw provider wire streams
([provider implementations](provider-implementations.md)) and every runtime
that consumes them: `AgentManager`/`AgenticLoop` in the CLI
([agentic conversation loop](../agent-core/conversation-loop.md)) and
downstream applications adopting the runtime without the Makefile policy.

## Data model

- **`StepToolCall`** — an assembled call with byte-for-byte, unparsed
  `arguments` text (`id`, `name`, `arguments`). Raw arguments — even empty or
  malformed JSON — are passed through untouched; the consumer decides whether
  and how to parse them.
- **`StepResult`** — the completed response, or a flagged partial/invalid
  stream: `content`, `tool_calls` (ordered by stream index), `input_tokens` /
  `output_tokens` (summed `UsageDelta`s), `stop_reason`, `provider_state`
  (opaque continuation state captured from `AssistantState`, last one wins),
  `output_limited`, `context_exceeded`, and `stream_error`.

## `stream_step` — pull-driven streaming

```python
stream_step(provider, model, messages, tools, max_tokens, *,
            use_prompt_cache=False, reasoning_effort="auto")
    -> AsyncIterator[TextDelta | StepResult]
```

Yields prose as pulled by the consumer (`TextDelta`), then **exactly one
terminal `StepResult`**. There is no background reader: pausing the consumer
pauses the provider reads, so backpressure flows end-to-end. Consumers that
stop early should close the iterator (`aclose`).

The reader folds the provider-neutral chunk vocabulary
(`make_agent/provider/base.py`):

- `TextDelta` → appended to the content and re-yielded.
- `AssistantState` → captured as `provider_state` (last wins).
- `StreamEnd` → records `stop_reason`; a reason conflicting with an earlier
  one flags `stream_error("Conflicting stop reasons in provider stream")`.
  `reason in OUTPUT_LIMIT_REASONS = ("length", "max_tokens")` sets
  `output_limited`.
- `ContextExceededChunk` → sets `context_exceeded` and **ends consumption**
  (the loop uses this to trigger compaction); the provider stream is still
  closed in the `finally`.
- `ToolCallStart` → begins a call; a duplicate index or ID flags
  `stream_error("Duplicate tool-call index or ID in provider stream")` — but
  every proposal is kept, sorted stably by index, so even invalid duplicate
  indices preserve the stream's proposals.
- `ToolCallDelta` → appends to the active call's raw arguments; a delta
  without a prior start flags
  `stream_error("Tool arguments arrived before a tool-call start")`.
- `UsageDelta` → accumulates token counts.

The provider stream's `aclose()` (when present) is awaited in a `finally`, so
cleanup runs even when consumption ends early on overflow or an exception.

## `read_step` — collect synchronously

```python
read_step(provider, model, messages, tools, max_tokens, *,
          use_prompt_cache=False, reasoning_effort="auto",
          on_token=None) -> StepResult
```

Collects one step and returns the `StepResult`, optionally forwarding each
`TextDelta`'s text to a synchronous `on_token` callback. Provider and
callback exceptions propagate **after** stream cleanup; a run that somehow
ends without a result raises `RuntimeError`.

## Consumers and policy

- `AgenticLoop._run` consumes `stream_step` per model call: it yields a
  `TokenCallback` per `TextDelta`, raises `RuntimeError(result.stream_error)`
  on malformed streams, treats `context_exceeded` as the compaction trigger,
  treats `output_limited` as the `OutputLimitError` truncation trigger, and
  owns all JSON argument parsing (`json.loads`, with malformed arguments fed
  back as a tool error message).
- Empty/whitespace-only argument strings are preserved by the reader; the
  loop normalizes them to `"{}"` before parsing.

## Development-API status

`stream_step`, `read_step`, `StepResult`, and `StepToolCall` are re-exported
from `make_agent.provider` and documented in the README under
"Reusable model runtime and terminal shell (development APIs)". They live in
the development checkout and require a **shared-library release** before
downstream applications can depend on them from PyPI.

## Testing

`tests/test_provider_step.py` pins the assembly contract with fake streams:
byte-for-byte fragmented argument assembly, stable index ordering,
empty/whitespace arguments preserved, malformed-stream flags (delta before
start, conflicting starts/stop reasons), usage summation, provider-state
capture, output-limit flagging (`length`/`max_tokens` vs normal stop),
context-exceeded early stop, and parameter forwarding.
`tests/test_step_cleanup.py` pins the cleanup contract: overflow closes the
stream before returning, provider/callback errors still close the stream,
and reader cancellation waits for stream cleanup (including when the
existing loop's cancellation or generator close tears down the reader).
