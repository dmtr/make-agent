---
type: subsystem
title: Interactive shell
description: The prompt_toolkit full-screen REPL — five-region layout, capability-gated slash commands, key bindings, message-history navigation, skill approvals, per-turn details pane, and the non-interactive --prompt path.
tags: [shell, repl, prompt-toolkit, ui, keybindings, backend]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-c3a2e64ebda32e13e7cc3cb3
    resource: repo://make_agent/agent_core/lifecycle.py
  - id: openwiki-source-234047d385c36d15fd42a8e9
    resource: repo://make_agent/agent_shell/run.py
  - id: openwiki-source-a0ff8c05f9c56dbeaebfeb60
    resource: repo://make_agent/agent_shell/shell.py
  - id: openwiki-source-dab40f1142921d2e257107a8
    resource: repo://make_agent/agent_shell/user_messages.py
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Interactive shell

`make_agent/agent_shell/shell.py` implements `MakeAgentShell`, the
full-screen interactive REPL built on prompt_toolkit; `run.py` decides
between it and the non-interactive one-shot path; `user_messages.py` provides
composer history navigation backed by persistent memory. The shell is driven
by a **`ShellBackend`** (see [Shell backend protocol](backend-protocol.md)) —
it never touches `AgentManager` directly, and its slash commands and UI
affordances are gated by `ShellCapabilities`.

## Mode selection (`agent_shell/run.py`)

`run(...)` wires the `AgentConfig`, `Memory`, and `ToolHandler` into an
`AgentManager` (with `SessionMiddleware`) and creates the session. Then:

- **One-shot mode** (`--prompt` / `--prompt-file`): prints
  "Sending initial prompt...", runs `agent_manager.arun_agent(session_id,
  prompt)`, prints the reply, and returns — no UI is ever built. In this mode
  untrusted-skill confirmations are auto-denied (see
  [Agent sessions and middleware](../agent-core/sessions-and-middleware.md)).
- **Interactive mode**: constructs `MakeAgentShell` (the positional manager
  pair wraps the default `ManagerShellBackend`) and awaits `shell.run()`.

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
   auto-scrolls only when following the live latest turn) above the
   **tools pane** (fixed 8 rows; each tool row shows name, args,
   running/done/failed state, elapsed seconds, and a 200-char output
   preview). For details-capable backends (`ShellCapabilities.details`),
   `Ctrl+O` swaps the tools pane for a **code & output panel** rendered from
   the backend's `get_turn_details(turn_id)` (cached per turn once the turn
   finishes; a backend failure renders "unavailable").
4. **Footer** (1 line) — session start time.

Shell state (`ShellState`, `TurnBlock`, `ToolRow`, `ApprovalCard`) tracks the
turn transcript (including per-turn `notices`), the per-turn token delta, the
viewed turn index, the pending approval, and the current alert; `_refresh()`
re-renders both panes and invalidates the app.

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
| `Ctrl+O` | Toggle the per-turn code & output panel (only for details-capable backends) |
| `Y` / `N` | Approve / deny while an approval prompt is active |

## Slash commands

Commands are dispatched from a handler map populated **only with what the
backend supports**: `exit`/`quit`/`help` always; `export` and `stats` only
when `ShellCapabilities.export`/`.stats` are set.

| Command | Handler effect |
|---|---|
| `/help` | Alert listing commands |
| `/stats` | Alert with aggregate token usage via `backend.get_token_stats()` (capability `stats`; unsupported → empty `{}` → "stats unavailable") |
| `/export` | `backend.export_conversation()` → `conversation-<timestamp>.html` alert |
| `/exit`, `/quit` | Exit the app |

Unknown `/commands` depend on the backend: the default routing **warns and
points to `/help`**; backends with `unknown_commands_to_chat` route anything
that is not an exact supported command (`/code …` blocks, unsupported or
argumented commands, multiline content) **verbatim to the agent** with the
composer's unstripped text preserved. Any non-slash input is always sent to
the agent.

## Event consumption

`_start_turn` reserves the single active turn **synchronously** (so a rapid
second `Enter` cannot schedule a competing turn) and schedules `_run_turn`,
which allocates a `turn_id`, appends a `TurnBlock`, enqueues `StartTurn`, and
consumes `ShellEvent`s from the bridge queue (see
[Bridge protocol and agent events](../architecture/bridge-and-events.md))
until the turn ends:

- **Stale events are dropped** — queued events carrying another turn's id
  never corrupt the current turn, and unkeyed `ManagerError`s render as
  command-level ERROR alerts instead of ending the turn.
- `TokenEmitted` appends streamed text to the response pane (splitting on
  newlines) and refreshes — **only when `streaming_answers`**; final-only
  backends ignore tokens entirely.
- `ToolStarted`/`ToolFinished` add/complete tool rows (marking
  failed/done, capturing duration and output preview) and flip the status
  between `TOOL` and `STREAMING`.
- `ApprovalRequested` stores an `ApprovalCard`, switches status to
  `AWAITING_APPROVAL`, and spawns a `_resolve_approval` task: the `Y`/`N`
  keys resolve a local future, and the resolution enqueues
  `ApproveSkill`/`DenySkill` with the request's `request_id`. The approval
  runs as its own task so terminal events keep flowing while the UI waits.
- `HistoryCompacted` raises a `COMPACT` alert ("context limit — dropped N
  messages (retry N/3)") while keeping streaming status alive — see
  [Context compaction](../agent-core/context-compaction.md).
- `TurnFinished` is the **authoritative answer**: `event.content` replaces
  the streamed draft — including empty content, which clears the response —
  and the turn ends with a per-turn token delta from
  `backend.get_token_stats()`.
- `TurnNotice` is a **terminal notice, not an answer**: the message is stored
  on the turn, the response pane is cleared, and the turn finishes.
- `TurnCancelled`/`ManagerError` finish the turn (cancelled / failed);
  a successful finish clears a stale COMPACT alert.

## Message history navigation

`UserMessagesManager` (`user_messages.py`) mediates between the shell and
`Memory` — the shell never touches `Memory` directly. On the first `↑` it
reloads the newest `limit` (default 200) user messages via
`Memory.recent_user` (so current-session messages are included), saves the
composer's current text as the restore point, and steps an index through
newest→oldest; `↓` walks back, returning the saved text when leaving
navigation, and `submit()` resets navigation state when a message is sent.
There is no prompt_toolkit `FileHistory` and no separate history file —
persistence comes from the messages already stored in `memory.db` (see
[Conversation memory](../memory/conversation-memory.md)).

## HTML export

`/export` calls `backend.export_conversation()` — the default
`ManagerShellBackend` delegates to `AgentManager.export_conversation`, which
renders the loop's message list through `make_agent/agent_core/export.py`
into a self-contained `conversation-<timestamp>.html` (inline CSS, escaped
text, tool calls as collapsible `<details>` blocks with arguments and
results). Thinking content is never rendered — only `content` and
`tool_calls` (see
[Agent sessions and middleware](../agent-core/sessions-and-middleware.md)).

## Lifecycle

`shell.run()` starts the backend's bridge as a task
(`backend.run_shell_bridge(command_queue, event_queue)`), runs the
prompt_toolkit app, and on exit runs `_shutdown`: it enqueues `Shutdown`,
**joins** the bridge task's cleanup (so a full bounded event queue drains
before exit), then cancels and joins the in-flight turn task. External
cancellation propagates as `CancelledError` after cleanup. On
`Ctrl-D`/`/exit` the app exits and the queues wind down cleanly.

## Testing

`tests/test_agent_shell.py` covers command dispatch, key handling, event
consumption, and rendering state;
`tests/test_shell_backend.py` pins the backend/capability boundary (hidden
commands without flags, authoritative content for final-only backends,
notice-vs-answer rendering, verbatim chat routing, per-turn details
panel); `tests/test_user_messages.py` covers the navigation
index/refresh semantics; `tests/test_bridge.py` and
`tests/test_bridge_cleanup.py` cover the other side of the queues.
