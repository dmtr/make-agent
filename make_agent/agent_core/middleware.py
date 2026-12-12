"""Middleware types for :class:`~make_agent.agent_core.AgentManager`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Callable

from make_agent.agent_core.events import AgentEvent
from make_agent.protocols import MemoryProtocol
from .tracing import TurnTrace


@dataclass
class Request:
    """Represents one agent turn entering the middleware chain."""

    session_id: str
    message: str
    trace: TurnTrace | None = None


@dataclass
class Response:
    """Fully-built result after a turn's event stream is exhausted."""

    session_id: str
    content: str
    input_tokens: int
    output_tokens: int
    model: str
    conversation_state: dict | None = None


class MiddlewareBase:
    """Base class providing a pass-through ``__call__`` and no-op ``after_response``.

    Subclass this and override the methods you need; everything else is a no-op.
    """

    def __call__(
        self,
        request: Request,
        call_next: Callable[[Request], AsyncIterator[AgentEvent]],
    ) -> AsyncIterator[AgentEvent]:
        async def _passthrough():
            async for event in call_next(request):
                yield event

        return _passthrough()

    async def after_response(self, request: Request, response: Response) -> None:
        pass


class SessionMiddleware(MiddlewareBase):
    """Pass-through middleware that persists messages and token usage after each turn."""

    def __init__(self, memory: MemoryProtocol, *, checkpoints: bool = False) -> None:
        self._memory = memory
        self.checkpoints = checkpoints

    def has_checkpoint(self, session_id: str) -> bool:
        return self._memory.has_conversation(session_id)

    def load_checkpoint(self, session_id: str) -> dict | None:
        return self._memory.load_conversation(session_id)

    def __call__(
        self,
        request: Request,
        call_next: Callable[[Request], AsyncIterator[AgentEvent]],
    ) -> AsyncIterator[AgentEvent]:
        async def _passthrough():
            async for event in call_next(request):
                yield event

        return _passthrough()

    async def after_response(self, request: Request, response: Response) -> None:
        self._memory.store(request.session_id, "user", request.message)
        self._memory.store(response.session_id, "agent", response.content)
        if self.checkpoints and response.conversation_state is not None:
            self._memory.save_conversation(
                response.session_id, response.conversation_state
            )
        if response.model:
            self._memory.record_token_usage(
                response.session_id,
                response.model,
                response.input_tokens,
                response.output_tokens,
            )
