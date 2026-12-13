"""Regression tests for shared bridge and shell lifecycle review findings."""

import asyncio
from contextlib import suppress

import pytest
from prompt_toolkit.widgets import TextArea

from make_agent.agent_core.bridge import (
    ApprovalRequested,
    CancelTurn,
    ManagerError,
    Shutdown,
    StartTurn,
    StatusChanged,
    TokenEmitted,
    TurnCancelled,
    TurnFinished,
    TurnNotice,
    TurnStarted,
    run_shell_bridge,
)
from make_agent.agent_core.events import (
    ConfirmEvent,
    DoneEvent,
    NoticeEvent,
    TokenEvent,
)
from make_agent.agent_shell.backend import ShellCapabilities
from make_agent.agent_shell.shell import MakeAgentShell
from tests.test_shell_backend import FakeBackend


async def until_event(queue, kind):
    seen = []
    async with asyncio.timeout(3):
        while True:
            event = await queue.get()
            seen.append(event)
            if isinstance(event, kind):
                return seen


async def finish(task):
    async with asyncio.timeout(3):
        with suppress(asyncio.CancelledError):
            await task


async def test_repeated_bridge_cancellation_waits_for_stream_finally():
    entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def stream(command):
        try:
            yield TokenEvent("started")
            await asyncio.Event().wait()
        finally:
            entered.set()
            await release.wait()
            closed.set()

    commands, events = asyncio.Queue(), asyncio.Queue()
    bridge = asyncio.create_task(run_shell_bridge(stream, commands, events))
    try:
        await commands.put(StartTurn("q", turn_id="one"))
        await until_event(events, TokenEmitted)
        bridge.cancel()
        await entered.wait()
        for _ in range(3):
            bridge.cancel()
            await asyncio.sleep(0)
        assert not bridge.done()
        assert not closed.is_set()
        assert events.empty()
    finally:
        release.set()
        await finish(bridge)
    assert closed.is_set()
    assert bridge.cancelled()
    seen = await until_event(events, TurnCancelled)
    assert seen[-1].turn_id == "one"


async def test_shutdown_closes_iterator_suspended_at_approval_before_terminal_event():
    entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    confirmation = ConfirmEvent("skill", "target", {})

    async def stream(command):
        try:
            yield confirmation
        finally:
            entered.set()
            await release.wait()
            closed.set()

    commands, events = asyncio.Queue(), asyncio.Queue()
    bridge = asyncio.create_task(run_shell_bridge(stream, commands, events))
    try:
        await commands.put(StartTurn("q", turn_id="one"))
        await until_event(events, ApprovalRequested)
        await commands.put(Shutdown())
        await entered.wait()
        assert not bridge.done()
        assert events.empty()
        assert await confirmation.wait() is False
    finally:
        release.set()
        await finish(bridge)
    assert closed.is_set()
    assert isinstance((await until_event(events, TurnCancelled))[-1], TurnCancelled)


async def test_approval_cancelled_before_publication_still_denies_confirmation():
    yielded, closed = asyncio.Event(), asyncio.Event()
    confirmation = ConfirmEvent("skill", "target", {})

    async def stream(command):
        try:
            yield TokenEvent("fills queue")
            yielded.set()
            yield confirmation
        finally:
            assert await confirmation.wait() is False
            closed.set()

    commands, events = asyncio.Queue(), asyncio.Queue(maxsize=1)
    bridge = asyncio.create_task(run_shell_bridge(stream, commands, events))
    await commands.put(StartTurn("q", turn_id="one"))
    await until_event(events, TurnStarted)
    await yielded.wait()
    await commands.put(Shutdown())
    collected = []

    async def drain():
        while True:
            collected.append(await events.get())

    try:
        async with asyncio.timeout(2):
            await closed.wait()  # Must close even before queue space is available.
    finally:
        confirmation.deny()  # Rescue cleanup even when this regression fails.
        consumer = asyncio.create_task(drain())
        try:
            await finish(bridge)
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
    assert any(isinstance(event, TurnCancelled) for event in collected)


async def test_shutdown_during_notice_close_cannot_interrupt_the_close():
    entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def stream(command):
        try:
            yield NoticeEvent("notice")
        finally:
            entered.set()
            await release.wait()
            closed.set()

    commands, events = asyncio.Queue(), asyncio.Queue()
    bridge = asyncio.create_task(run_shell_bridge(stream, commands, events))
    try:
        await commands.put(StartTurn("q", turn_id="one"))
        await entered.wait()
        await commands.put(Shutdown())
        # Observe that the controller has requested cancellation, not merely
        # that the command was enqueued, before checking the gated close.
        async with asyncio.timeout(2):
            while not commands.empty():
                await asyncio.sleep(0)
        for _ in range(5):
            await asyncio.sleep(0)
        assert not bridge.done()
        assert not closed.is_set()
    finally:
        release.set()
        await finish(bridge)
    assert closed.is_set()
    assert any(
        isinstance(event, TurnCancelled)
        for event in (await until_event(events, TurnCancelled))
    )


async def test_duplicate_cancel_does_not_poison_next_turn():
    started = asyncio.Event()

    async def stream(command):
        if command.turn_id == "one":
            started.set()
            await asyncio.Event().wait()
        yield DoneEvent("second answer")

    commands, events = asyncio.Queue(), asyncio.Queue()
    bridge = asyncio.create_task(run_shell_bridge(stream, commands, events))
    try:
        await commands.put(StartTurn("first", turn_id="one"))
        await started.wait()
        for command in (CancelTurn(), CancelTurn(), StartTurn("next", turn_id="two")):
            await commands.put(command)
        seen = await until_event(events, TurnFinished)
        assert seen[-1].content == "second answer"
        assert seen[-1].turn_id == "two"
        assert not any(isinstance(event, ManagerError) for event in seen)
        assert len([event for event in seen if isinstance(event, TurnCancelled)]) == 1
    finally:
        await commands.put(Shutdown())
        await finish(bridge)


async def test_bounded_event_queue_supports_start_cancel_and_shutdown():
    async def stream(command):
        await asyncio.Event().wait()
        yield DoneEvent("never")

    commands, events = asyncio.Queue(), asyncio.Queue(maxsize=2)
    for command in (StartTurn("q", turn_id="one"), CancelTurn(), Shutdown()):
        await commands.put(command)
    bridge = asyncio.create_task(run_shell_bridge(stream, commands, events))
    seen = await until_event(events, TurnCancelled)
    assert seen[-1].turn_id == "one"
    await until_event(events, StatusChanged)
    await finish(bridge)
    assert not bridge.cancelled()
    assert bridge.exception() is None


def test_live_details_updates_preserve_cursor_and_scroll_for_same_turn():
    backend = FakeBackend(ShellCapabilities(details=True))
    backend.turn_details["one"] = "\n".join(f"line {i}" for i in range(100))
    shell = MakeAgentShell(backend=backend, model="fake")
    shell._state.new_turn("q", turn_id="one")
    shell._state.details_visible = True
    shell._tools_area = TextArea(read_only=True)
    shell._refresh()
    shell._tools_area.buffer.cursor_position = 200
    shell._tools_area.window.vertical_scroll = 15
    backend.turn_details["one"] += "\nnew output"
    shell._refresh()
    assert shell._tools_area.buffer.cursor_position == 200
    assert shell._tools_area.window.vertical_scroll == 15
    backend.turn_details["one"] = "short"
    shell._refresh()
    assert shell._tools_area.buffer.cursor_position == len("short")


async def test_empty_final_content_removes_streamed_draft():
    shell = MakeAgentShell(backend=FakeBackend(ShellCapabilities()), model="fake")
    shell._refresh = lambda: None
    turn = shell._state.new_turn("q", turn_id="one")
    await shell._event_queue.put(TokenEmitted("one", "draft"))
    await shell._event_queue.put(TurnFinished("one", ""))
    await shell._consume_turn_events(turn, "one")
    assert turn.response_lines == []
    assert turn.state == "done"


async def test_notice_alone_finishes_turn_and_discards_prose_preview():
    shell = MakeAgentShell(backend=FakeBackend(ShellCapabilities()), model="fake")
    shell._refresh = lambda: None
    turn = shell._state.new_turn("q", turn_id="one")
    await shell._event_queue.put(TokenEmitted("one", "draft"))
    await shell._event_queue.put(TurnNotice("one", "budget spent"))
    async with asyncio.timeout(1):
        await shell._consume_turn_events(turn, "one")
    assert turn.response_lines == []
    assert turn.notices == ["budget spent"]
    assert shell._state.current_turn is None


async def test_unkeyed_command_error_is_alert_not_a_turn_failure():
    shell = MakeAgentShell(backend=FakeBackend(ShellCapabilities()), model="fake")
    shell._refresh = lambda: None
    turn = shell._state.new_turn("q", turn_id="one")
    await shell._event_queue.put(ManagerError("old command error"))
    await shell._event_queue.put(TurnFinished("one", "answer"))
    await shell._consume_turn_events(turn, "one")
    assert turn.state == "done"
    assert turn.response_lines == ["answer"]


@pytest.mark.parametrize("approved", [True, False])
async def test_approval_ui_keeps_consuming_terminal_events(approved):
    shell = MakeAgentShell(backend=FakeBackend(ShellCapabilities()), model="fake")
    shell._refresh = lambda: None
    turn = shell._state.new_turn("q", turn_id="one")
    consumer = asyncio.create_task(shell._consume_turn_events(turn, "one"))
    await shell._event_queue.put(
        ApprovalRequested("request", "one", "skill", "run", {})
    )
    async with asyncio.timeout(2):
        while shell._state._approval_future is None:
            await asyncio.sleep(0)
        if approved:
            shell._state._approval_future.set_result(True)
            command = await shell._command_queue.get()
            assert command.request_id == "request"
        await shell._event_queue.put(TurnCancelled("one"))
        await consumer
    assert turn.state == "cancelled"
    assert shell._state._approval_future is None
    assert shell._approval_task is None


async def test_repeated_shell_cancellation_joins_worker_and_consumer():
    started, entered, release, closed = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )

    class Backend:
        capabilities = ShellCapabilities()

        async def run_shell_bridge(self, commands, events):
            await run_shell_bridge(self.stream, commands, events)

        async def stream(self, command):
            try:
                started.set()
                await asyncio.Event().wait()
                yield DoneEvent("never")
            finally:
                entered.set()
                await release.wait()
                closed.set()

    class App:
        async def run_async(self):
            await asyncio.Event().wait()

    shell = MakeAgentShell(backend=Backend(), model="fake")
    shell._build_app = lambda: App()
    shell._refresh = lambda: None
    run = asyncio.create_task(shell.run())
    shell._start_turn("q")
    try:
        await started.wait()
        run.cancel()
        await entered.wait()
        run.cancel()
        await asyncio.sleep(0)
        run.cancel()
        await asyncio.sleep(0)
        assert not run.done()
        assert not closed.is_set()
    finally:
        release.set()
        await finish(run)
    assert closed.is_set()
    assert run.cancelled()
    assert shell._turn_task.done()
    assert shell._state.current_turn is None
