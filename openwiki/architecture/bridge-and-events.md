---
type: architecture
title: Bridge protocol and agent events
description: The typed asyncio queue protocol between the interactive shell and AgentManager — ShellCommand/ShellEvent vocabulary, the AgentEvent translation layer, and the skill-approval round-trip.
tags: [bridge, events, asyncio-queues, protocol, approvals]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
sources:
  - id: openwiki-source-084beacc92bc8845d21d9fb9
    resource: repo://make_agent/agent_core/agent.py
  - id: openwiki-source-eb10147ae81104123fa61f9a
    resource: repo://make_agent/agent_core/bridge.py
  - id: openwiki-source-a369045ed4bd28abe1711d6d
    resource: repo://make_agent/agent_core/events.py
  - id: openwiki-source-a0ff8c05f9c56dbeaebfeb60
    resource: repo://make_agent/agent_shell/shell.py
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Bridge protocol and agent events

The interactive shell and the agent core never call each other directly. The
boundary is `make_agent/agent_core/bridge.py`: two typed `asyncio.Queue`s,
owned by the shell and driven by `AgentManager.run_shell_bridge`.

```
command_queue  (shell → manager)   ShellCommand items
event_queue    (manager → shell)   ShellEvent items
```

The shell sends commands and reads back events "without ever touching internal
AgentManager callbacks or synchronisation primitives". The bridge is started by
the shell (`run_shell_bridge(session_id, command_queue, event_queue)`) and runs
until it receives `Shutdown`.

## Commands (shell → manager)

| Command | Meaning |
|---|---|
| `StartTurn(message, turn_id)` | Begin a new agent turn; `turn_id` defaults to a fresh UUID |
| `ApproveSkill(request_id)` | Approve a pending skill-execution request |
| `DenySkill(request_id)` | Deny a pending skill-execution request |
| `CancelTurn` | Cancel the currently active turn |
| `Shutdown` | Stop accepting commands and exit the bridge cleanly |

Bridge rules enforced in `run_shell_bridge`:

- **One active turn per session.** A `StartTurn` received while a turn is
  running is rejected with `ManagerError("Turn already active; send CancelTurn
  first")`. The turn itself runs as an `asyncio.Task`, so the bridge stays
  responsive to approvals and cancellation.
- `CancelTurn` on a live turn cancels its task; on an idle bridge it produces
  `ManagerError("No active turn to cancel")`.
- `ApproveSkill`/`DenySkill` resolve the matching pending approval future
  (keyed by `request_id`); an unknown or late request_id yields `ManagerError`.
- `Shutdown` cancels any active turn, awaits it, and ends the bridge loop.

## Events (manager → shell)

| Event | Payload | Meaning |
|---|---|---|
| `TurnStarted` | `turn_id` | The manager accepted a `StartTurn` and began streaming |
| `TokenEmitted` | `turn_id, text` | A partial LLM token |
| `ToolStarted` | `turn_id, tool_id, name, args, description` | A tool call was dispatched |
| `ToolFinished` | `turn_id, tool_id, name, output, is_error, duration_ms` | A tool call completed |
| `ApprovalRequested` | `request_id, turn_id, skill_name, target, kwargs` | An untrusted skill needs user confirmation |
<!-- openwiki: broken internal link [/openwiki/agent-core/context-compaction.md] link "/openwiki/agent-core/context-compaction.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
| `HistoryCompacted` | `turn_id, attempt, messages_dropped` | History was compacted after a context-window error (see [Context compaction](/openwiki/agent-core/context-compaction.md)) |
| `TurnFinished` | `turn_id, content` | The turn completed with a final response |
| `TurnCancelled` | `turn_id` | The active turn was cancelled |
| `ManagerError` | `message, turn_id?` | Bridge/manager orchestration error — distinct from tool failures, which surface as `ToolFinished(is_error=True)` |
| `StatusChanged` | `is_busy` | The manager moved between idle and busy |

## The AgentEvent translation layer

Inside the core, a turn is an `AsyncIterator[AgentEvent]`
(`make_agent/agent_core/events.py`). `AgentManager._execute_bridge_turn` maps
each `AgentEvent` to its `ShellEvent` counterpart:

| AgentEvent | → ShellEvent |
|---|---|
| `TokenEvent` | `TokenEmitted` |
| `ToolStartEvent` | `ToolStarted` (with a fresh `tool_id` UUID) |
| `ToolDoneEvent` | `ToolFinished` |
| `DoneEvent` | captured as the turn `content`, emitted as `TurnFinished` at the end |
| `CompactEvent` | `HistoryCompacted` |
| `ConfirmEvent` | `ApprovalRequested` (see below) |

`UsageEvent` (token usage per model turn) is consumed by the manager's
middleware bookkeeping rather than forwarded to the shell. The mapping runs
inside the per-turn task; a turn ends with `TurnFinished` + `StatusChanged(False)`
on success, `TurnCancelled` + `StatusChanged(False)` on cancellation (with all
pending approval futures cancelled), or `ManagerError` + `StatusChanged(False)`
on any other exception.

## Skill-approval round-trip

Untrusted skills gate execution behind an explicit user decision. The full
round-trip crosses the bridge twice:

1. During the turn, `AgentManager._run_loop` yields a `ConfirmEvent` for an
   untrusted `execute_skill` call and awaits its internal future
   (`ConfirmEvent.wait()`), pausing the agent stream.
2. `_execute_bridge_turn` allocates a fresh `request_id`, registers an
   `asyncio.Future` in `pending_approvals`, and emits
   `ApprovalRequested(request_id, turn_id, skill_name, target, kwargs)`.
3. The shell prompts the user (`[Y] approve / [N] deny`) and enqueues
   `ApproveSkill(request_id)` or `DenySkill(request_id)` on the command queue.
4. The bridge resolves the future; `_execute_bridge_turn` calls
   `event.allow()` or `event.deny()`, unblocking the agent stream. A denial
   produces a tool result message ("User denied execution of …") so the model
   can continue.

Because the pending-approval map is per-bridge, the decision always refers to
the exact request the user saw; approving a request from a cancelled turn is
rejected as unknown. The trust rules themselves (which skills need
confirmation, fingerprint rechecks at dispatch time) live in `AgentManager`
<!-- openwiki: broken internal link [/openwiki/skills/skill-execution-and-trust.md] link "/openwiki/skills/skill-execution-and-trust.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
and are covered in [Skill execution and trust](/openwiki/skills/skill-execution-and-trust.md).

## Testing

`tests/test_bridge.py` exercises the bridge end-to-end with the real
`AgentManager` and scripted command sequences; `tests/test_agent_shell.py`
covers the shell side of the queues (command emission and event consumption);
`tests/test_trusted_skill.py` covers the approval round-trip semantics.
