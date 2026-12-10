"""Shell backend contract: capabilities, final-only answers, notices, details."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

import pytest

from make_agent.agent_core import (
    ShellCommand,
    ShellEvent,
    Shutdown,
    StartTurn,
    StatusChanged,
    TokenEmitted,
    TurnCancelled,
    TurnFinished,
    TurnNotice,
    TurnStarted,
)
from make_agent.agent_shell.backend import ManagerShellBackend, ShellCapabilities
from make_agent.agent_shell.shell import MakeAgentShell, TurnBlock


class FakeBackend:
    """Minimal in-process backend for shell-level tests."""

    def __init__(self, capabilities: ShellCapabilities) -> None:
        self.capabilities = capabilities
        self.commands: list[ShellCommand] = []
        self.token_stats: dict[str, Any] = {}
        self.export_path: Optional[Path] = None
        self.turn_details: dict[str, str] = {}
        self.details_calls: list[str] = []

    async def run_shell_bridge(
        self,
        command_queue: asyncio.Queue[ShellCommand],
        event_queue: asyncio.Queue[ShellEvent],
    ) -> None:
        # Drain commands so Shutdown never blocks the queue.
        while True:
            cmd = await command_queue.get()
            self.commands.append(cmd)
            if isinstance(cmd, Shutdown):
                return
            if isinstance(cmd, StartTurn):
                await event_queue.put(StatusChanged(is_busy=True))
                await event_queue.put(TurnStarted(turn_id=cmd.turn_id))
                await event_queue.put(TurnFinished(turn_id=cmd.turn_id, content="done"))
                await event_queue.put(StatusChanged(is_busy=False))

    def get_token_stats(self) -> dict[str, Any]:
        return self.token_stats

    def export_conversation(self) -> Optional[Path]:
        return self.export_path

    def get_turn_details(self, turn_id: str) -> str:
        self.details_calls.append(turn_id)
        return self.turn_details.get(turn_id, f"no details for {turn_id}")


def _stats_dict(total: int, input_t: int = 0, output_t: int = 0) -> dict[str, Any]:
    return {
        "total_tokens": total,
        "input_tokens": input_t,
        "output_tokens": output_t,
        "models": ["fake-model"],
    }


# ── constructor / capabilities ────────────────────────────────────────────────


def test_backend_constructor_with_capabilities():
    backend = FakeBackend(ShellCapabilities(stats=True, export=True, details=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    assert shell._backend is backend
    assert {"exit", "quit", "help", "stats", "export"} <= shell._commands.keys()


def test_backend_without_stats_export_hides_commands():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    assert "stats" not in shell._commands
    assert "export" not in shell._commands
    assert {"exit", "quit", "help"} <= shell._commands.keys()


def test_old_positional_constructor_builds_manager_backend():
    from unittest.mock import MagicMock

    manager = MagicMock()
    shell = MakeAgentShell(manager, "sid", "fake-model")
    assert isinstance(shell._backend, ManagerShellBackend)
    assert shell._agent_manager is manager
    # Historical default manager behavior: stats and export exposed.
    assert "stats" in shell._commands
    assert "export" in shell._commands


def test_manager_backend_delegates_to_manager_session():
    from unittest.mock import MagicMock

    manager = MagicMock()
    backend = ManagerShellBackend(manager, "sid")
    backend.get_token_stats()
    manager.get_token_stats.assert_called_once_with("sid")
    backend.export_conversation()
    manager.export_conversation.assert_called_once_with("sid")
    assert backend.capabilities.stats
    assert backend.capabilities.export
    assert backend.capabilities.streaming_answers
    assert not backend.capabilities.details


def test_backend_constructor_requires_manager_or_backend():
    with pytest.raises(ValueError):
        MakeAgentShell(model="fake-model")


# ── final-only answers (no token streaming) ──────────────────────────────────


@pytest.mark.asyncio
async def test_final_only_backend_ignores_tokens_renders_content():
    backend = FakeBackend(ShellCapabilities(streaming_answers=False))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    turn = shell._state.new_turn("hello", turn_id="t1")
    shell._refresh = lambda: None

    await shell._event_queue.put(TokenEmitted(turn_id="t1", text="ignored "))
    await shell._event_queue.put(TokenEmitted(turn_id="t1", text="tokens"))
    await shell._event_queue.put(TurnStarted(turn_id="t1"))
    await shell._event_queue.put(
        TurnFinished(turn_id="t1", content="Authoritative\nfinal answer")
    )

    await shell._consume_turn_events(turn, "t1")

    assert turn.response_lines == ["Authoritative", "final answer"]
    assert turn.state == "done"


@pytest.mark.asyncio
async def test_streaming_backend_content_overrides_streamed_text():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    turn = shell._state.new_turn("hello", turn_id="t1")
    shell._refresh = lambda: None

    await shell._event_queue.put(TokenEmitted(turn_id="t1", text="partial…"))
    await shell._event_queue.put(TurnFinished(turn_id="t1", content="Final content"))
    await shell._consume_turn_events(turn, "t1")

    # TurnFinished.content is authoritative even when tokens streamed.
    assert turn.response_lines == ["Final content"]


# ── notices ────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_notices_stored_per_turn_never_answer():
    backend = FakeBackend(ShellCapabilities(streaming_answers=False))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    turn = shell._state.new_turn("hello", turn_id="t1")
    shell._refresh = lambda: None

    await shell._event_queue.put(TurnNotice(turn_id="t1", message="budget spent"))
    await shell._consume_turn_events(turn, "t1")

    assert turn.notices == ["budget spent"]
    assert turn.response_lines == []
    assert turn.state == "done"

    rendered = turn.render_response()
    assert "budget spent" in rendered


def test_notice_rendering_is_distinct_from_answer():
    turn = TurnBlock(
        user_message="q",
        response_lines=["the answer"],
        notices=["a notice"],
        state="done",
    )
    rendered = turn.render_response()
    assert "the answer" in rendered
    assert "a notice" in rendered
    # The notice line is prefixed, never merged into the answer text.
    assert "  ℹ a notice" in rendered


# ── unknown command routing ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_unknown_commands_routed_to_chat_verbatim():
    backend = FakeBackend(ShellCapabilities(unknown_commands_to_chat=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")

    sent: list[str] = []

    async def fake_run_turn(message: str) -> None:
        sent.append(message)

    shell._run_turn = fake_run_turn  # type: ignore[method-assign]

    multiline = "/code\nprint('hello')\nprint('world')"
    should_exit = shell._dispatch_command(multiline)
    await asyncio.sleep(0.01)  # let the scheduled fake turn run

    assert should_exit is False
    assert sent == [multiline]
    assert shell._state.current_alert is None


@pytest.mark.asyncio
async def test_unknown_command_chat_route_preserves_full_composer_text():
    backend = FakeBackend(ShellCapabilities(unknown_commands_to_chat=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")

    sent: list[str] = []

    async def fake_run_turn(message: str) -> None:
        sent.append(message)

    shell._run_turn = fake_run_turn  # type: ignore[method-assign]

    # The shell passes the raw composer text as `original`; it must reach
    # the agent with leading/trailing whitespace and newlines intact.
    raw = "  /code\nx = 1\ny = 2  \n"
    should_exit = shell._dispatch_command(raw.strip(), original=raw)
    await asyncio.sleep(0.01)  # let the scheduled fake turn run

    assert should_exit is False
    assert sent == [raw]


@pytest.mark.asyncio
async def test_unknown_command_default_still_warns():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")

    sent: list[str] = []

    async def fake_run_turn(message: str) -> None:
        sent.append(message)

    shell._run_turn = fake_run_turn  # type: ignore[method-assign]

    should_exit = shell._dispatch_command("/nonsense arg")

    assert should_exit is False
    assert sent == []
    assert shell._state.current_alert is not None
    assert "Unknown command" in shell._state.current_alert.message


@pytest.mark.asyncio
async def test_known_commands_still_dispatch_with_chat_routing():
    backend = FakeBackend(ShellCapabilities(unknown_commands_to_chat=True, stats=True))
    backend.token_stats = _stats_dict(42, 20, 22)
    shell = MakeAgentShell(backend=backend, model="fake-model")

    sent: list[str] = []

    async def fake_run_turn(message: str) -> None:
        sent.append(message)

    shell._run_turn = fake_run_turn  # type: ignore[method-assign]

    shell._dispatch_command("/stats")

    assert sent == []
    assert "42" in shell._state.current_alert.message


# ── token stats capability ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_turn_token_accounting_via_backend_stats():
    backend = FakeBackend(ShellCapabilities(stats=True))
    backend.token_stats = _stats_dict(100, 40, 60)
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._refresh = lambda: None

    turn = shell._state.new_turn("hello", turn_id="t1")
    await shell._event_queue.put(TurnFinished(turn_id="t1", content="ok"))
    await shell._consume_turn_events(turn, "t1")

    assert turn.tokens == 100
    assert shell._state.total_tokens == 100


@pytest.mark.asyncio
async def test_stats_capability_off_means_no_backend_call():
    class NoStatsBackend(FakeBackend):
        def get_token_stats(self) -> dict[str, Any]:
            raise AssertionError("get_token_stats must not be called")

    backend = NoStatsBackend(ShellCapabilities(stats=False))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._refresh = lambda: None

    turn = shell._state.new_turn("hello", turn_id="t1")
    await shell._event_queue.put(TurnFinished(turn_id="t1", content="ok"))
    await shell._consume_turn_events(turn, "t1")

    assert turn.tokens == 0


# ── per-turn details panel ─────────────────────────────────────────────────────


def test_details_panel_renders_backend_details_for_viewed_turn():
    backend = FakeBackend(ShellCapabilities(details=True))
    backend.turn_details = {"t1": "details for turn one", "t2": "code for two"}
    shell = MakeAgentShell(backend=backend, model="fake-model")

    first = shell._state.new_turn("first", turn_id="t1")
    shell._state.finish_turn(first)
    second = shell._state.new_turn("second", turn_id="t2")
    shell._state.finish_turn(second)

    shell._state.details_visible = True

    # Viewing the latest turn shows its details.
    assert "code for two" in shell._render_tools()

    # Navigate to the previous turn: its details are shown instead.
    shell._state.viewed_turn_index = 0
    assert "details for turn one" in shell._render_tools()
    assert shell._details_cache["t1"] == "details for turn one"

    # The response pane stays stable while navigating.
    assert "first" in shell._render_response()
    shell._state.viewed_turn_index = None
    assert "second" in shell._render_response()


def test_details_live_until_finished_then_cached():
    backend = FakeBackend(ShellCapabilities(details=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    turn = shell._state.new_turn("hello", turn_id="t1")
    shell._state.details_visible = True

    backend.turn_details["t1"] = "partial"
    assert shell._render_tools() == "partial"  # live read while streaming
    backend.turn_details["t1"] = "final details"
    assert "final details" in shell._render_tools()  # still live, not frozen
    assert shell._details_cache == {}  # nothing cached while streaming

    shell._state.finish_turn(turn)
    assert "final details" in shell._render_tools()
    assert shell._details_cache["t1"] == "final details"  # cached once finished

    backend.turn_details["t1"] = "changed later"
    assert "final details" in shell._render_tools()  # cached value served


def test_details_panel_off_without_capability():
    backend = FakeBackend(ShellCapabilities(details=False))
    backend.turn_details = {"t1": "hidden details"}
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._state.new_turn("first", turn_id="t1")
    shell._state.details_visible = True

    # Capability off: always the tools view, backend never called.
    assert backend.details_calls == []
    assert "hidden details" not in shell._render_tools()


def test_details_backend_failure_rendered_as_unavailable():
    class FailingDetailsBackend(FakeBackend):
        def get_turn_details(self, turn_id: str) -> str:
            self.details_calls.append(turn_id)
            raise RuntimeError("boom")

    backend = FailingDetailsBackend(ShellCapabilities(details=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    turn = shell._state.new_turn("first", turn_id="t1")
    shell._state.finish_turn(turn)
    shell._state.details_visible = True
    assert "details unavailable" in shell._render_tools()


# ── stale event filtering ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_stale_turn_events_are_ignored():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    turn = shell._state.new_turn("hello", turn_id="t-current")
    shell._refresh = lambda: None

    await shell._event_queue.put(TokenEmitted(turn_id="t-stale", text="junk"))
    await shell._event_queue.put(TurnCancelled(turn_id="t-stale"))
    await shell._event_queue.put(TokenEmitted(turn_id="t-current", text="live "))
    await shell._event_queue.put(TurnFinished(turn_id="t-current", content="done"))

    await shell._consume_turn_events(turn, "t-current")

    # The stale cancelled turn must not have ended the live turn.
    assert turn.state == "done"
    assert turn.response_lines == ["done"]


# ── exact-command-only boundary (unknown_commands_to_chat) ───────────────────


@pytest.mark.asyncio
async def test_chat_routing_requires_exact_command_only_input():
    backend = FakeBackend(ShellCapabilities(unknown_commands_to_chat=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    sent: list[str] = []

    async def fake_run_turn(message: str) -> None:
        sent.append(message)

    shell._run_turn = fake_run_turn  # type: ignore[method-assign]

    # "/help" followed by prose is chat content, not the help command.
    assert shell._dispatch_command("/help\nplease summarize") is False
    await asyncio.sleep(0.01)  # let the scheduled fake turn run and release
    assert sent == ["/help\nplease summarize"]

    # "/exit code …" is chat content, not the exit command.
    assert shell._dispatch_command("/exit code to review") is False
    await asyncio.sleep(0.01)
    assert sent[-1] == "/exit code to review"

    # Exact command-only input still dispatches.
    assert shell._dispatch_command("/exit") is True
    assert shell._dispatch_command("/help") is False
    assert sent == ["/help\nplease summarize", "/exit code to review"]
    # The exact /help dispatch rendered help; it did not go to chat.
    assert shell._state.current_alert is not None


@pytest.mark.asyncio
async def test_chat_routing_sends_unsupported_stats_export_to_chat():
    backend = FakeBackend(ShellCapabilities(unknown_commands_to_chat=True))
    shell = MakeAgentShell(backend=backend, model="fake-model")
    assert "stats" not in shell._commands
    assert "export" not in shell._commands

    sent: list[str] = []

    async def fake_run_turn(message: str) -> None:
        sent.append(message)

    shell._run_turn = fake_run_turn  # type: ignore[method-assign]

    shell._dispatch_command("/stats")
    await asyncio.sleep(0.01)  # let the scheduled fake turn run and release
    shell._dispatch_command("/export")
    await asyncio.sleep(0.01)
    assert sent == ["/stats", "/export"]
    assert shell._state.current_alert is None


# ── rapid double Enter: single active turn ────────────────────────────────────


@pytest.mark.asyncio
async def test_rapid_double_enter_reserves_single_turn():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._refresh = lambda: None

    bridge = asyncio.create_task(
        backend.run_shell_bridge(shell._command_queue, shell._event_queue)
    )

    shell._start_turn("first")
    # A second Enter arrives before the event loop runs the first task.
    shell._start_turn("second")

    await asyncio.sleep(0.05)

    starts = [c for c in backend.commands if isinstance(c, StartTurn)]
    assert [s.message for s in starts] == ["first"]
    assert len(shell._state.transcript) == 1

    # After the turn finished, the next turn is accepted again.
    shell._start_turn("third")
    await asyncio.sleep(0.05)
    starts = [c for c in backend.commands if isinstance(c, StartTurn)]
    assert [s.message for s in starts] == ["first", "third"]

    await shell._command_queue.put(Shutdown())
    await bridge


@pytest.mark.asyncio
async def test_composer_chat_message_preserves_original_whitespace():
    """Chat input reaches the backend exactly as typed (no stripping)."""
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._refresh = lambda: None

    bridge = asyncio.create_task(
        backend.run_shell_bridge(shell._command_queue, shell._event_queue)
    )

    raw = "  fenced\n```python\n1\n```\n\n"
    shell._start_turn(raw)
    await asyncio.sleep(0.05)

    starts = [c for c in backend.commands if isinstance(c, StartTurn)]
    assert len(starts) == 1
    assert starts[0].message == raw

    await shell._command_queue.put(Shutdown())
    await bridge


@pytest.mark.asyncio
async def test_run_turn_guard_rejects_second_turn_when_active():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._refresh = lambda: None

    active = shell._state.new_turn("active", turn_id="t-active")
    # _run_turn is called directly while another turn owns the queue.
    await shell._run_turn("sneaky second")

    assert len(shell._state.transcript) == 1
    assert shell._state.transcript[0] is active
    starts = [c for c in backend.commands if isinstance(c, StartTurn)]
    assert starts == []


# ── shell.run teardown ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_stops_bridge_when_app_build_fails():
    backend = FakeBackend(ShellCapabilities())
    shell = MakeAgentShell(backend=backend, model="fake-model")
    shell._refresh = lambda: None

    def boom():
        raise RuntimeError("ui build failed")

    shell._build_app = boom
    with pytest.raises(RuntimeError):
        await shell.run()

    # The backend bridge received Shutdown and exited cleanly.
    assert isinstance(backend.commands[-1], Shutdown)
