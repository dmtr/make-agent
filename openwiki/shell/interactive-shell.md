---
type: subsystem
title: Interactive shell
description: The prompt_toolkit full-screen REPL — five-region layout, slash commands, key bindings, message-history navigation, skill-approval prompts, HTML export, and the non-interactive --prompt path.
tags: [shell, repl, prompt-toolkit, ui, keybindings]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-234047d385c36d15fd42a8e9
    resource: repo://make_agent/agent_shell/run.py
  - id: openwiki-source-a0ff8c05f9c56dbeaebfeb60
    resource: repo://make_agent/agent_shell/shell.py
  - id: openwiki-source-dab40f1142921d2e257107a8
    resource: repo://make_agent/agent_shell/user_messages.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Interactive shell

`make_agent/agent_shell/shell.py` implements `MakeAgentShell`, the
full-screen interactive REPL built on prompt_toolkit; `run.py` decides
between it and the non-interactive one-shot path; `user_messages.py` provides
composer history navigation backed by persistent memory.

## Mode selection (`agent_shell/run.py`)

`run(...)` wires the `AgentConfig`, `Memory`, and `ToolHandler` into an
`AgentManager` (with `SessionMiddleware`) and creates the session. Then:

- **One-shot mode** (`--prompt` / `--prompt-file`): prints
  "Sending initial prompt...", runs `agent_manager.arun_agent(session_id,
  prompt)`, prints the reply, and returns — no UI is ever built. In this mode
  untrusted-skill confirmations are auto-denied (see
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  [Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md)).
- **Interactive mode**: constructs `MakeAgentShell` and awaits `shell.run()`.

## The five-region layout

The `prompt_toolkit` `Application` (built in `_build_app`, full-screen,
Darcula-inspired styling) stacks:

1. **Header** (1 line) — `model │ tokens: N │ turn: N │ <status>` on the left
   (status indicator switches to `TOOL: <name>` while a tool runs), plus a
   right-aligned inline alert slot.
2. **Composer** (framed, 2 lines + 1 hint line) — multiline input with `> `
   prompt and slash-command completion; a contextual hint line below shows,
   in priority order: transcript-view hints, the approval prompt
   (`[Y] approve [N] deny` plus the skill/command being approved), a busy
   indicator (`working… Ctrl-C cancel turn`), or the idle cheat-sheet
   (`/help /stats /export /exit ↑↓ history Alt+Enter newline Ctrl-T transcript`).
3. **Turn N frame** (rest) — the viewed turn's **response pane** (scrollable,
   auto-scrolls only when following the live latest turn) above a
   `──── tools ────` separator and the **tools pane** (fixed 8 rows; each
   tool row shows name, args, running/done/failed state, elapsed seconds,
   and a 200-char output preview).
4. **Footer** (1 line) — session start time.

Shell state (`ShellState`, `TurnBlock`, `ToolRow`, `ApprovalCard`) tracks the
turn transcript, the per-turn token delta, the viewed turn index, the
pending approval, and the current alert; `_refresh()` re-renders both panes
and invalidates the app.

## Key bindings

| Key | Action |
|---|---|
| `Enter` | Send message / run `/command` (only when idle and not in transcript view) |
| `Alt+Enter` | Insert newline in composer |
| `↑` / `↓` | Navigate past user messages (only when composer focused, idle, and memory available — otherwise arrows scroll the transcript) |
| `Ctrl-C` | Exit transcript view → cancel in-flight turn (`CancelTurn`) → clear composer text → exit on empty composer |
| `Ctrl-D` | Exit on empty composer; delete-char otherwise (emacs behavior) |
| `Ctrl-T` | Toggle transcript (turn-history) focus |
| `Ctrl-P` / `Ctrl-N` | Previous / next turn in transcript view; stepping past the newest returns to the live turn |
| `Y` / `N` | Approve / deny while an approval prompt is active |

## Slash commands

| Command | Handler effect |
|---|---|
| `/help` | Alert listing commands |
| `/stats` | Alert with aggregate token usage for this session (total, in/out split, models) from `Memory.get_session_stats` |
| `/export` | `AgentManager.export_conversation` → `conversation-<timestamp>.html` alert |
| `/exit`, `/quit` | Exit the app |

Unknown `/commands` warn and list `/help`. Any non-slash input is sent to the
agent.

## Event consumption

`_run_turn` allocates a `turn_id`, appends a `TurnBlock`, enqueues
`StartTurn`, and `_consume_turn_events` reads `ShellEvent`s from the bridge
queue (see
<!-- openwiki: broken internal link [/openwiki/architecture/bridge-and-events.md] link "/openwiki/architecture/bridge-and-events.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Bridge protocol and agent events](/openwiki/architecture/bridge-and-events.md))
until the turn ends:

- `TokenEmitted` appends streamed text to the response pane (splitting on
  newlines) and refreshes;
- `ToolStarted`/`ToolFinished` add/complete tool rows (marking
  failed/done, capturing duration and output preview) and flip the status
  between `TOOL` and `STREAMING`;
- `ApprovalRequested` stores an `ApprovalCard`, switches status to
  `AWAITING_APPROVAL`, and awaits a local future resolved by the `Y`/`N` keys,
  then enqueues `ApproveSkill`/`DenySkill` with the request's `request_id`;
- `HistoryCompacted` raises a `COMPACT` alert ("context limit — dropped N
  messages (retry N/3)") while keeping streaming status alive — see
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  [Context compaction](/openwiki/agent-core/context-compaction.md);
- `TurnFinished`/`TurnCancelled`/`ManagerError` finish the turn (computing
  the turn's token delta from session stats), clear a stale COMPACT alert on
  success, and end the event loop.

## Message history navigation

`UserMessagesManager` (`user_messages.py`) mediates between the shell and
`Memory` — the shell never touches `Memory` directly. On the first `↑` it
reloads the newest `limit` (default 200) user messages via
`Memory.recent_user` (so current-session messages are included), saves the
composer's current text as the restore point, and steps an index through
newest→oldest; `↓` walks back, returning the saved text when leaving
navigation, and `submit()` resets navigation state when a message is sent.
Unlike `README.md`'s mention of a `~/.make-agent/<slug>/history` file, there
is no prompt_toolkit `FileHistory` — persistence comes from the messages
already stored in `memory.db` (see
<!-- openwiki: broken internal link [/openwiki/memory/conversation-memory.md] link "/openwiki/memory/conversation-memory.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Conversation memory](/openwiki/memory/conversation-memory.md)).

## HTML export

`/export` calls `AgentManager.export_conversation(session_id)`, which renders
the loop's message list through `make_agent/agent_core/export.py` into a
self-contained `conversation-<timestamp>.html` (inline CSS, escaped text,
tool calls as collapsible `<details>` blocks with arguments and results).
Thinking content is never rendered — only `content` and `tool_calls` (see
<!-- openwiki: broken internal link [/openwiki/agent-core/sessions-and-middleware.md] link "/openwiki/agent-core/sessions-and-middleware.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Agent sessions and middleware](/openwiki/agent-core/sessions-and-middleware.md)).

## Lifecycle

`shell.run()` starts the bridge task
(`run_shell_bridge(session_id, command_queue, event_queue)`), runs the app,
and on exit sends `Shutdown` with a 3-second grace before cancelling the
bridge task. On `Ctrl-D`/`/exit` the app exits and the queues wind down
cleanly.

## Testing

`tests/test_agent_shell.py` covers command dispatch, key handling, event
consumption, and rendering state; `tests/test_user_messages.py` covers the
navigation index/refresh semantics; `tests/test_bridge.py` covers the other
side of the queues.
