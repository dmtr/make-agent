"""Backend boundary between :class:`MakeAgentShell` and an agent runtime.

The shell no longer talks to :class:`~make_agent.agent_core.AgentManager`
directly.  It talks to a *backend*: anything that can drive the shared
queue bridge (:class:`~make_agent.agent_core.ShellCommand` /
:class:`~make_agent.agent_core.ShellEvent`) and optionally expose token
stats, conversation export and per-turn details.

``ManagerShellBackend`` is the default adapter over an AgentManager session
and preserves the shell's historical behaviour.  Alternative runtimes
(e.g. Arian) implement the same protocol with their own capabilities.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Protocol

from make_agent.agent_core import AgentManager, ShellCommand, ShellEvent


@dataclass(frozen=True)
class ShellCapabilities:
    """Feature flags a backend declares for the shell.

    ``streaming_answers``: the backend emits :class:`TokenEmitted` events;
      when False the shell ignores tokens and renders the authoritative
      ``TurnFinished.content`` only.
    ``stats`` / ``export``: expose ``/stats`` and ``/export`` commands.
    ``details``: support the per-turn "code & output" panel backed by
      ``get_turn_details(turn_id)``.
    ``unknown_commands_to_chat``: route unrecognised ``/``-input (e.g.
      ``/code`` blocks, including multiline) to the agent verbatim instead
      of warning.
    """

    streaming_answers: bool = True
    stats: bool = False
    export: bool = False
    details: bool = False
    unknown_commands_to_chat: bool = False


class ShellBackend(Protocol):
    """Protocol every MakeAgentShell backend must satisfy.

    Only ``capabilities`` and :meth:`run_shell_bridge` are required at all
    times; the remaining methods must be implemented when the matching
    capability flag is set, and the shell only calls them under that flag.
    """

    capabilities: ShellCapabilities

    def run_shell_bridge(
        self,
        command_queue: asyncio.Queue[ShellCommand],
        event_queue: asyncio.Queue[ShellEvent],
    ) -> Awaitable[None]:
        """Drive the shared queue bridge until a Shutdown command arrives."""
        ...

    def get_token_stats(self) -> dict[str, Any]:
        """Aggregated token usage for the shell session, or an empty dict."""
        ...

    def export_conversation(self) -> Path | None:
        """Export the conversation, returning the written path if any."""
        ...

    def get_turn_details(self, turn_id: str) -> str:
        """Human-readable "code & output" details for one finished turn."""
        ...


class ManagerShellBackend:
    """Default backend: an :class:`AgentManager` session behind the bridge.

    Preserves the shell's pre-backend session APIs — the shell keeps using
    manager-level token stats and conversation export unchanged.
    """

    def __init__(self, manager: AgentManager, session_id: str) -> None:
        self._manager = manager
        self._session_id = session_id
        self.capabilities = ShellCapabilities(
            streaming_answers=True, stats=True, export=True
        )

    async def run_shell_bridge(
        self,
        command_queue: asyncio.Queue[ShellCommand],
        event_queue: asyncio.Queue[ShellEvent],
    ) -> None:
        await self._manager.run_shell_bridge(
            self._session_id, command_queue, event_queue
        )

    def get_token_stats(self) -> dict[str, Any]:
        return self._manager.get_token_stats(self._session_id)

    def export_conversation(self) -> Path | None:
        return self._manager.export_conversation(self._session_id)
