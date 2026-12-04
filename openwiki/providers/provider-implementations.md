---
type: subsystem
title: LLM providers
description: The provider abstraction — provider-neutral stream chunks, model-string routing, the Anthropic wire-format translator with prompt caching and thinking replay, and the OpenAI pass-through implementation.
tags: [providers, anthropic, openai, streaming, wire-format]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-5d12b7131491047cb359a55f
    resource: repo://make_agent/provider/__init__.py
  - id: openwiki-source-f18a3a08519844e0597c0ee5
    resource: repo://make_agent/provider/anthropic.py
  - id: openwiki-source-e48382143da0b58516e3f64e
    resource: repo://make_agent/provider/base.py
  - id: openwiki-source-7053757006ca893601febec2
    resource: repo://make_agent/provider/openai.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# LLM providers

`make_agent/provider/` isolates all LLM wire-protocol code behind one
interface. The rest of the system — `AgenticLoop`, `AgentManager`, memory,
shell — works exclusively with OpenAI-style message dicts and the
provider-neutral chunk types defined in `provider/base.py`.

## Model routing

`provider_name_for(model)` routes by lower-cased model string, without
creating an SDK client:

- `openai/` prefix, or `gpt` / `o1` / `o3` / `o4` appearing in the name →
  `OpenAIProvider`;
- `anthropic/` prefix, or `claude` in the name → `AnthropicProvider`;
- anything else → `NotImplementedError` (the CLI requires an explicit
  provider prefix for unknown models, e.g. `anthropic/qwen3-6` against a
  custom base URL).

`provider_for(model)` instantiates the matching provider; both
implementations construct their SDK client from ambient environment
variables (`ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL`,
`OPENAI_API_KEY`/`OPENAI_BASE_URL`). Tests can inject a fake via
`AgentConfig.provider`, bypassing routing entirely.

## The stream contract (`provider/base.py`)

`Provider.astream(model, messages, tools, <token limit>, use_prompt_cache,
reasoning_effort)` yields a normalized stream of `StreamChunk` variants:

| Chunk | Meaning |
|---|---|
| `TextDelta(text)` | Streamed text token |
| `ToolCallStart(index, id, name)` | A tool call begins |
| `ToolCallDelta(index, args_delta)` | Incremental tool-argument JSON |
| `UsageDelta(prompt_tokens, output_tokens)` | Token usage (may be split across a call: input at start, output at end) |
| `AssistantState(provider, data)` | Opaque JSON-serializable continuation state; never a UI event |
| `StreamEnd(reason)` | Stop reason, including output-budget exhaustion (`"length"` / `"max_tokens"`) |
| `ContextExceededChunk` | Context-window overflow signaled in-band instead of by exception |

Two helpers classify exceptions for providers that raise instead of
signaling in-stream: `is_context_exceeded` (HTTP 400 with context-overflow
wording) and `is_corrupt_message_history` (HTTP 400 with a tool-call parse
failure). Both providers convert caught context-limit exceptions into
`ContextExceededChunk`, which the loop turns into compaction-and-retry (see
<!-- openwiki: broken internal link [/openwiki/agent-core/conversation-loop.md] link "/openwiki/agent-core/conversation-loop.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Agentic conversation loop](/openwiki/agent-core/conversation-loop.md) and
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Context compaction](/openwiki/agent-core/context-compaction.md)).

## AnthropicProvider

The docstring states the rule: *"Translates OpenAI-style message dicts to
Anthropic wire format at the call boundary."*

**Request translation** (`_openai_messages_to_anthropic`):

- system messages are extracted and joined into the top-level `system`
  parameter (text blocks);
- assistant `tool_calls` become `tool_use` blocks; `tool` role messages
  become `tool_result` blocks, with **consecutive tool results merged into a
  single user message** as Anthropic requires;
- an assistant message carrying native `_provider_state` (from
  `AssistantState(provider="anthropic")`) is replayed block-for-block —
  including signed and redacted thinking — never reconstructed from text;
- tool schemas convert from OpenAI `function` form to Anthropic
  `input_schema` form.

**Prompt caching** — with `use_prompt_cache=True` (CLI `--prompt-cache`) and a
non-empty system prompt, the system text is sent as a single
`cache_control: ephemeral` block, enabling Anthropic system-prompt caching.

**Streaming** — the SDK event stream is folded into chunks: text deltas, tool
input-JSON deltas (with blank leading fragments withheld until real content
arrives, then forwarded unchanged), thinking/signature deltas accumulated
into the block, and usage split between `message_start` (input tokens) and
`message_delta` (output tokens). A `model_context_window_exceeded` stop
reason becomes `ContextExceededChunk`. At stream end, accumulated content
blocks are emitted as `AssistantState` so signed thinking can be replayed on
the next call; if streamed JSON arguments fail to parse, the block keeps an
empty `input` so the native history stays replayable while the loop reports
the malformed arguments to the model.

**Rate limits** — `_create_with_retry` retries `RateLimitError` up to
`MAX_RETRIES = 5`, preferring `Retry-After` headers (`retry-after-ms`, then
`retry-after`) and falling back to exponential backoff capped at
`BACKOFF_CAP = 60`s. (The `--max-retries` CLI flag is stored on `AgentConfig`
but does not reach this constant; see
<!-- openwiki: broken internal link [/openwiki/agent-core/conversation-loop.md] link "/openwiki/agent-core/conversation-loop.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Agentic conversation loop](/openwiki/agent-core/conversation-loop.md).)

**Compaction interplay** — `strip_invalidated_thinking` removes
thinking blocks whose signature was invalidated by a rewritten history
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
prefix (see [Context compaction](/openwiki/agent-core/context-compaction.md)).

## OpenAIProvider

Messages are already in OpenAI format, so this provider passes them through
with minimal translation:

- `_wire_messages` strips all underscore-prefixed private keys (like
  `_provider_state`) and re-inlines native state only when it belongs to
  this provider (`provider == "openai"`);
- `stream_options={"include_usage": True}` yields a `UsageDelta` when the
  final usage chunk arrives;
- `delta.reasoning_content` (e.g. GPT-OSS thinking) is accumulated silently
  and returned as `AssistantState(provider="openai")` at stream end — never
  surfaced as text tokens;
- tool-call deltas map directly to `ToolCallStart`/`ToolCallDelta`;
  `finish_reason` becomes `StreamEnd`.

It mirrors the Anthropic provider's rate-limit retry (same
`MAX_RETRIES`/`BACKOFF_CAP`/Retry-After logic) and the same in-band
context-exceeded and custom-endpoint effort-error conversion.

Both providers accept `reasoning_kwargs(...)` from
<!-- openwiki: broken internal link [/openwiki/providers/reasoning-effort.md] link "/openwiki/providers/reasoning-effort.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Reasoning effort configuration](/openwiki/providers/reasoning-effort.md)
to attach native effort controls (or custom-endpoint passthrough values) to
the request.

## Behavioral contract in tests

- `tests/test_anthropic_context_limit.py` — context-overflow detection and
  conversion to `ContextExceededChunk`.
- `tests/test_anthropic_tool_arguments.py` — streamed tool-argument
  accumulation, blank-prefix withholding, malformed-JSON fallback.
- `tests/test_reasoning.py` — mocked-transport contracts: signed thinking
  replay, tool continuation, output limits, checkpoint resume, compaction
  effort selection.
