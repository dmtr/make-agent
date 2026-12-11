"""Cancellation-resistant joins for resource-owning background tasks."""

from __future__ import annotations

import asyncio


async def join_cleanup(task: asyncio.Future) -> bool:
    """Join *task* without forwarding repeated cancellation into its cleanup.

    Return whether this waiter was cancelled. The caller owns propagation after
    cleanup. Child exceptions remain available on the original task; this join
    deliberately does not replace an already-propagating caller exception.
    """
    completion = asyncio.gather(task, return_exceptions=True)
    interrupted = False
    while True:
        try:
            await asyncio.shield(completion)
            return interrupted
        except asyncio.CancelledError:
            interrupted = True
