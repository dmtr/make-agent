"""The shared reader must release requests on all early-exit paths."""

import asyncio

import pytest

from make_agent.provider import ContextExceededChunk, TextDelta
from make_agent.provider.step import read_step
from tests.test_provider_step import _make_agent


class ClosingProvider:
    def __init__(self, *, overflow=False, failure=False):
        self.overflow = overflow
        self.failure = failure
        self.closed = False
        self.waiting = asyncio.Event()

    async def astream(self, *args, **kwargs):
        try:
            yield TextDelta("first")
            if self.overflow:
                yield ContextExceededChunk()
            if self.failure:
                raise RuntimeError("provider failed")
            self.waiting.set()
            await asyncio.Event().wait()
        finally:
            # Cleanup itself can be asynchronous. The caller must wait for it.
            await asyncio.sleep(0)
            self.closed = True


async def test_context_overflow_closes_stream_before_return():
    provider = ClosingProvider(overflow=True)
    result = await read_step(provider, "fake", [], [], 100)
    assert result.context_exceeded
    assert provider.closed


async def test_provider_error_propagates_and_closes_stream():
    provider = ClosingProvider(failure=True)
    with pytest.raises(RuntimeError, match="provider failed"):
        await read_step(provider, "fake", [], [], 100)
    assert provider.closed


async def test_callback_error_closes_stream():
    provider = ClosingProvider()

    def fail(_):
        raise ValueError("callback failed")

    with pytest.raises(ValueError, match="callback failed"):
        await read_step(provider, "fake", [], [], 100, on_token=fail)
    assert provider.closed


async def test_reader_cancellation_waits_for_stream_cleanup():
    provider = ClosingProvider()
    task = asyncio.create_task(read_step(provider, "fake", [], [], 100))
    await provider.waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert provider.closed


async def test_existing_loop_cancellation_waits_for_reader_cleanup(tmp_path):
    provider = ClosingProvider()
    agent = _make_agent(tmp_path, provider)

    async def consume():
        async for _ in agent.astream("hello"):
            pass

    task = asyncio.create_task(consume())
    await provider.waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert provider.closed


async def test_existing_loop_generator_close_cleans_up_reader(tmp_path):
    provider = ClosingProvider()
    agent = _make_agent(tmp_path, provider)
    stream = agent.astream("hello")
    await anext(stream)
    # Let any accidentally spawned reader run. It must not advance until the
    # consumer asks for another event, even if the caller breaks its async for.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not provider.waiting.is_set()
    await agent._gen.aclose()
    assert provider.closed
