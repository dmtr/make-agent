---
type: quickstart
title: Quickstart
description: What make-agent is, how to install and launch it (interactive and one-shot), the uv-based development commands, and a task-routing map to the detailed wiki pages.
tags: [quickstart, orientation, cli, development]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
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
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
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

## Repository map

```
make_agent/            the Python package
  main.py              CLI entry point (argparse)
  agent_core/          manager, loop, bridge, events, middleware, compaction
  agent_shell/         prompt_toolkit full-screen REPL
  provider/            Anthropic/OpenAI SDK providers + reasoning registry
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
uv run pytest --e2e            # only the real-API (e2e) tests
uv run ruff check make_agent/ # lint (E741 ignored)
uv run ruff format make_agent/ # format
```

Python 3.11+; dependencies via `uv` (run `uv lock` after changing
`pyproject.toml`). New issues go in `docs/backlog/` (priority, code
references, expected outcome); resolved ones move to `docs/backlog/done/`.

## Where to look for what

| Task | Page |
|---|---|
<!-- openwiki: broken internal link [/openwiki/architecture/overview.md] link "/openwiki/architecture/overview.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Understand the big picture / follow a message through the stack | [Architecture overview](/openwiki/architecture/overview.md) |
<!-- openwiki: broken internal link [/openwiki/cli/startup-and-configuration.md] link "/openwiki/cli/startup-and-configuration.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Add or change a CLI flag, system-prompt discovery, path layout | [CLI startup and configuration](/openwiki/cli/startup-and-configuration.md) |
<!-- openwiki: broken internal link [/openwiki/agent-core/conversation-loop.md] link "/openwiki/agent-core/conversation-loop.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Change turn behavior, retries, per-request limits, output truncation | [Agentic conversation loop](/openwiki/agent-core/conversation-loop.md) |
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Debug compaction / context-window errors | [Context compaction](/openwiki/agent-core/context-compaction.md) |
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Understand sessions, persistence-after-turn, checkpoints | [Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md) |
<!-- openwiki: broken internal link [/openwiki/shell/interactive-shell.md] link "/openwiki/shell/interactive-shell.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Work on the REPL, key bindings, exports | [Interactive shell](/openwiki/shell/interactive-shell.md) |
<!-- openwiki: broken internal link [/openwiki/architecture/bridge-and-events.md] link "/openwiki/architecture/bridge-and-events.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Understand shell↔core events and approvals | [Bridge protocol and agent events](/openwiki/architecture/bridge-and-events.md) |
<!-- openwiki: broken internal link [/openwiki/skills/skill-format-and-parsing.md] link "/openwiki/skills/skill-format-and-parsing.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Write or validate a skill, extend the Makefile parser | [Skill format and Makefile parsing](/openwiki/skills/skill-format-and-parsing.md) |
<!-- openwiki: broken internal link [/openwiki/skills/skill-execution-and-trust.md] link "/openwiki/skills/skill-execution-and-trust.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Skill trust, approvals, command validation | [Skill execution and trust](/openwiki/skills/skill-execution-and-trust.md) |
<!-- openwiki: broken internal link [/openwiki/tools/tool-dispatch-and-builtin-tools.md] link "/openwiki/tools/tool-dispatch-and-builtin-tools.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Add a tool, change dispatch, file-tool sandbox | [Tool dispatch and built-in tools](/openwiki/tools/tool-dispatch-and-builtin-tools.md) |
<!-- openwiki: broken internal link [/openwiki/providers/provider-implementations.md] link "/openwiki/providers/provider-implementations.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Support a new model or wire format | [LLM providers](/openwiki/providers/provider-implementations.md) |
<!-- openwiki: broken internal link [/openwiki/providers/reasoning-effort.md] link "/openwiki/providers/reasoning-effort.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Reasoning effort levels, reasoning.json, custom endpoints | [Reasoning effort configuration](/openwiki/providers/reasoning-effort.md) |
<!-- openwiki: broken internal link [/openwiki/memory/conversation-memory.md] link "/openwiki/memory/conversation-memory.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Memory schema, FTS5 search, memory tools | [Conversation memory](/openwiki/memory/conversation-memory.md) |
<!-- openwiki: broken internal link [/openwiki/memory/session-preferences.md] link "/openwiki/memory/session-preferences.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Startup defaults / saved preferences | [Session preferences](/openwiki/memory/session-preferences.md) |
<!-- openwiki: broken internal link [/openwiki/testing/test-suite.md] link "/openwiki/testing/test-suite.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| Testing conventions, e2e marker, mocked transports | [Test suite](/openwiki/testing/test-suite.md) |

## Known doc drift

`README.md` documents a `--compact-mode` flag and a
`~/.make-agent/<slug>/history` file that no longer exist in the code:
compaction is summarize-based and unconditional (see
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Context compaction](/openwiki/agent-core/context-compaction.md)), and shell
history navigation reads the messages already stored in `memory.db` (see
<!-- openwiki: broken internal link [/openwiki/shell/interactive-shell.md] link "/openwiki/shell/interactive-shell.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Interactive shell](/openwiki/shell/interactive-shell.md)). README also
omits that `./SYSTEM.md` in the working directory takes precedence over the
mode-dir copy.
