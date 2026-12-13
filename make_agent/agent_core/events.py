"""Agent event types shared by runtime loops and the terminal queue bridge."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field


@dataclass
class TokenEvent:
    """A partial token streamed from the LLM."""

    text: str


@dataclass
class ToolStartEvent:
    """The LLM requested a tool call; execution is about to begin."""

    name: str
    args: dict
    description: str = ""
    fingerprint: bytes | None = None
    managed_csv: bool = False


@dataclass
class ToolDoneEvent:
    """A tool call completed."""

    name: str
    output: str
    is_error: bool
    duration_ms: float | None = None
    error: str | None = None


@dataclass
class DoneEvent:
    """The runtime accepted a final answer according to its own turn policy."""

    content: str


@dataclass
class ConfirmEvent:
    """An untrusted skill requires user confirmation before execution.

    The manager awaits :meth:`wait` after yielding this event.  The shell
    (or any consumer) must call :meth:`allow` or :meth:`deny` to unblock it.
    """

    skill_name: str
    target: str
    kwargs: dict
    _future: asyncio.Future[bool] = field(
        default_factory=lambda: asyncio.get_event_loop().create_future(), repr=False
    )

    fingerprint: bytes | None = None
    managed_csv: bool = False

    def allow(self) -> None:
        if not self._future.done():
            self._future.set_result(True)

    def deny(self) -> None:
        if not self._future.done():
            self._future.set_result(False)

    async def wait(self) -> bool:
        return await self._future


@dataclass
class UsageEvent:
    """Token usage reported after each LLM model turn."""

    model: str
    input_tokens: int
    output_tokens: int


@dataclass
class CompactEvent:
    """History was compacted (oldest turns dropped) after a context-window error."""

    attempt: int
    messages_dropped: int


@dataclass
class NoticeEvent:
    """A terminal notice from the agent that is distinct from the answer.

    Consumes the turn terminally like :class:`DoneEvent`, but the message is
    rendered as a notice (never as the assistant's answer).
    """

    message: str


AgentEvent = (
    TokenEvent
    | ToolStartEvent
    | ToolDoneEvent
    | DoneEvent
    | ConfirmEvent
    | UsageEvent
    | CompactEvent
    | NoticeEvent
)
