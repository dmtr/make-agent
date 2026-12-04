---
type: subsystem
title: Reasoning effort configuration
description: The native reasoning-effort registry (reasoning.json), strict validation semantics, custom-endpoint passthrough for unknown models, per-project overrides, and how saved per-model preferences are resolved.
tags: [reasoning, effort, validation, custom-endpoints, configuration]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
  - id: openwiki-source-c2ba9b29909f4e9c0e127e21
    resource: repo://make_agent/provider/reasoning.json
  - id: openwiki-source-73973915022a0f5d6250a8d3
    resource: repo://make_agent/provider/reasoning.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Reasoning effort configuration

`make_agent/provider/reasoning.py` is an explicit, fail-closed registry of
which native effort levels each model supports. Its governing rule (module
docstring): *"an OpenAI-compatible API does not imply support for OpenAI's
complete set of effort levels. No level is approximated or mapped."*

## The capability registry (`reasoning.json`)

Two layers merge at lookup time, project overrides winning:

1. **Bundled** — `make_agent/provider/reasoning.json`, parsed at import time
   into `REASONING_CAPABILITIES`:
   - `anthropic/claude-haiku-5-5` and `anthropic/claude-opus-5-5`:
     `efforts = [low, medium, high, xhigh, max]` with
     `thinking_type = "adaptive"`;
   - `openai/gpt-oss-120b`: `efforts = [low, medium, high]`.
2. **Per-project** — `~/.make-agent/<slug>/makefile/reasoning.json`
   (`reasoning_config_path()`), parsed lazily and cached per path. Entries
   replace bundled ones by `(provider, model_id)` key. `check_reasoning_config()`
   loads and validates this file at CLI startup, before a session opens.

Registry keys are `provider/model`. The parser is strict: keys must use a
known provider, values may contain only `efforts` (non-empty, distinct,
drawn from the known effort vocabulary) and optionally `thinking_type`
(only `"adaptive"`, only for Anthropic); anything else raises `ValueError`
with the offending entry named. `model_id()` strips only the *actual* provider
prefix (never arbitrary path components).

**Effort order matters**: lists must be ordered lowest → highest because
`compaction_reasoning_effort()` takes `efforts[0]` as the low-effort level for
compaction summaries (see
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Context compaction](/openwiki/agent-core/context-compaction.md)).

## Effort semantics

- `REASONING_EFFORT_VALUES` — the CLI vocabulary: `auto`, `none`, `minimal`,
  `low`, `medium`, `high`, `xhigh`, `max`.
- **`auto`** (the `DEFAULT_REASONING_EFFORT`, also the legacy empty-string
  value) omits reasoning controls entirely and leaves model/server defaults in
  charge. It does *not* mean "high" or "no thinking".
- **Explicit levels are sent unchanged.** `validate_reasoning_effort` either
  returns the requested level or raises; unsupported levels for a registered
  model fail *before* the request, listing the supported choices. Unknown
  models with no passthrough likewise fail with a pointer to add the model to
  the project's `reasoning.json`.
- **Thinking configuration**: for Anthropic models with
  `thinking_type: "adaptive"`, an explicit effort also sends
  `thinking = {"type": "adaptive"}`; models without a `thinking_type` get
  effort controls only (their thinking configuration is left untouched).

`reasoning_kwargs()` turns the validated effort into provider-native controls
without ever altering token limits:

- OpenAI → `{"reasoning_effort": <effort>}`;
- Anthropic → `{"output_config": {"effort": <effort>}}` plus the optional
  `thinking` block.

Effort never increases `--max-tokens`: thinking and the visible reply share
the same output allowance, and exhausting it surfaces as `OutputLimitError`
<!-- openwiki: broken internal link [/openwiki/agent-core/conversation-loop.md] link "/openwiki/agent-core/conversation-loop.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
(see [Agentic conversation loop](/openwiki/agent-core/conversation-loop.md)).

## Custom-endpoint passthrough

`uses_effort_passthrough(model, provider, base_url)` allows explicit efforts
for *unknown* models only when **both** hold:

- the model carries the provider prefix (e.g. `anthropic/qwen3-6`), and is
  absent from the registry;
- the provider's `*_BASE_URL` points to a custom endpoint — an http(s) host
  other than `api.anthropic.com` / `api.openai.com`.

In passthrough mode the effort value is sent verbatim for the endpoint to
validate — no adaptive thinking is added, no approximation is made. If the
endpoint rejects it, the providers wrap the HTTP 400/422 as
`CustomEndpointEffortError` ("Try -e auto to use the endpoint default"),
which the CLI reports before exiting. Passthrough efforts are *not* persisted
as explicit preferences.

Typical use (from `README.md`):

```bash
ANTHROPIC_BASE_URL="http://localhost:9931" ANTHROPIC_API_KEY=dummy \
  uv run make_agent --model anthropic/qwen3-6 -e high
OPENAI_BASE_URL="http://localhost:8080" OPENAI_API_KEY=dummy \
  uv run make_agent --model openai/gpt-oss-120b --reasoning-effort high
```

## Saved preferences and CLI resolution

The CLI (`-e / --reasoning-effort`, choices = `REASONING_EFFORT_VALUES`)
resolves the effort at startup (see
<!-- openwiki: broken internal link [/openwiki/memory/session-preferences.md] link "/openwiki/memory/session-preferences.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Session preferences](/openwiki/memory/session-preferences.md)):

1. explicit `-e` → validated immediately (with passthrough detection) and
   saved as the model's preference (`reasoning_effort_explicit = true`);
2. no `-e` → `_resolve_saved_effort`: newest saved effort for the exact model
   (re-validated, invalid skipped), else the most recent explicit level from
   another model of the same provider, else `auto`.

## Compaction effort

`compaction_reasoning_effort()` deliberately decouples: compaction summaries
always use the model's *lowest* registered effort (`efforts[0]`, e.g. `low`),
independently of the main turn's effort, with their own fixed token budget.
Unknown models keep `auto` — inventing a level would violate strict validation.

## Testing

`tests/test_reasoning.py` (the second-largest module) pins the contracts with
mocked SDK transports: registry parsing/validation errors, passthrough host
checks, `reasoning_kwargs` shapes, effort-sent-unchanged wire assertions,
output-limit interactions, compaction effort selection, and signed-thinking
replay. `tests/test_reasoning_cli.py` covers CLI resolution and error
reporting. An opt-in e2e test (`--e2e -k local_gpt_oss`) exercises a local
GPT-OSS endpoint without Anthropic credentials.
