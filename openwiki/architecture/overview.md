---
type: architecture
title: Architecture overview
description: The major systems of make-agent and the end-to-end journey of a user message — CLI, interactive shell, bridge, AgentManager, AgenticLoop, providers, tool dispatch, and persistence.
tags: [architecture, data-flow, layers, overview]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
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
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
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
| Shell | `agent_shell/` (`run.py`, `shell.py`, `user_messages.py`) | prompt_toolkit full-screen REPL; or one-shot `--prompt` mode |
| Bridge | `agent_core/bridge.py` | Typed asyncio queues (`ShellCommand` in, `ShellEvent` out) |
| Manager | `agent_core/agent.py`, `middleware.py`, `events.py`, `export.py` | Session lifecycle, tool execution + skill approvals, middleware chain, HTML export |
| Loop | `agent_core/loop.py`, `constants.py` | Streaming conversation engine, per-request rails, compaction |
| Providers | `provider/` (`base.py`, `anthropic.py`, `openai.py`, `reasoning.py`) | LLM wire protocols, rate-limit retry, reasoning-effort registry |
| Tools | `tool_handler/` (`handler.py`, `runner.py`), `builtin_tools/` | Tool schemas + dispatch; skill and file tools |
| Skills | `parser.py`, `templates/makefile/SYSTEM.md` | Makefile subset parser, skill discovery, default system prompt |
| Memory | `memory/` (`memory.py`, `session.py`, `tools.py`) | SQLite + FTS5 conversation store, memory tools, startup preferences |

The whole public surface of the core is re-exported from
`make_agent/agent_core/__init__.py` (manager, loop, config, bridge types,
events, middleware, constants).

## End-to-end flow of a user message

1. **Entry** — `main.py::_cmd_run` builds `AgentConfig`, a `Memory` (SQLite)
   and a `ToolHandler`, then calls `agent_shell.run.run(...)`, which creates
   an `AgentManager` with a `SessionMiddleware` and one session per launch.
<!-- openwiki: broken internal link [/openwiki/cli/startup-and-configuration.md] link "/openwiki/cli/startup-and-configuration.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   See [CLI startup and configuration](/openwiki/cli/startup-and-configuration.md).
2. **Input** — in interactive mode the shell composes a message and enqueues
   `StartTurn` on the command queue; with `--prompt`/`--prompt-file` the shell
   sends a single turn and exits. See
<!-- openwiki: broken internal link [/openwiki/shell/interactive-shell.md] link "/openwiki/shell/interactive-shell.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Interactive shell](/openwiki/shell/interactive-shell.md).
3. **Bridge** — `AgentManager.run_shell_bridge` spawns the turn as a task and
   translates `AgentEvent`s into `ShellEvent`s on the event queue. See
<!-- openwiki: broken internal link [/openwiki/architecture/bridge-and-events.md] link "/openwiki/architecture/bridge-and-events.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Bridge protocol and agent events](/openwiki/architecture/bridge-and-events.md).
4. **Manager** — `astream_events` runs the middleware chain around
   `_run_loop`, which converts the loop's callbacks into `AgentEvent`s,
   executes tool calls through `ToolHandlerProtocol`, and handles untrusted
   skill approvals. See
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md).
5. **Loop** — `AgenticLoop._run` appends the user message, streams the
   provider, accumulates text/tool-call chunks, executes tools (awaiting each
   `ToolCallback`), and loops until a final tool-free response, subject to
   per-request rails. See
<!-- openwiki: broken internal link [/openwiki/agent-core/conversation-loop.md] link "/openwiki/agent-core/conversation-loop.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Agentic conversation loop](/openwiki/agent-core/conversation-loop.md).
6. **Providers** — `provider_for(model)` picks `AnthropicProvider` or
   `OpenAIProvider` based on the model string; the stream is normalized to
   provider-neutral chunks (`TextDelta`, `ToolCallStart`, `ToolCallDelta`,
   `UsageDelta`, `AssistantState`, `StreamEnd`, `ContextExceededChunk`). See
<!-- openwiki: broken internal link [/openwiki/providers/provider-implementations.md] link "/openwiki/providers/provider-implementations.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [LLM providers](/openwiki/providers/provider-implementations.md).
7. **Tools** — `ToolHandler.execute` dispatches to built-in executors (skill
   tools, sandboxed file tools, memory tools); `execute_skill` runs a make
   subprocess. See
<!-- openwiki: broken internal link [/openwiki/tools/tool-dispatch-and-builtin-tools.md] link "/openwiki/tools/tool-dispatch-and-builtin-tools.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Tool dispatch and built-in tools](/openwiki/tools/tool-dispatch-and-builtin-tools.md)
<!-- openwiki: broken internal link [/openwiki/skills/skill-execution-and-trust.md] link "/openwiki/skills/skill-execution-and-trust.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   and [Skill execution and trust](/openwiki/skills/skill-execution-and-trust.md).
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
suite. The provider seam is the `Provider` protocol (`provider/base.py`), also
swappable (tests inject fake providers via `AgentConfig.provider`).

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

<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
See [Context compaction](/openwiki/agent-core/context-compaction.md) for how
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
