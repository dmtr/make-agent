---
type: architecture
title: Architecture overview
description: The major systems of make-agent and the end-to-end journey of a user message — CLI, interactive shell, shell backend, bridge, AgentManager, AgenticLoop, model step reader, providers, tool dispatch, and persistence.
tags: [architecture, data-flow, layers, overview]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-e84e669e4b7fdc5cfca53e84
    resource: repo://make_agent/agent_core/__init__.py
  - id: openwiki-source-760f0d74a645283526ba2df3
    resource: repo://make_agent/agent_core/constants.py
  - id: openwiki-source-d04c7800d89331d58a121752
    resource: repo://make_agent/agent_core/loop.py
  - id: openwiki-source-234047d385c36d15fd42a8e9
    resource: repo://make_agent/agent_shell/run.py
  - id: openwiki-source-abc846433b8894b539215b8a
    resource: repo://make_agent/builtin_tools/__init__.py
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
  - id: openwiki-source-f57e9a3f9ab0b3905184cede
    resource: repo://make_agent/protocols.py
  - id: openwiki-source-f18a3a08519844e0597c0ee5
    resource: repo://make_agent/provider/anthropic.py
  - id: openwiki-source-7053757006ca893601febec2
    resource: repo://make_agent/provider/openai.py
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Architecture overview

`make-agent` is a single Python package (`make_agent`) exposing one CLI entry
point (`make_agent = make_agent.main:main`, default subcommand `run`). It is
an LLM agent whose extensibility comes from **Makefile skills**: directories
containing a `skill.mk` file, exposed to the model as tools.

## Layer map

| Layer | Modules | Responsibility |
|---|---|---|
| CLI | `main.py`, `app_dirs.py` | Argument parsing, system-prompt discovery, per-project `~/.make-agent/<slug>/` layout, logging |
| Shell | `agent_shell/` (`run.py`, `shell.py`, `backend.py`, `user_messages.py`) | prompt_toolkit full-screen REPL; one-shot `--prompt` mode; `ShellBackend` protocol + `ManagerShellBackend` default adapter |
| Bridge | `agent_core/bridge.py` | Typed asyncio queues (`ShellCommand` in, `ShellEvent` out) and the generic cancellation-safe `run_shell_bridge` worker |
| Manager | `agent_core/agent.py`, `middleware.py`, `events.py`, `export.py` | Session lifecycle, tool execution + skill approvals, middleware chain, HTML export |
| Loop | `agent_core/loop.py`, `constants.py` | Streaming conversation engine, per-request rails, compaction |
| Providers | `provider/` (`base.py`, `step.py`, `anthropic.py`, `openai.py`, `reasoning.py`) | LLM wire protocols, rate-limit retry, reasoning-effort registry, and the shared pull-driven model step reader |
| Tools | `tool_handler/` (`handler.py`, `runner.py`), `builtin_tools/` | Tool schemas + dispatch; skill and file tools |
| Skills | `parser.py`, `templates/makefile/SYSTEM.md` | Makefile subset parser, skill discovery, default system prompt |
| Memory | `memory/` (`memory.py`, `session.py`, `tools.py`) | SQLite + FTS5 conversation store, memory tools, startup preferences |

The whole public surface of the core is re-exported from
`make_agent/agent_core/__init__.py` (manager, loop, config, bridge types,
events, middleware, constants, the generic `run_shell_bridge` worker).
`make_agent/agent_shell/__init__.py` re-exports `MakeAgentShell`, `run`, and
the backend types; `make_agent/provider/__init__.py` re-exports the provider
protocol, the chunk vocabulary, and the step reader (`stream_step`,
`read_step`, `StepResult`, `StepToolCall`).

## End-to-end flow of a user message

1. **Entry** — `main.py::_cmd_run` builds `AgentConfig`, a `Memory` (SQLite)
   and a `ToolHandler`, then calls `agent_shell.run.run(...)`, which creates
   an `AgentManager` with a `SessionMiddleware` and one session per launch.
   See [CLI startup and configuration](../cli/startup-and-configuration.md).
2. **Input** — in interactive mode the shell composes a message and enqueues
   `StartTurn` on the command queue through its
<!-- openwiki: broken internal link [backend-protocol.md] file "backend-protocol.md" does not exist. Fix the href or restore the target, then delete this comment. -->
   [shell backend](backend-protocol.md) (`ManagerShellBackend` wraps the
   manager by default; the shell itself never touches `AgentManager`);
   with `--prompt`/`--prompt-file` the shell sends a single turn and exits.
   See [Interactive shell](../shell/interactive-shell.md).
3. **Bridge** — the generic `run_shell_bridge` worker (bound to a
   `turn_stream` callable) drives one active turn as a task, translates
   `AgentEvent`s into `ShellEvent`s on the event queue, and closes turn
   streams before publishing terminal events. See
   [Bridge protocol and agent events](bridge-and-events.md).
4. **Manager** — `astream_events` runs the middleware chain around
   `_run_loop`, which converts the loop's callbacks into `AgentEvent`s,
   executes tool calls through `ToolHandlerProtocol`, and handles untrusted
   skill approvals. See
   [Agent sessions and middleware](../agent-core/sessions-and-middleware.md).
5. **Loop** — `AgenticLoop._run` appends the user message, consumes model
   steps from the shared [model step reader](../providers/model-step-reader.md)
   (`stream_step`), accumulates text/tool-call chunks, executes tools
   (awaiting each `ToolCallback`), and loops until a final tool-free
   response, subject to per-request rails. See
   [Agentic conversation loop](../agent-core/conversation-loop.md).
6. **Providers** — `provider_for(model)` picks `AnthropicProvider` or
   `OpenAIProvider` based on the model string; the stream is normalized to
   provider-neutral chunks (`TextDelta`, `ToolCallStart`, `ToolCallDelta`,
   `UsageDelta`, `AssistantState`, `StreamEnd`, `ContextExceededChunk`), which
   the step reader folds into a `StepResult`. See
   [LLM providers](../providers/provider-implementations.md).
7. **Tools** — `ToolHandler.execute` dispatches to built-in executors (skill
   tools, sandboxed file tools, memory tools); `execute_skill` runs a make
   subprocess. See
   [Tool dispatch and built-in tools](../tools/tool-dispatch-and-builtin-tools.md)
   and [Skill execution and trust](../skills/skill-execution-and-trust.md).
8. **Persistence** — after the stream, `SessionMiddleware.after_response`
   stores the user message, reply text, and token usage in `memory.db`; the
   shell renders `TokenEmitted`/`ToolStarted`/… into its panes.

## The message-dict lingua franca

Internally, conversation history is a list of **OpenAI-style message dicts**
(`role`/`content`, `tool_calls`, `tool` role with `tool_call_id`). The Anthropic
provider translates at the call boundary (`_openai_messages_to_anthropic`):
system messages become the `system` parameter, tool calls become `tool_use`
blocks, consecutive tool results merge into one user message, and assistant
native content blocks are replayed from hidden `_provider_state` so signed
thinking survives verbatim. The OpenAI provider passes messages through with
minimal translation. Nothing else in the codebase is provider-specific.

## The structural seams

`make_agent/protocols.py` defines the two interfaces the core depends on:

- `MemoryProtocol` — `store`, `record_token_usage`, `get_session_stats`,
  `save_conversation`/`has_conversation`/`load_conversation`; implemented by
  `Memory` (SQLite) and consumed by `SessionMiddleware`.
- `ToolHandlerProtocol` — `tool_names`, `llm_tool_kwargs`, `execute`,
  `get_tool_result`, `is_skill_trusted`; implemented by `ToolHandler` and
  consumed by `Agent`/`AgentManager`/`AgenticLoop`.

Because these are structural (Protocol) types, the concrete classes can be
swapped or mocked without inheritance — both are heavily mocked in the test
suite. The provider seam is the `Provider` protocol (`provider/base.py`),
also swappable (tests inject fake providers via `AgentConfig.provider`);
the shell seam is the `ShellBackend` protocol (`agent_shell/backend.py`).

## Cross-cutting operational limits

`agent_core/constants.py` centralizes the turn-budget and compaction knobs
used across layers:

| Constant | Default | Enforced in |
|---|---|---|
| `DEFAULT_MAX_RETRIES` | 5 | plumbed via `AgentConfig` (provider-level retry uses its own cap) |
| `DEFAULT_TOOL_TIMEOUT` | 600 s | `execute_skill` subprocess via `asyncio.wait_for` |
| `DEFAULT_MAX_TOOL_OUTPUT` | 32000 chars (`0` = unlimited) | tool handler result truncation |
| `DEFAULT_MAX_TOKENS` | 4096 | per-response output budget |
| `DEFAULT_REASONING_EFFORT` | `auto` | reasoning registry default |
| `MAX_MODEL_TURNS_PER_REQUEST` | 100 | loop rail |
| `MAX_TOOL_CALLS_PER_REQUEST` | 256 | loop rail |
| `MAX_RUN_SECONDS_PER_REQUEST` | 900 | loop rail |
| `MAX_REPEATED_FAILURES` | 8 | loop rail (identical failing tool calls) |
| `MAX_COMPACT_RETRIES` | 3 | context-overflow retries |
| `COMPACT_SUMMARY_TOKEN_BUDGETS` | (512, 4096) | compaction summary budgets |

See [Context compaction](../agent-core/context-compaction.md) for how
these interact on the overflow path.

## Extension seams

- **Skills** — drop a directory with `skill.mk` under the skills dir; targets
  become invocable via the `execute_skill` tool.
- **System prompt** — override per project via `SYSTEM.md` discovery or
  `--system`/`--system-file` flags; the bundled template is copied on first
  run.
- **Reasoning capabilities** — add models/effort levels in
  `reasoning.json` (bundled, overridable per project).
- **Modes** — only `makefile` is a valid skill mode today
  (`builtin_tool_names(mode)` validates tool names per mode).
- **Reusable runtime APIs** — applications can adopt parts of the runtime
  without the Makefile conversation policy: `provider.step.stream_step` /
  `read_step` assemble one provider response, the generic
  `agent_core.bridge.run_shell_bridge` drives any turn-stream callable, and
  `MakeAgentShell(backend=...)` renders any backend implementing
  [ShellBackend](../shell/backend-protocol.md). These are documented in the
  README ("Reusable model runtime and terminal shell") and live in the
  development checkout pending a shared-library release.
