---
type: subsystem
title: Shell backend protocol
description: The ShellBackend protocol, ShellCapabilities feature flags, and ManagerShellBackend default adapter that decouple the interactive shell from AgentManager.
tags: [shell, backend, protocol, capabilities, development-api]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-5b4a8280e3009d8f7ff6dc19
    resource: repo://make_agent/agent_shell/backend.py
  - id: openwiki-source-a0ff8c05f9c56dbeaebfeb60
    resource: repo://make_agent/agent_shell/shell.py
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Shell backend protocol

`make_agent/agent_shell/backend.py` is the boundary between
`MakeAgentShell` and an agent runtime. The shell no longer talks to
`AgentManager` directly: it talks to a **backend** — anything that can drive
the shared queue bridge
([bridge protocol](../architecture/bridge-and-events.md): `ShellCommand` in,
`ShellEvent` out) and optionally expose token stats, conversation export, and
per-turn details.

This is a documented development API (README, "Reusable model runtime and
terminal shell (development APIs)"): alternative runtimes can implement the
protocol with their own capabilities, reusing the shell's rendering and input
handling while the default CLI keeps its historical behavior. The API lives in
the development checkout pending a shared-library release.

## The protocol

```python
class ShellBackend(Protocol):
    capabilities: ShellCapabilities

    def run_shell_bridge(self, command_queue, event_queue) -> Awaitable[None]: ...
    def get_token_stats(self) -> dict[str, Any]: ...          # capability: stats
    def export_conversation(self) -> Path | None: ...         # capability: export
    def get_turn_details(self, turn_id: str) -> str: ...       # capability: details
```

Only `capabilities` and `run_shell_bridge` are required at all times; the
remaining methods must be implemented when the matching capability flag is
set, and the shell only ever calls them under that flag.

## `ShellCapabilities` — feature flags

| Flag | Default | Gates |
|---|---|---|
| `streaming_answers` | `True` | The backend emits `TokenEmitted` events. When `False`, the shell ignores token previews entirely and renders only the authoritative `TurnFinished.content` (see [interactive shell](interactive-shell.md)). |
| `stats` | `False` | The `/stats` slash command and `get_token_stats()`. |
| `export` | `False` | The `/export` slash command and `export_conversation()`. |
| `details` | `False` | The per-turn "code & output" panel backed by `get_turn_details(turn_id)` (Ctrl+O). |
| `unknown_commands_to_chat` | `False` | Route unrecognised `/`-input (including multiline) to the agent **verbatim** instead of warning "Unknown command". |

The shell registers only the commands the backend supports at construction
time (`exit`/`quit`/`help` always; `export`/`stats` under their flags), so an
unsupported backend never surfaces a command that would fail.

## `ManagerShellBackend` — the default adapter

Wraps an `AgentManager` and a `session_id` and preserves the shell's
historical pre-backend behavior:

- `run_shell_bridge(command_queue, event_queue)` delegates to
  `AgentManager.run_shell_bridge(session_id, ...)`, which binds the generic
  bridge worker to the session's `astream_events` stream;
- `get_token_stats()` → `manager.get_token_stats(session_id)`;
- `export_conversation()` → `manager.export_conversation(session_id)`;
- `capabilities` = `ShellCapabilities(streaming_answers=True, stats=True,
  export=True)` — the historical manager session streamed tokens and exposed
  stats and export, so the CLI is unchanged.

## Constructor wiring

`MakeAgentShell.__init__` accepts either `backend=` **or** the historical
positional pair `agent_manager, session_id` (plus `model=` for the header and
`memory=` for message history):

- `backend=None` with both manager args → wraps them in
  `ManagerShellBackend`;
- `backend=None` with a missing manager/session → `ValueError`;
- `backend=` → the manager arguments stay unset (kept only for
  backwards compatibility with pre-backend callers/tests), and the shell binds
  `self._capabilities = backend.capabilities`.

Rendering/UI behavior (turn blocks, tools panes, approval cards, keybindings)
stays on [the interactive shell](interactive-shell.md); this page owns only
the protocol and capability boundary.

## Testing

`tests/test_shell_backend.py` pins the boundary: the constructor accepts
`backend=` with capabilities or the old positional pair; without
`stats`/`export` flags the commands are hidden; the manager backend delegates
to the manager session; a missing manager/backend raises; final-only backends
ignore tokens and render `TurnFinished.content`; notices are stored per turn
and never rendered as the answer; `unknown_commands_to_chat` routes unknown
`/`-input verbatim (default still warns); stats accounting goes through
`get_token_stats()` only under the flag; the details panel renders backend
details for the viewed turn, caches until finished, is absent without the
capability, and renders backend failures as "unavailable"; and stale turn
events are ignored.
