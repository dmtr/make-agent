---
type: quickstart
title: Quickstart
description: What make-agent is, how to install and launch it (interactive and one-shot), the uv-based development commands, and a task-routing map to the detailed wiki pages.
tags: [quickstart, orientation, cli, development]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-8037e2358a2c4f9b2c722a11
    resource: repo://AGENTS.md
  - id: openwiki-source-ee8f26b22c25fedc3f5808ba
    resource: repo://docs/backlog/session-resume-semantics.md
  - id: openwiki-source-234047d385c36d15fd42a8e9
    resource: repo://make_agent/agent_shell/run.py
  - id: openwiki-source-756c2350893ee0751d0c01f5
    resource: repo://make_agent/app_dirs.py
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Quickstart

`make-agent` is an AI agent powered by **Makefile skills**: plain
`skill.mk` files whose targets become tools the LLM can invoke. It talks to
Anthropic and OpenAI models through their native SDKs (no LiteLLM), has a
full-screen interactive REPL, persists conversations and preferences locally
in SQLite, and extends its own capabilities by writing new skills with…
itself.

## Install and run

```bash
pip install makefile-agent          # requires Python 3.11+ and a make binary
export ANTHROPIC_API_KEY=...        # or OPENAI_API_KEY
make_agent --model claude-opus-5-5   # interactive full-screen REPL
make_agent --model gpt-4o --prompt "Summarize this repo"   # one-shot
```

- `run` is the default (and only) subcommand; `--model` is required on a
  clean start and remembered afterwards.
- Without `--prompt`/`--prompt-file` you get the interactive shell: `/help`,
  `/stats`, `/export`, `/exit`; `Alt+Enter` newline, `Ctrl-C` cancel turn,
  `Ctrl-T` transcript view, `↑/↓` message history.
- Reasoning effort: `-e low|medium|high|…` per model, `auto` by default, saved
  per project and model.

All per-project data (system prompt copy, skills, memory, preferences, logs)
lives under `~/.make-agent/<project-slug>/` — **never in the repository** at
runtime.

Applications can also adopt parts of the runtime without the Makefile
conversation policy: the [model step reader](providers/model-step-reader.md)
(`provider.step.stream_step`/`read_step`), the generic
[queue bridge worker](architecture/bridge-and-events.md), and
`MakeAgentShell(backend=...)` ([shell backend
protocol](shell/backend-protocol.md)) are reusable development APIs — see the
README's "Reusable model runtime and terminal shell" section (they live in
the development checkout pending a shared-library release).

## Repository map

```
make_agent/            the Python package
  main.py              CLI entry point (argparse)
  agent_core/          manager, loop, bridge, events, middleware, compaction
  agent_shell/         prompt_toolkit full-screen REPL + backend protocol
  provider/            Anthropic/OpenAI SDK providers + step reader + reasoning registry
  tool_handler/        tool schemas + dispatch
  builtin_tools/       skill tools and sandboxed file tools
  memory/              SQLite/FTS5 store + memory tools + session prefs
  parser.py            GNU-Make-subset parser
  templates/           bundled default SYSTEM.md
tests/                 flat pytest modules (e2e behind --e2e)
docs/                  backlog issues (one Markdown file per issue)
```

## Development

```bash
uv sync                       # set up the venv (uv.lock is committed)
uv run pytest                 # all tests, e2e skipped
uv run pytest --e2e           # only the real-API (e2e) tests
uv run ruff check make_agent/ # lint (E741 ignored)
uv run ruff format make_agent/ # format
```

Python 3.11+; dependencies via `uv` (run `uv lock` after changing
`pyproject.toml`). New issues go in `docs/backlog/` (priority, code
references, expected outcome); resolved ones move to `docs/backlog/done/`.

## Where to look for what

| Task | Page |
|---|---|
| Understand the big picture / follow a message through the stack | [Architecture overview](architecture/overview.md) |
| Add or change a CLI flag, system-prompt discovery, path layout | [CLI startup and configuration](cli/startup-and-configuration.md) |
| Change turn behavior, retries, per-request limits, output truncation | [Agentic conversation loop](agent-core/conversation-loop.md) |
| Debug compaction / context-window errors | [Context compaction](agent-core/context-compaction.md) |
| Understand sessions, persistence-after-turn, checkpoints | [Agent sessions and middleware](agent-core/sessions-and-middleware.md) |
| Work on the REPL, key bindings, exports | [Interactive shell](shell/interactive-shell.md) |
| Understand shell↔core events and approvals | [Bridge protocol and agent events](architecture/bridge-and-events.md) |
| Reuse one provider response without conversation policy | [Model step reader](providers/model-step-reader.md) |
| Embed the shell behind a custom runtime | [Shell backend protocol](shell/backend-protocol.md) |
| Write or validate a skill, extend the Makefile parser | [Skill format and Makefile parsing](skills/skill-format-and-parsing.md) |
| Skill trust, approvals, command validation | [Skill execution and trust](skills/skill-execution-and-trust.md) |
| Add a tool, change dispatch, file-tool sandbox | [Tool dispatch and built-in tools](tools/tool-dispatch-and-builtin-tools.md) |
| Support a new model or wire format | [LLM providers](providers/provider-implementations.md) |
| Reasoning effort levels, reasoning.json, custom endpoints | [Reasoning effort configuration](providers/reasoning-effort.md) |
| Memory schema, FTS5 search, memory tools | [Conversation memory](memory/conversation-memory.md) |
| Startup defaults / saved preferences | [Session preferences](memory/session-preferences.md) |
| Testing conventions, e2e marker, mocked transports | [Test suite](testing/test-suite.md) |
