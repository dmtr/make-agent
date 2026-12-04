---
type: testing
title: Test suite
description: How make-agent is tested — pytest layout with asyncio auto-mode, the opt-in --e2e marker, mocked httpx transports for provider/reasoning contracts, and the ruff lint/format conventions.
tags: [testing, pytest, mocking, e2e, ruff]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-8037e2358a2c4f9b2c722a11
    resource: repo://AGENTS.md
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-f0a6e7dc03522b2682f88655
    resource: repo://tests/conftest.py
  - id: openwiki-source-0fb0e2714fccef585a161efc
    resource: repo://tests/test_compact.py
  - id: openwiki-source-1769da48e701a08dbba08a0b
    resource: repo://tests/test_critical_issues.py
  - id: openwiki-source-ec4de8c11fb00f109dd22d51
    resource: repo://tests/test_reasoning.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Test suite

All tests live in `tests/` (flat, one module per subsystem, 573 collected at
the time of writing) and run with `uv run pytest`.

## Layout and conventions

- **pytest config** lives in `pyproject.toml`: `asyncio_mode = "auto"` (async
  test functions need no marker) and one custom marker:
  `e2e: end-to-end tests that call the real API (skipped by default; pass
  --e2e to run only these)`.
- **The e2e gate** (`tests/conftest.py`): `pytest_addoption` registers
  `--e2e`; `pytest_collection_modifyitems` attaches a skip marker to every
  `@pytest.mark.e2e` test when the flag is absent, and **selects only e2e
  tests** (deselecting the rest) when it is present. So `uv run pytest` never
  touches a network API; `uv run pytest --e2e` runs only the real-API tests.
- Fake agents/providers are constructed by pre-seeding `AgenticLoop._messages`
  or injecting a fake provider via `AgentConfig.provider` (see
  `_make_loop` in `test_compact.py`), keeping core tests hermetic.
- **Lint/format**: `uv run ruff check make_agent/` and
  `uv run ruff format make_agent/`; rule `E741` (ambiguous variable names)
  is ignored per `pyproject.toml`/`AGENTS.md`. Tests are linted alongside
  sources when contributing.

## Module map

| Module | Contract |
|---|---|
<!-- openwiki: broken internal link [/openwiki/skills/skill-format-and-parsing.md] link "/openwiki/skills/skill-format-and-parsing.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| `test_parser.py` (569 lines) | Makefile-subset grammar (see [Skill format and parsing](/openwiki/skills/skill-format-and-parsing.md)) |
| `test_reasoning.py` (912 lines) | Provider/reasoning wire contracts, mocked transports |
<!-- openwiki: broken internal link [/openwiki/memory/conversation-memory.md] link "/openwiki/memory/conversation-memory.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| `test_memory.py` (1074 lines) | SQLite/FTS5 store (see [Conversation memory](/openwiki/memory/conversation-memory.md)) |
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| `test_compact.py` | Compaction strategies and retry aborts (see [Context compaction](/openwiki/agent-core/context-compaction.md)) |
| `test_agent.py`, `test_middleware.py`, `test_bridge.py` | Manager, middleware chain, bridge queues |
| `test_agent_shell.py`, `test_user_messages.py`, `test_commands.py` | Shell events, history navigation, HTML export |
| `test_tools.py`, `test_builtin_tools.py`, `test_enabled_skills.py`, `test_trusted_skill.py`, `test_restricted_skills.py` | Tool dispatch, skill tools, trust/approval, command validation |
| `test_main.py`, `test_app_dirs.py`, `test_reasoning_cli.py`, `test_session_manager.py` | CLI wiring, path layout, effort resolution, startup preferences |
| `test_anthropic_context_limit.py`, `test_anthropic_tool_arguments.py` | Anthropic stream edge cases |
| `test_critical_issues.py` | Regression tests from code review: content-bound trust, tool failures as `is_error=True`, validate-before-make |

## The mocked-SDK approach

Provider and reasoning contracts are pinned **without network calls** by
injecting `httpx.MockTransport` handlers as the SDK clients' `http_client`
(`test_reasoning.py`): the fake handler receives the serialized request,
scripted responses (including raw SSE event streams) are replayed, and the
test asserts on the exact wire payload — effort fields sent unchanged,
adaptive thinking configuration, signed thinking replay across calls,
tool-argument continuation, output-limit stop reasons, and context-overflow
conversion. `monkeypatch.setenv` controls `*_BASE_URL` for passthrough-host
logic. Unit tests avoid SDK construction altogether with plain fake
providers and `AsyncMock`/`MagicMock` tool handlers.

What this buys: `AgenticLoop`'s OutputLimitError contract, compaction effort
selection, prompt-cache block placement, and `CustomEndpointEffortError`
conversion are all deterministic regression tests, not integration hopes.

## Opt-in e2e

- `test_local_gpt_oss_native_efforts_and_tool_continuation`
  (`@pytest.mark.e2e` in `test_reasoning.py`) runs against a **local
  llama.cpp** OpenAI-compatible server — no Anthropic credentials required:

  ```bash
  OPENAI_BASE_URL="http://localhost:8080" OPENAI_API_KEY=dummy \
    uv run pytest tests/test_reasoning.py --e2e -k local_gpt_oss -v
  ```

  It skips itself unless `OPENAI_BASE_URL` points at the local server.
- Real Claude API verification is a separate, manual activity requiring
  Anthropic credentials — not part of the automated suite.

## Running

```bash
uv run pytest                  # everything, e2e skipped
uv run pytest --e2e            # only the real-API (e2e) tests
uv run pytest tests/test_memory.py -q   # one module
```

Dependency management is via `uv` (`uv.lock` is committed; run `uv lock`
after changing `pyproject.toml`). The dev group includes `pytest`,
`pytest-asyncio`, `ruff`, and `ipdb`.
