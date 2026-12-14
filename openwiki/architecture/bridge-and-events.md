---
type: architecture
title: Bridge protocol and agent events
description: The typed asyncio queue protocol between the interactive shell and the agent runtime — ShellCommand/ShellEvent vocabulary, the generic cancellation-safe run_shell_bridge worker, the AgentEvent translation layer, and the skill-approval round-trip.
tags: [bridge, events, asyncio-queues, protocol, approvals]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-084beacc92bc8845d21d9fb9
    resource: repo://make_agent/agent_core/agent.py
  - id: openwiki-source-eb10147ae81104123fa61f9a
    resource: repo://make_agent/agent_core/bridge.py
  - id: openwiki-source-a369045ed4bd28abe1711d6d
    resource: repo://make_agent/agent_core/events.py
  - id: openwiki-source-a0ff8c05f9c56dbeaebfeb60
    resource: repo://make_agent/agent_shell/shell.py
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Bridge protocol and agent events

The interactive shell and the agent core never call each other directly. The
boundary is `make_agent/agent_core/bridge.py`: two typed `asyncio.Queue`s and a
**generic bridge worker**, `run_shell_bridge(turn_stream, command_queue,
event_queue)` (`AgentManager.run_shell_bridge` delegates to it with
`turn_stream` bound to a session's `astream_events` stream).

```
command_queue  (shell → runtime)   ShellCommand items
event_queue    (runtime → shell)   ShellEvent items
```

`turn_stream` is any callable accepting a `StartTurn` and yielding an
`AsyncIterator[AgentEvent]` — the manager's session stream in the CLI, but any
runtime with that shape (see [Shell backend protocol](../shell/backend-protocol.md))
can be driven the same way. The shell sends commands and reads back events
without ever touching internal manager callbacks or synchronisation
primitives; the bridge runs until it receives `Shutdown`.

## Commands (shell → runtime)

| Command | Meaning |
|---|---|
| `StartTurn(message, turn_id)` | Begin a new agent turn; `turn_id` defaults to a fresh UUID |
| `ApproveSkill(request_id)` | Approve a pending skill-execution request |
| `DenySkill(request_id)` | Deny a pending skill-execution request |
| `CancelTurn` | Cancel the currently active turn |
| `Shutdown` | Stop accepting commands and exit the bridge cleanly |

Bridge rules enforced in `_bridge_commands`:

- **One active turn per session.** A `StartTurn` received while a turn is
  running is rejected with `ManagerError("Turn already active; send
  CancelTurn first")`. The turn itself runs as an `asyncio.Task`, so the bridge
  stays responsive to approvals and cancellation.
- `CancelTurn` cancels the active turn's task and joins its cleanup; a
  `CancelTurn` on an idle bridge (or a repeated cancel) is a harmless no-op —
  a task cancelled before its first instruction cannot publish its own terminal
  event, so the worker emits `TurnCancelled` + `StatusChanged(is_busy=False)`
  on its behalf.
- `ApproveSkill`/`DenySkill` resolve the matching pending approval future
  (keyed by `request_id`); an unknown request_id yields
  `ManagerError("Unknown approval request: …")`.
- `Shutdown` breaks the command loop, cancels any active turn, and ends the
  bridge.

## Events (runtime → shell)

| Event | Payload | Meaning |
|---|---|---|
| `TurnStarted` | `turn_id` | The runtime accepted a `StartTurn` and began streaming |
| `TokenEmitted` | `turn_id, text` | A partial LLM token |
| `ToolStarted` | `turn_id, tool_id, name, args, description` | A tool call was dispatched |
| `ToolFinished` | `turn_id, tool_id, name, output, is_error, duration_ms` | A tool call completed |
| `ApprovalRequested` | `request_id, turn_id, skill_name, target, kwargs` | An untrusted skill needs user confirmation |
| `HistoryCompacted` | `turn_id, attempt, messages_dropped` | History was compacted after a context-window error (see [Context compaction](../agent-core/context-compaction.md)) |
| `TurnFinished` | `turn_id, content` | The turn completed with a final response |
| `TurnCancelled` | `turn_id` | The active turn was cancelled |
| `TurnNotice` | `turn_id, message` | The turn ended with a terminal notice, **not** an answer — rendered as a notice, never as the assistant's reply |
| `ManagerError` | `message, turn_id?` | Bridge/manager orchestration error — distinct from tool failures, which surface as `ToolFinished(is_error=True)` |
| `StatusChanged` | `is_busy` | The runtime moved between idle and busy |

## The AgentEvent translation layer

Inside the core, a turn is an `AsyncIterator[AgentEvent]`
(`make_agent/agent_core/events.py`). `_run_bridge_turn` (in `bridge.py`)
maps each `AgentEvent` to its `ShellEvent` counterpart:

| AgentEvent | → ShellEvent |
|---|---|
| `TokenEvent` | `TokenEmitted` |
| `ToolStartEvent` | `ToolStarted` (with a fresh `tool_id` UUID) |
| `ToolDoneEvent` | `ToolFinished` |
| `DoneEvent` | captured as the turn `content`, emitted as `TurnFinished` at the end |
| `NoticeEvent` | terminal `TurnNotice`; ends consumption of the turn stream |
| `CompactEvent` | `HistoryCompacted` |
| `ConfirmEvent` | `ApprovalRequested` (see below) |

`UsageEvent` (token usage per model turn) is consumed by the manager's
middleware bookkeeping rather than forwarded to the shell. The mapping runs
inside the per-turn task; a turn ends with `TurnFinished` +
`StatusChanged(False)` on success, `TurnCancelled` + `StatusChanged(False)`
on cancellation (with all pending approval futures cancelled), or
`ManagerError` + `StatusChanged(False)` on any other exception.

## The cancellation-safety contract

`run_shell_bridge` drives a controller task and shields it from spurious
cancellation; external cancellation sets a stopping event and **joins** the
controller instead of forwarding a second cancellation into an active
stream's cleanup, then re-raises `CancelledError`. Inside a turn:

- **Streams are closed before terminal events.** A closeable turn stream is
  `aclose()`d in the turn worker's `finally` *before* the terminal
  `ShellEvent` is published, so cleanup side effects land before the shell
  renders completion.
- **Bounded queues are drained.** Commands and events support bounded queues
  with normal backpressure — every `put` is awaited, including the terminal
  event, so an event consumer must keep draining the event queue during
  shutdown or the worker cannot finish.
- **Terminal events are published exactly once, in order.** If `CancelTurn`
  arrives after a turn committed its terminal result but the bounded event
  queue is full, the committed result is still published once, in order,
  and the cancellation is not double-delivered.

## Skill-approval round-trip

Untrusted skills gate execution behind an explicit user decision. The full
round-trip crosses the bridge twice:

1. During the turn, the manager's loop yields a `ConfirmEvent` for an
   untrusted `execute_skill` call and awaits its internal future
   (`ConfirmEvent.wait()`), pausing the agent stream.
2. `_run_bridge_turn` allocates a fresh `request_id`, registers an
   `asyncio.Future` in `pending_approvals`, and emits
   `ApprovalRequested(request_id, turn_id, skill_name, target, kwargs)`.
3. The shell renders an approval card (`[Y] approve / [N] deny`) and enqueues
   `ApproveSkill(request_id)` or `DenySkill(request_id)` on the command queue.
4. The bridge resolves the future; the worker calls `event.allow()` or
   `event.deny()`, unblocking the agent stream (a trailing `deny()` is a
   no-op after `allow()` and unblocks an abandoned request). A denial
   produces a tool result message ("User denied execution of …") so the model
   can continue.

Because the pending-approval map is per-bridge, the decision always refers to
the exact request the user saw; approving a request from a cancelled turn is
rejected as unknown. The trust rules themselves (which skills need
confirmation, fingerprint rechecks at dispatch time) live in `AgentManager`
and are covered in [Skill execution and trust](../skills/skill-execution-and-trust.md).

## Testing

`tests/test_bridge.py` exercises the bridge end-to-end with the real
`AgentManager` and scripted command sequences; `tests/test_bridge_cleanup.py`
pins the cancellation-safety contract (repeated cancellation waits for the
stream's `finally`, shutdown closes a stream suspended at an approval before
its terminal event, approval-cancelled-before-publication still denies the
confirmation, bounded queues keep `StartTurn`/`CancelTurn`/`Shutdown`
responsive, and cancelled-before-publication turns still get exactly one
terminal event); `tests/test_agent_shell.py` covers the shell side of the
queues (command emission and event consumption); `tests/test_trusted_skill.py`
covers the approval round-trip semantics.
