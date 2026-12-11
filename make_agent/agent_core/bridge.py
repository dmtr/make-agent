"""Queue-based protocol between the agent shell and AgentManager.

Two typed asyncio.Queue instances form the boundary:
  command_queue: shell -> AgentManager   (ShellCommand items)
  event_queue:   AgentManager -> shell   (ShellEvent items)

The shell sends commands such as StartTurn or CancelTurn and reads
back events such as TokenEmitted or TurnFinished without ever touching
internal AgentManager callbacks or synchronisation primitives.

:func:`run_shell_bridge` is the generic bridge worker: it drives any
``turn_stream`` callable (StartTurn -> AsyncIterator[AgentEvent]) over the
queues, translating AgentEvents into ShellEvents and handling approvals,
cancellation and shutdown.  :class:`~make_agent.agent_core.AgentManager`
delegates to it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Union
from uuid import uuid4

from .events import (
    AgentEvent,
    CompactEvent,
    ConfirmEvent,
    DoneEvent,
    NoticeEvent,
    TokenEvent,
    ToolDoneEvent,
    ToolStartEvent,
)
from .lifecycle import join_cleanup


# ── commands (shell -> manager) ───────────────────────────────────────────────


@dataclass
class StartTurn:
    """Ask the manager to begin a new agent turn with *message*."""

    message: str
    turn_id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class ApproveSkill:
    """Allow a pending skill-execution request identified by *request_id*."""

    request_id: str


@dataclass
class DenySkill:
    """Deny a pending skill-execution request identified by *request_id*."""

    request_id: str


@dataclass
class CancelTurn:
    """Ask the manager to cancel the currently active turn."""


@dataclass
class Shutdown:
    """Ask the bridge to stop accepting commands and exit cleanly."""


ShellCommand = Union[StartTurn, ApproveSkill, DenySkill, CancelTurn, Shutdown]


# ── events (manager -> shell) ─────────────────────────────────────────────────


@dataclass
class TurnStarted:
    """The manager has accepted a StartTurn command and begun streaming."""

    turn_id: str


@dataclass
class TokenEmitted:
    """A partial LLM token was received."""

    turn_id: str
    text: str


@dataclass
class ToolStarted:
    """A tool call has been dispatched for execution."""

    turn_id: str
    tool_id: str
    name: str
    args: dict
    description: str = ""


@dataclass
class ToolFinished:
    """A tool call completed (successfully or with an error)."""

    turn_id: str
    tool_id: str
    name: str
    output: str
    is_error: bool
    duration_ms: float | None = None


@dataclass
class ApprovalRequested:
    """An untrusted skill requires user confirmation.

    The shell should prompt the user and then enqueue
    ApproveSkill(request_id) or DenySkill(request_id).
    """

    request_id: str
    turn_id: str
    skill_name: str
    target: str
    kwargs: dict


@dataclass
class TurnFinished:
    """The agent turn completed and produced *content* as its final response."""

    turn_id: str
    content: str


@dataclass
class TurnCancelled:
    """The active turn was cancelled (in response to CancelTurn)."""

    turn_id: str


@dataclass
class TurnNotice:
    """The turn ended with a terminal notice, not an answer.

    Distinct from :class:`TurnFinished`: the message must be rendered as a
    notice for *turn_id*, never as the assistant's answer.
    """

    turn_id: str
    message: str


@dataclass
class ManagerError:
    """An error occurred in the bridge or manager orchestration.

    Distinct from tool failures, which appear as ToolFinished(is_error=True).
    """

    message: str
    turn_id: str | None = None


@dataclass
class StatusChanged:
    """The manager moved between idle and busy states."""

    is_busy: bool


@dataclass
class HistoryCompacted:
    """The agent automatically dropped old turns after a context-window error."""

    turn_id: str
    attempt: int
    messages_dropped: int


ShellEvent = Union[
    TurnStarted,
    TokenEmitted,
    ToolStarted,
    ToolFinished,
    ApprovalRequested,
    HistoryCompacted,
    TurnFinished,
    TurnCancelled,
    TurnNotice,
    ManagerError,
    StatusChanged,
]

# A turn_stream accepts a StartTurn command and yields the AgentEvents of one
# agent turn.  Any callable with this shape can be driven by the bridge.
TurnStream = Callable[[StartTurn], AsyncIterator[AgentEvent]]


async def run_shell_bridge(
    turn_stream: TurnStream,
    command_queue: "asyncio.Queue[ShellCommand]",
    event_queue: "asyncio.Queue[ShellEvent]",
) -> None:
    """Drive one active turn at a time, closing it before reporting completion.

    Commands and events support bounded queues with normal backpressure (a
    consumer must keep draining events during shutdown). Repeated idle Cancel
    commands are harmless. External cancellation stops and joins the controller,
    never forwarding a second cancellation into an active stream's cleanup.
    """
    stopping = asyncio.Event()
    controller = asyncio.create_task(
        _bridge_commands(turn_stream, command_queue, event_queue, stopping)
    )
    while True:
        try:
            await asyncio.shield(controller)
            break
        except asyncio.CancelledError:
            if controller.cancelled():
                raise
            stopping.set()
    if stopping.is_set():
        raise asyncio.CancelledError


async def _next_command(command_queue, stopping):
    command = asyncio.create_task(command_queue.get())
    stop = asyncio.create_task(stopping.wait())
    try:
        await asyncio.wait({command, stop}, return_when=asyncio.FIRST_COMPLETED)
        return Shutdown() if stopping.is_set() else command.result()
    finally:
        command.cancel()
        stop.cancel()
        await asyncio.gather(command, stop, return_exceptions=True)


async def _bridge_commands(turn_stream, command_queue, event_queue, stopping):
    active_turn_task = None
    active_turn_id = None
    terminal_emitted = asyncio.Event()
    pending_approvals: dict[str, asyncio.Future[bool]] = {}

    async def cancel_active():
        if active_turn_task is None or active_turn_task.done():
            return
        active_turn_task.cancel()
        await join_cleanup(active_turn_task)
        # A task cancelled before its first instruction cannot publish its
        # own terminal event. Await puts here too: bounded queues are valid.
        if not terminal_emitted.is_set():
            await event_queue.put(TurnCancelled(turn_id=active_turn_id))
            await event_queue.put(StatusChanged(is_busy=False))
            terminal_emitted.set()

    try:
        while True:
            cmd = await _next_command(command_queue, stopping)
            if isinstance(cmd, Shutdown):
                break
            if isinstance(cmd, StartTurn):
                if active_turn_task is not None and not active_turn_task.done():
                    await event_queue.put(
                        ManagerError(
                            message="Turn already active; send CancelTurn first",
                            turn_id=cmd.turn_id,
                        )
                    )
                    continue
                active_turn_id = cmd.turn_id
                terminal_emitted = asyncio.Event()
                await event_queue.put(StatusChanged(is_busy=True))
                await event_queue.put(TurnStarted(turn_id=cmd.turn_id))
                active_turn_task = asyncio.create_task(
                    _run_bridge_turn(
                        turn_stream,
                        cmd,
                        event_queue,
                        pending_approvals,
                        terminal_emitted,
                    )
                )
            elif isinstance(cmd, CancelTurn):
                await cancel_active()
            elif isinstance(cmd, (ApproveSkill, DenySkill)):
                future = pending_approvals.pop(cmd.request_id, None)
                if future is not None and not future.done():
                    future.set_result(isinstance(cmd, ApproveSkill))
                else:
                    await event_queue.put(
                        ManagerError(
                            message=f"Unknown approval request: {cmd.request_id}",
                        )
                    )
    finally:
        await cancel_active()


async def _run_bridge_turn(
    turn_stream: TurnStream,
    cmd: StartTurn,
    event_queue: "asyncio.Queue[ShellEvent]",
    pending_approvals: dict[str, asyncio.Future[bool]],
    turn_terminal_emitted: asyncio.Event,
) -> None:
    """Stream one agent turn, translating AgentEvents into ShellEvents.

    The bridge loop has already emitted StatusChanged(busy) and TurnStarted;
    this worker owns the terminal events and marks *turn_terminal_emitted*
    once they are on the queue.
    """
    turn_id = cmd.turn_id
    current_tool_id: str | None = None
    terminal: ShellEvent = TurnFinished(turn_id=turn_id, content="")
    stream = None
    confirmation = None
    try:
        try:
            stream = turn_stream(cmd)
            async for event in stream:
                if isinstance(event, TokenEvent):
                    await event_queue.put(
                        TokenEmitted(turn_id=turn_id, text=event.text)
                    )
                elif isinstance(event, ToolStartEvent):
                    current_tool_id = str(uuid4())
                    await event_queue.put(
                        ToolStarted(
                            turn_id=turn_id,
                            tool_id=current_tool_id,
                            name=event.name,
                            args=event.args,
                            description=event.description,
                        )
                    )
                elif isinstance(event, ToolDoneEvent):
                    await event_queue.put(
                        ToolFinished(
                            turn_id=turn_id,
                            tool_id=current_tool_id or "",
                            name=event.name,
                            output=event.output,
                            is_error=event.is_error,
                            duration_ms=event.duration_ms,
                        )
                    )
                    current_tool_id = None
                elif isinstance(event, DoneEvent):
                    terminal = TurnFinished(turn_id=turn_id, content=event.content)
                elif isinstance(event, NoticeEvent):
                    terminal = TurnNotice(turn_id=turn_id, message=event.message)
                    break
                elif isinstance(event, ConfirmEvent):
                    confirmation = event
                    request_id = str(uuid4())
                    loop = asyncio.get_running_loop()
                    approval_future: asyncio.Future[bool] = loop.create_future()
                    pending_approvals[request_id] = approval_future
                    await event_queue.put(
                        ApprovalRequested(
                            request_id=request_id,
                            turn_id=turn_id,
                            skill_name=event.skill_name,
                            target=event.target,
                            kwargs=event.kwargs,
                        )
                    )
                    try:
                        allowed = await approval_future
                        if allowed:
                            event.allow()
                        else:
                            event.deny()
                    finally:
                        event.deny()  # No-op after allow; unblock an abandoned request.
                        confirmation = None
                elif isinstance(event, CompactEvent):
                    await event_queue.put(
                        HistoryCompacted(
                            turn_id=turn_id,
                            attempt=event.attempt,
                            messages_dropped=event.messages_dropped,
                        )
                    )
        finally:
            if confirmation is not None:
                confirmation.deny()
            for future in pending_approvals.values():
                future.cancel()
            pending_approvals.clear()
            close = getattr(stream, "aclose", None)
            if close is not None:
                close_task = asyncio.ensure_future(close())
                interrupted = await join_cleanup(close_task)
                close_task.result()
                if interrupted:
                    raise asyncio.CancelledError
    except asyncio.CancelledError:
        terminal = TurnCancelled(turn_id=turn_id)
    except Exception as exc:
        terminal = ManagerError(turn_id=turn_id, message=str(exc))

    async def publish():
        await event_queue.put(terminal)
        await event_queue.put(StatusChanged(is_busy=False))
        turn_terminal_emitted.set()

    # If Cancel arrives after a turn committed its terminal result but while a
    # bounded event queue is full, publish that result exactly once, in order.
    await join_cleanup(asyncio.create_task(publish()))
