---
type: subsystem
title: CLI startup and configuration
description: The make_agent CLI — argument parsing, system-prompt discovery, startup-default recall from the last session, per-project ~/.make-agent path layout, and file logging.
tags: [cli, argparse, configuration, paths, logging]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-756c2350893ee0751d0c01f5
    resource: repo://make_agent/app_dirs.py
  - id: openwiki-source-abc846433b8894b539215b8a
    resource: repo://make_agent/builtin_tools/__init__.py
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# CLI startup and configuration

`make_agent` is the single entry point (`make_agent = make_agent.main:main`).
`main()` builds an argparse parser whose only subcommand is `run` — and `run`
is the default: bare `sys.argv` is rewritten to `["run", ...]` unless the
first token is `run` or a help request. After parsing, logging is initialized
and `_cmd_run` assembles the runtime.

## Flags (run subcommand)

| Flag | Default | Meaning |
|---|---|---|
| `--model MODEL` | last session's model, else **required** | Model ID, optionally `anthropic/`/`openai/`-prefixed |
| `--system PROMPT` / `--system-file FILE` | SYSTEM.md discovery | System prompt override (mutually exclusive) |
| `--prompt PROMPT` / `--prompt-file FILE` | interactive mode | One-shot mode: send a single prompt and exit |
| `--skills-dir DIR` | `~/.make-agent/<slug>/makefile/skills/` | Skill directory |
| `--trusted-skills SKILLS` | none | Trusted skills, or `all`; run without confirmation |
| `--enabled-skills SKILLS` | all discovered | Restrict the active skill set |
| `--disable-builtin-tools TOOLS` | none | Comma-separated tool names, or `all` |
| `--max-tokens N` | 4096 | Per-response output budget |
| `--max-tool-output CHARS` | 32000 (`0` = unlimited) | Tool output truncation |
| `--tool-timeout SECONDS` | 600 | Per-tool-call timeout |
| `--max-retries N` | 5 | Rate-limit retries (see note below) |
| `-e, --reasoning-effort EFFORT` | saved preference, then `auto` | Native reasoning effort |
| `--prompt-cache` | off | Anthropic system-prompt caching |
| `--loglevel LEVEL` | `INFO` | Log file level |

Note: the `--compact-mode` flag listed in `README.md` does not exist in the
current CLI; compaction behavior is fixed (see
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Context compaction](/openwiki/agent-core/context-compaction.md)).

## Startup sequence (`_cmd_run`)

1. **Reasoning config check** — `check_reasoning_config()` validates the
   merged `reasoning.json` early (`sys.exit` on error).
2. **Last-session defaults** — a `UserSessionManager` is opened on the mode's
   `memory.db`; if a previous session exists, every flag the user did *not*
   explicitly pass is restored from it (`_apply_last_session_defaults`), using
   `sys.argv` inspection (`_dest_from_option`) to detect provided flags.
   `--model` itself may come from the last session; without one,
   `--model is required (no previous session found)`. See
<!-- openwiki: broken internal link [/openwiki/memory/session-preferences.md] link "/openwiki/memory/session-preferences.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
   [Session preferences](/openwiki/memory/session-preferences.md).
3. **Reasoning effort resolution** — if `-e` was not passed,
   `_resolve_saved_effort(model, sessions)` finds a saved preference: exact
   model match first, then the most recent explicit level from another model
   of the same provider, then `auto`. An explicit `-e` (other than `auto`) is
   validated immediately against the model's registered levels, honoring
   custom-endpoint passthrough.
4. **Prompt resolution** — `--prompt-file` reads the file; `OSError` exits.
5. **System prompt discovery** — `ensure_mode_system_prompt("makefile")`
   copies the bundled template
   (`make_agent/templates/makefile/SYSTEM.md`) into the mode dir on first run,
   then `_resolve_system_prompt` picks, in priority order:
   1. `--system PROMPT`
   2. `--system-file FILE`
   3. `./SYSTEM.md` in the current working directory
   4. `~/.make-agent/<slug>/makefile/SYSTEM.md` (the copied template)
   5. empty string when nothing matches
6. **Tool setup** — `_parse_disabled_tools` validates names against
   `builtin_tool_names("makefile")` (only `makefile` is a valid mode; unknown
   names exit with the valid list); `_parse_trusted_skills` maps `all` to
   `{"*"}`; `_discover_skill_names` lists directories containing `skill.mk`
   and `_parse_enabled_skills` validates `--enabled-skills` against them.
   A `ToolHandler` is built with skills dir, timeout, base dir (cwd for the
   file-tool sandbox), enabled/disabled/trusted sets.
7. **Persist startup params** — a fresh UUID session ID is created and the
   resolved parameters (model, reasoning effort, explicit-effort flag, token
   limit, tool output limit, tool timeout, prompt cache) are saved via
   `save_session_params`; on exit `update_session_ended` + `close`.
8. **Run** — `asyncio.run(run(...))` enters the shell/one-shot path. On
   `OutputLimitError` the partial content is printed before exiting; on
   `CustomEndpointEffortError` or `KeyboardInterrupt` the process exits
   cleanly through the `finally` (session end is always recorded).

## Per-project data layout (`app_dirs.py`)

All runtime data lives under `~/.make-agent/`, keyed by a **project slug**:
the absolute working directory with the leading `/` stripped and remaining
`/` replaced by `_` (`/Users/alice/proj/myapp` → `Users_alice_proj_myapp`).
Nothing is ever written into the repository at runtime.

```
~/.make-agent/<project-slug>/
├── history                  # shell input history (prompt_toolkit)
├── logs/make-agent.log      # --loglevel-controlled file log
└── makefile/                # the only valid skill mode today
    ├── SYSTEM.md            # default system prompt (copied from template on first run)
    ├── skills/              # skill directories (one skill.mk each)
    ├── reasoning.json       # optional per-project reasoning capability overrides
    └── memory.db            # SQLite: messages, token usage, session params
```

All path helpers (`project_dir`, `mode_dir`, `default_skills_dir`,
`mode_memory_path`, `log_file`) create their directories on demand;
`reasoning_config_path()` is the exception (no directory creation). The
`agents/` directory helper and the docstring's `python/` mode remain as
legacy/aspirational paths — the CLI only ever uses `makefile`.

## Logging

`_init_logging` removes any existing root handlers and installs a
`basicConfig` file handler writing to `~/.make-agent/<slug>/logs/make-agent.log`
with `%(asctime)s %(levelname)s %(message)s` format, at the `--loglevel`
level (default `INFO`).

## Testing

`tests/test_main.py` covers flag parsing, default rewriting (`run`
injection), system-prompt discovery order, disabled-tools validation, and
error exits; `tests/test_app_dirs.py` covers slug derivation, directory
creation, and the system-prompt copy-once behavior.
