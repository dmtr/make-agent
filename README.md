# make-agent

An AI agent powered by Makefile skills. Skills extend the agent with domain-specific instructions and shell tools.

## Installation

```
pip install makefile-agent
```

Requires Python 3.11+ and a working `make` binary. Uses Anthropic and OpenAI SDKs for model access — set the appropriate provider API key in your environment (for example `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`).

## Usage

```
make_agent [run] --model MODEL [--prompt PROMPT | --prompt-file FILE]
```

| Flag | Default | Description |
|---|---|---|
| `--model MODEL` | — (required) | Model string (e.g. `claude-opus-4-5`, `gpt-4o`) |
| `--skills-dir DIR` | `~/.make-agent/<project>/makefile/skills/` | Directory containing skills |
| `--system PROMPT` | — | System prompt string (overrides SYSTEM.md discovery) |
| `--system-file FILE` | — | Read system prompt from FILE (overrides SYSTEM.md discovery) |
| `--prompt PROMPT` | — | Send a single prompt and exit (non-interactive) |
| `--prompt-file FILE` | — | Read a single prompt from FILE and exit |
| `--disable-builtin-tools TOOLS` | — | Comma-separated built-in tool names to disable, or `all` |
| `--trusted-skills SKILLS` | — | Comma-separated trusted skills or `all`; trusted skills run without confirmation |
| `--max-tool-output CHARS` | 32000 | Truncate tool output; `0` = unlimited |
| `--max-tokens N` | 4096 | Max tokens in the model response |
| `-e EFFORT`, `--reasoning-effort EFFORT` | Saved preference or `auto` | Native effort level. Explicit levels are model-specific. |
| `--prompt-cache` | disabled | Enable Anthropic system-prompt caching |
| `--max-retries N` | 5 | Max retries on rate-limit errors |
| `--tool-timeout SECONDS` | 600 | Timeout per tool call |
| `--loglevel LEVEL` | `INFO` | `DEBUG\|INFO\|WARNING\|ERROR\|CRITICAL` |

Without `--prompt`, the agent starts an interactive full-screen REPL. Press Ctrl-D, `/exit`, or `/quit` to leave.

Interactive commands: `/help`, `/export` (save conversation to HTML), `/stats` (token usage totals), `/exit`, `/quit`.

Useful keys: `Alt+Enter` inserts a newline, `Ctrl-C` cancels an in-flight turn, `Ctrl-T` focuses transcript view, then `Ctrl-P`/`Ctrl-N` moves between turns.

### Reasoning effort

`auto` omits explicit reasoning controls and leaves the model/server defaults in
charge. It does **not** mean high effort or no thinking. Explicit effort names
are sent unchanged; unsupported levels fail before the request instead of being
silently mapped to another level.

The [bundled reasoning.json](make_agent/provider/reasoning.json) defines these models.

| Model | Explicit native effort levels |
|---|---|
| `claude-haiku-5-5` (optionally `anthropic/` prefixed) | `low`, `medium`, `high`, `xhigh`, `max` |
| `claude-opus-5-5` (optionally `anthropic/` prefixed) | `low`, `medium`, `high`, `xhigh`, `max` |
| `gpt-oss-120b` (optionally `openai/` prefixed) | `low`, `medium`, `high` |

Add or replace model entries in
`~/.make-agent/<project-slug>/makefile/reasoning.json`, then restart the agent.
Each key is a provider-prefixed model ID. List the supported native efforts
from lowest to highest, since compaction uses the first entry. Anthropic entries
may specify `"thinking_type": "adaptive"` to send that thinking configuration.

```json
{
  "anthropic/claude-opus-5-5": {
    "efforts": ["low", "medium", "high", "xhigh", "max"],
    "thinking_type": "adaptive"
  }
}
```

Model capability references include [Anthropic's effort documentation](https://platform.claude.com/docs/en/build-with-claude/effort)
and the [GPT-OSS 120B model card](https://huggingface.co/openai/gpt-oss-120b).

Other models can run with `auto`. To try an explicit effort with an unregistered
model, use the `anthropic/` or `openai/` model prefix and set the corresponding
`ANTHROPIC_BASE_URL` or `OPENAI_BASE_URL` to a custom endpoint. The agent sends the
effort to that endpoint for validation without adding adaptive thinking. Supply
`-e` on each launch to use this passthrough. GPT-OSS support targets llama.cpp's
OpenAI-compatible Chat Completions endpoint.

```bash
ANTHROPIC_BASE_URL="http://localhost:9931" ANTHROPIC_API_KEY=dummy \
  uv run make_agent --model anthropic/qwen3-6 -e high
```

For example, with your local llama.cpp server:

```bash
OPENAI_BASE_URL="http://localhost:8080" OPENAI_API_KEY=dummy \
  uv run make_agent --model openai/gpt-oss-120b --reasoning-effort high
```

Reasoning effort never increases `--max-tokens`: thinking and the visible reply
can share that allowance. Output-budget exhaustion is reported as a failure;
tools from an incomplete response are not executed. Compaction uses its own
lowest supported effort (`low` for the initial models), not the main turn's
effort, and uses its own summary token budgets (512, escalating to 4096 only if
a summary is truncated). For unknown models, compaction leaves reasoning
controls unset.

An explicit effort applies to the selected model and is saved per project. When
you omit `-e`, the CLI looks for a compatible saved choice for that model, then
the most recent compatible explicit level from another model of the same provider,
and finally falls back to `auto`. For example, pass `-e high` to request high effort
or `-e auto` to retain the provider default for that model on future launches.

Thinking is not displayed or included in searchable message memory or HTML
exports. Each CLI launch starts a new conversation. Searchable user messages,
agent replies, and token usage are stored locally under the same internal session
ID as the run’s settings. The CLI does not save full-history checkpoints or
restore earlier conversations.

## Project data

All per-project data lives under `~/.make-agent/`:

```
~/.make-agent/
└── <project-slug>/          # e.g. Users_alice_proj_myapp
    ├── makefile/
    │   ├── SYSTEM.md        # default system prompt (copied from template on first run)
    │   ├── skills/          # skill directories
    │   ├── reasoning.json   # optional reasoning capability overrides
    │   └── memory.db        # messages, token usage, session preferences
    └── logs/
        └── make-agent.log
```

The **project slug** is the absolute working-directory path with the leading `/` stripped and remaining `/` replaced by `_`.

### System prompt discovery

Priority order (first match wins):

1. `--system PROMPT` flag
2. `--system-file FILE` flag
3. `SYSTEM.md` in the current working directory
4. `~/.make-agent/<project>/makefile/SYSTEM.md` (created from a bundled template on first run)

## Skills

Each skill is a directory containing a single **`skill.mk`** file.

```makefile
define DESCRIPTION
Searches files for a text pattern.
endef

.PHONY: search-files

search-files:
	@grep -rn "$$PATTERN" "$$DIR" || echo "No matches found"
```

The agent invokes targets via `make`, passing parameters as environment variables (`$$PARAM` in a recipe becomes `$PARAM` for the shell). The `define DESCRIPTION … endef` block is required and shown by `list_skills`.

### Skill trust and approvals

`execute_skill` requires confirmation when a skill is not trusted. In interactive mode, the shell prompts `[Y] approve / [N] deny`.

Trust sources:

- `--trusted-skills all` trusts all skills.
- `--trusted-skills skill_name` trusts all targets in that skill.

These flags trust the contents of each matching `skill.mk` at launch. A new
or edited Makefile requires confirmation before each execution. The agent
checks the contents again when starting Make and coordinates writes from its
built-in tools. External processes can still change the file after this check.

## Built-in tools

| Tool | What it does |
|---|---|
| `list_skills` | List available skills with descriptions |
| `read_skill` | Return the raw `skill.mk` content |
| `execute_skill(name, command)` | Run a make command against a skill's `skill.mk` |
| `create_skill` | Create or overwrite a skill (single `skill.mk` file) |
| `validate_skill` | Validate that a `skill.mk` exists and has a `DESCRIPTION` block |
| `write_file` | Write content to a file (sandboxed to the current working directory) |
| `edit_file` | Replace a string in a file (sandboxed to the current working directory) |

Use `--disable-builtin-tools` to turn off specific tools (or `all`).

Safety constraints:

- `write_file` and `edit_file` are sandboxed to paths inside the current working directory.
- `execute_skill` accepts target names and simple `KEY=VALUE` assignments and rejects Make options. Leading assignments set environment variables. Assignments after `make` set Make command-line variables. Variable names use letters, digits, and underscores and begin with a letter or underscore. Values are single-line literals without dollar signs or NUL bytes. Make and shell control variables and names already in the process environment are reserved.

## Memory

Every conversation turn is persisted to a local SQLite database (`memory.db`), enabled by default.

The database is created at `~/.make-agent/<project>/makefile/memory.db`.

Three additional built-in tools are available:

| Tool | What it does |
|---|---|
| `get_recent_messages(limit, from_date, to_date)` | Return recent messages in chronological order |
| `search_user_memory(query, limit, from_date, to_date)` | FTS5 keyword search over past user messages |
| `search_agent_memory(query, limit, from_date, to_date)` | FTS5 keyword search over past agent replies |

**FTS5 search tips** — the search is keyword-based, not semantic:

- Use short keywords: `"goal project"` not `"what is the goal of this project"`
- Use `OR` for broader recall: `"goal OR objective OR purpose"`
- Stop words (`the`, `of`, `is`, `a`) are not indexed — omit them
- Fall back to `get_recent_messages` when you don't know which keywords to search for

## Context compaction

When the context window is exceeded the agent automatically compacts conversation
history and retries. Compaction is summarize-based: all turns except the current
one are replaced by a single LLM-generated summary message, while the current turn
is kept verbatim. When a single turn has grown too large, it is summarized in
place and the request restarts from its original user message, so the agent can
retry with context of the work already done. Repeated compactions replace the
previous summary instead of stacking nested ones.

Up to 3 compaction attempts are made before the request is aborted. A failed
summary (empty or truncated beyond the retry budget) never replaces the history —
the request fails instead of corrupting the conversation.

## Reusable model runtime and terminal shell (development APIs)

Applications can reuse the native provider adapters without adopting Makefile
conversation policy:

- `make_agent.provider.step.read_step` assembles one response with raw tool-call
  arguments, usage, stop reason, and opaque provider state; it dispatches nothing
  and retains no history. `stream_step` provides the same assembly with pull-driven
  text events. Consumers own argument validation and limit/stop-reason policy.
- `make_agent.agent_core.bridge.run_shell_bridge` accepts a callable from
  `StartTurn` to an async stream of agent events. It handles single-active turns,
  approvals, cancellation, shutdown, and translation to shell events. Closeable
  streams are closed before terminal events are published. Event consumers must
  continue draining bounded queues during shutdown.
- `make_agent.agent_shell.MakeAgentShell(backend=..., model=...)` accepts a backend
  with `capabilities` and `run_shell_bridge(command_queue, event_queue)`. Existing
  positional manager/session construction still uses the default adapter.
  `ShellCapabilities` opts into stats/export methods and per-turn details, controls
  token previews, and can route unsupported slash input to chat verbatim.
  `TurnFinished.content` is the authoritative answer, including empty content;
  `TurnNotice` is a distinct terminal notice, not an answer or token preview.
  For details-capable backends, Ctrl+O focuses the scrollable code/output pane;
  Ctrl+T returns to the composer and Ctrl+P/N navigate turns.

These APIs are in the development checkout and require a shared-library release
before downstream applications can depend on them from PyPI. The default CLI's
Makefile tools, skill trust/approvals, history, stats, and export remain enabled.

## Development checks

```
uv run pytest
uv run ruff check make_agent/
uv run ruff format make_agent/
```

Reasoning contracts are tested with mocked SDK transports, including signed
thinking replay, tool continuation, output limits, and checkpoint resume. To run
the opt-in local GPT-OSS integration test (no Anthropic credentials required):

```bash
OPENAI_BASE_URL="http://localhost:8080" OPENAI_API_KEY=dummy \
  uv run pytest tests/test_reasoning.py --e2e -k local_gpt_oss -v
```

Real Claude API verification is separate and requires Anthropic credentials.
