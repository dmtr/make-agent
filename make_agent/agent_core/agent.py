"""Session management: AgentManager and related types."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from contextlib import nullcontext
from pathlib import Path
from typing import AsyncIterator, Callable
from uuid import uuid4

from make_agent.protocols import ToolHandlerProtocol

from .tracing import TraceSink, TurnTrace
from .bridge import (
    ShellCommand,
    ShellEvent,
    StartTurn,
    run_shell_bridge as run_bridge_worker,
)
from .events import (
    AgentEvent,
    CompactEvent,
    ConfirmEvent,
    DoneEvent,
    TokenEvent,
    ToolDoneEvent,
    ToolStartEvent,
    UsageEvent,
)
from .export import export_conversation
from .loop import (
    AgentConfig,
    AgenticLoop,
    CompactCallback,
    MessageCallback,
    OutputLimitError,
    TokenCallback,
    ToolCallback,
    UsageCallback,
)
from .middleware import MiddlewareBase, Request, Response, SessionMiddleware

logger = logging.getLogger(__name__)


class SessionNotFoundError(Exception):
    pass


class AgentManager:
    def __init__(
        self,
        tool_handler: ToolHandlerProtocol,
        middlewares: list[MiddlewareBase] | None = None,
        *,
        trace_sink: TraceSink | None = None,
    ) -> None:
        self._trace_sink = trace_sink
        self._tool_handler = tool_handler
        self._middlewares: list[MiddlewareBase] = (
            middlewares if middlewares is not None else []
        )
        self._sessions: dict[str, AgenticLoop] = {}
        self._skill_files_lock = asyncio.Lock()
        # Injected handlers can opt in to content-bound approvals by supplying
        # a fingerprint, even if their skills are not stored on disk.
        self._get_skill_fingerprint: Callable[[str], bytes | None] | None = getattr(
            tool_handler, "get_skill_fingerprint", None
        )

    @staticmethod
    def get_session_id() -> str:
        return str(uuid4())

    def create_session(self, config: AgentConfig, *, resume: bool = False) -> str:
        """Start fresh unless an internal caller explicitly requests a checkpoint."""
        if resume and not config.session_id:
            raise ValueError("Resuming requires a session ID.")
        session_id = config.session_id or self.get_session_id()
        if session_id in self._sessions:
            raise ValueError(f"Session {session_id!r} is already active.")
        stores = [
            mw
            for mw in self._middlewares
            if isinstance(mw, SessionMiddleware) and mw.checkpoints
        ]
        state = None
        if resume:
            if not stores:
                raise ValueError("Resume requires SessionMiddleware(checkpoints=True).")
            state = stores[0].load_checkpoint(session_id)
            if state is None:
                raise SessionNotFoundError(
                    f"No checkpoint available for {session_id!r}."
                )
        elif config.session_id and any(mw.has_checkpoint(session_id) for mw in stores):
            raise ValueError(
                f"A checkpoint already exists for {session_id!r}. "
                "Use resume=True or choose a new session ID."
            )
        if state and state["model"] != config.model:
            raise ValueError("Cannot resume conversation state with a different model.")
        loop = AgenticLoop(
            config._replace(session_id=session_id),
            self._tool_handler,
        )
        if state is not None:
            loop._messages = state["messages"]
        self._sessions[session_id] = loop
        return session_id

    def get_agent(self, session_id: str) -> AgenticLoop:
        try:
            return self._sessions[session_id]
        except KeyError:
            raise SessionNotFoundError(f"Session with id {session_id} not found.")

    async def arun_agent(self, session_id: str, message: str) -> str:
        """Run one agent turn and return the final reply text.

        When the agent encounters an untrusted skill, a :class:`ConfirmEvent`
        is yielded.  Because there is no interactive user in this mode,
        the event is auto-denied so the agent can continue with an error
        message instead of deadlocking forever.
        """
        result = ""
        async for event in self.astream_events(session_id, message):
            if isinstance(event, DoneEvent):
                result = event.content
            elif isinstance(event, ConfirmEvent):
                # No interactive user available — deny untrusted skills
                # so the agent receives a denial message instead of hanging.
                event.deny()
        return result

    def _approval_fingerprint(self, name: str, managed: bool) -> bytes | None:
        if self._get_skill_fingerprint is None:
            return None
        try:
            return self._get_skill_fingerprint(name)
        except (ValueError, OSError, sqlite3.Error):
            if not managed:
                raise
            return None

    async def _stream_events_core(self, request: Request) -> AsyncIterator[AgentEvent]:
        """Core event-streaming logic. Compact-and-retry is handled by the loop itself."""
        loop = self.get_agent(request.session_id)
        async for event in self._run_loop(loop, request.message, request.trace):
            if request.trace:
                request.trace.observe(event)
            yield event

    async def _run_loop(
        self, loop: AgenticLoop, message: str, trace: TurnTrace | None = None
    ) -> AsyncIterator[AgentEvent]:
        """Iterate one agent turn, translating callbacks to AgentEvents."""
        stream = (
            loop.astream(message, observer=trace) if trace else loop.astream(message)
        )
        async for cb in stream:
            if isinstance(cb, CompactCallback):
                yield CompactEvent(
                    attempt=cb.attempt, messages_dropped=cb.messages_dropped
                )
            elif isinstance(cb, TokenCallback):
                yield TokenEvent(text=cb.message)
            elif isinstance(cb, MessageCallback):
                yield DoneEvent(content=cb.message)
            elif isinstance(cb, UsageCallback):
                yield UsageEvent(
                    model=cb.model,
                    input_tokens=cb.input_tokens,
                    output_tokens=cb.output_tokens,
                )
            elif isinstance(cb, ToolCallback):
                is_skill = cb.tool_name == "execute_skill"
                managed_csv = False
                needs_confirmation = False
                requested_fingerprint = None
                if is_skill:
                    skill_name = cb.tool_args.get("name", "")
                    # Show the exact command that execute_skill will run, not
                    # a separate legacy "target" argument.
                    command = cb.tool_args.get("command", "")
                    managed = getattr(self._tool_handler, "managed", None)
                    managed_csv = bool(managed and skill_name in managed.selected)
                    needs_confirmation = not self._tool_handler.is_skill_trusted(
                        skill_name
                    )
                    if needs_confirmation:
                        requested_fingerprint = self._approval_fingerprint(
                            skill_name, managed_csv
                        )
                        if managed_csv and requested_fingerprint is None:
                            message = f"Could not verify the selected revision of '{skill_name}'. Review the active revision before retrying."
                            cb.set_response(message, is_error=True)
                            if trace:
                                trace.unverified_skill(skill_name)
                            yield ToolDoneEvent(
                                cb.tool_name, message, True, error="approval_recheck"
                            )
                            continue
                        confirm = ConfirmEvent(
                            skill_name=skill_name,
                            target=command,
                            kwargs={},
                            fingerprint=requested_fingerprint,
                            managed_csv=managed_csv,
                        )
                        yield confirm
                        allowed = await confirm.wait()
                        if trace:
                            trace.decision(allowed)
                        if not allowed:
                            denial = (
                                f"User denied execution of '{skill_name}/{command}'"
                            )
                            cb.set_response(denial)
                            continue
                    elif trace:
                        try:
                            digest = getattr(
                                self._tool_handler, "trusted_fingerprint", None
                            )
                            if digest:
                                requested_fingerprint = digest(skill_name)
                        except Exception:
                            logger.warning("Trusted fingerprint unavailable for trace")
                yield ToolStartEvent(
                    fingerprint=requested_fingerprint,
                    managed_csv=managed_csv,
                    name=cb.tool_name,
                    args=cb.tool_args.copy(),
                    description=cb.description,
                )
                start_time = time.monotonic()
                # A different session can change skill files while an event is
                # yielded. Recheck at dispatch and exclude concurrent tool writes
                # while Make can still read the skill file.
                touches_skill_files = is_skill or cb.tool_name in {
                    "create_skill",
                    "write_file",
                    "edit_file",
                }
                lock = self._skill_files_lock if touches_skill_files else nullcontext()
                async with lock:
                    approval_error = None
                    if is_skill and not needs_confirmation:
                        if not self._tool_handler.is_skill_trusted(skill_name):
                            approval_error = (
                                f"Skill '{skill_name}' changed before execution."
                            )
                    elif is_skill and self._get_skill_fingerprint is not None:
                        if requested_fingerprint is None:
                            approval_error = (
                                f"Could not read skill '{skill_name}' for approval."
                            )
                        elif requested_fingerprint != self._approval_fingerprint(
                            skill_name, managed_csv
                        ):
                            approval_error = (
                                f"Could not verify the approved revision of '{skill_name}' before execution."
                                if managed_csv
                                else f"Skill '{skill_name}' changed before execution."
                            )
                    if approval_error is None:
                        result = await self._tool_handler.execute(
                            cb.tool_name, cb.tool_args, loop._max_tool_output
                        )
                    else:
                        result = self._tool_handler.get_tool_result(
                            "",
                            f"{approval_error} Retry the command to request fresh approval.",
                            1,
                            loop._max_tool_output,
                        )
                cb.set_response(result.output, is_error=result.is_error)
                duration_ms = (time.monotonic() - start_time) * 1000
                cb.duration_ms = duration_ms
                yield ToolDoneEvent(
                    name=cb.tool_name,
                    output=result.output,
                    is_error=result.is_error,
                    duration_ms=duration_ms,
                    error="approval_recheck"
                    if approval_error
                    else result.output
                    if managed_csv
                    and result.is_error
                    and result.output in ("first_value_invalid", "value_invalid")
                    else "tool_error"
                    if result.is_error
                    else None,
                )

    def _build_chain(self) -> Callable[[Request], AsyncIterator[AgentEvent]]:
        """Build the middleware chain; first middleware in the list is innermost."""
        current: Callable[[Request], AsyncIterator[AgentEvent]] = (
            self._stream_events_core
        )
        for mw in self._middlewares:
            prev = current

            def make_wrapper(
                _mw: MiddlewareBase,
                _prev: Callable[[Request], AsyncIterator[AgentEvent]],
            ) -> Callable[[Request], AsyncIterator[AgentEvent]]:
                return lambda req: _mw(req, _prev)

            current = make_wrapper(mw, prev)
        return current

    async def astream_events(
        self, session_id: str, message: str, *, turn_id: str | None = None
    ) -> AsyncIterator[AgentEvent]:
        """Stream :class:`AgentEvent` objects for one agent turn.

        Tool execution and skill confirmation are handled internally.
        Yields :class:`ConfirmEvent` for untrusted skills — the consumer must
        call :meth:`~ConfirmEvent.allow` or :meth:`~ConfirmEvent.deny` to
        unblock the generator.
        After the stream is exhausted or the response is truncated, ``after_response``
        is called on each middleware in order (innermost first). The caller then
        receives :class:`OutputLimitError` if the response was truncated.
        """
        request = Request(session_id=session_id, message=message)

        if self._trace_sink is not None:
            loop = self.get_agent(session_id)
            request.trace = TurnTrace(
                self._trace_sink,
                session_id,
                turn_id or str(uuid4()),
                loop.model,
                loop._reasoning_effort,
            )
        status = "failed"
        try:
            async for event in self._stream_turn(request):
                yield event
            status = "completed"
        except (asyncio.CancelledError, GeneratorExit):
            status = "cancelled"
            raise
        finally:
            if request.trace:
                request.trace.finish(status)

    async def _stream_turn(self, request: Request) -> AsyncIterator[AgentEvent]:
        session_id = request.session_id
        content = ""
        input_tokens = 0
        output_tokens = 0
        model = ""

        truncation: OutputLimitError | None = None
        try:
            async for event in self._build_chain()(request):
                if isinstance(event, DoneEvent):
                    content = event.content
                elif isinstance(event, UsageEvent):
                    input_tokens += event.input_tokens
                    output_tokens += event.output_tokens
                    model = event.model
                yield event
        except OutputLimitError as exc:
            truncation = exc
            content = exc.partial_content

        state = None
        if any(
            isinstance(mw, SessionMiddleware) and mw.checkpoints
            for mw in self._middlewares
        ):
            state = self.get_agent(session_id).conversation_state()
        response = Response(
            session_id=session_id,
            content=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=model,
            conversation_state=state,
        )
        for mw in self._middlewares:
            await mw.after_response(request, response)
        if truncation is not None:
            raise truncation

    def export_conversation(self, session_id: str) -> Path | None:
        loop = self.get_agent(session_id)
        if loop.messages:
            return export_conversation(loop.messages, loop.model)
        return None

    def get_token_stats(self, session_id: str) -> dict:
        """Return aggregated token usage for *session_id*, or an empty dict when unavailable."""
        for mw in self._middlewares:
            if isinstance(mw, SessionMiddleware):
                return mw._memory.get_session_stats(session_id)
        return {}

    # ── queue bridge ──────────────────────────────────────────────────────────

    async def run_shell_bridge(
        self,
        session_id: str,
        command_queue: asyncio.Queue[ShellCommand],
        event_queue: asyncio.Queue[ShellEvent],
    ) -> None:
        """Run the manager-owned bridge that mediates between the shell and a session.

        Delegates to the generic :func:`~make_agent.agent_core.bridge.run_shell_bridge`
        worker with *turn_stream* bound to this manager's session event stream.
        Reads :class:`ShellCommand` items from *command_queue* and writes
        :class:`ShellEvent` items to *event_queue*.  Runs until a
        :class:`Shutdown` command is received.

        Only one active turn per session is allowed.  A :class:`StartTurn`
        received while a turn is running is rejected with a
        :class:`ManagerError`.
        """

        def turn_stream(cmd: StartTurn) -> AsyncIterator[AgentEvent]:
            return self.astream_events(session_id, cmd.message, turn_id=cmd.turn_id)

        await run_bridge_worker(turn_stream, command_queue, event_queue)
