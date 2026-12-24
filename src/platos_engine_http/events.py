"""Server-sent event stream for the HTTP sibling.

The core has no subscription interface. There is no push from the board and no
callback to register. The honest implementation is therefore a **poll**: the
stream reads the board sequence through the SDK's `read_state` on an interval
and emits a `committed` event when the sequence advances.

That is stated plainly here, in the README, and in the stream's own first
event. A client must not read this stream as evidence that the core pushed
anything.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

#: The event emitted once when a client connects.
HELLO_EVENT = "hello"

#: The event emitted when the board sequence advances.
COMMITTED_EVENT = "committed"

#: The default poll interval in seconds.
DEFAULT_INTERVAL = 1.0

#: The shortest and longest poll interval a client may ask for.
MIN_INTERVAL = 0.05
MAX_INTERVAL = 60.0


def utc_timestamp() -> str:
    """Return the current time as an ISO-8601 UTC string."""
    return datetime.now(UTC).isoformat()


def sse_event(name: str, data: dict[str, Any]) -> str:
    """Format one server-sent event."""
    payload = json.dumps(data, separators=(",", ":"), default=str)
    return f"event: {name}\ndata: {payload}\n\n"


def read_sequence(sdk: Any) -> int:
    """Read the board sequence through the SDK."""
    state = sdk.read_state()
    return int(getattr(state, "seq", 0) or 0)


def clamp_interval(value: float) -> float:
    """Return a poll interval inside the allowed range."""
    return max(MIN_INTERVAL, min(MAX_INTERVAL, float(value)))


async def event_stream(
    sdk: Any,
    *,
    interval: float = DEFAULT_INTERVAL,
    session_id: str = "default",
    max_events: int | None = None,
    max_polls: int | None = None,
) -> AsyncIterator[str]:
    """Yield server-sent events for the board sequence.

    The generator polls `read_state` and emits a `committed` event whenever
    the sequence differs from the last one it saw. `max_events` bounds the
    number of events and `max_polls` bounds the number of polls, so a client
    can always bound the stream. Without a bound the stream runs until the
    client disconnects.
    """
    last_seq: int | None = None
    emitted = 0
    polls = 0
    while True:
        polls += 1
        if max_polls is not None and polls > max_polls:
            return
        seq = read_sequence(sdk)
        if last_seq is None:
            last_seq = seq
            yield sse_event(
                HELLO_EVENT,
                {
                    "seq": seq,
                    "session_id": session_id,
                    "source": "polling",
                    "interval_sec": interval,
                    "ts": utc_timestamp(),
                },
            )
            emitted += 1
        elif seq != last_seq:
            previous, last_seq = last_seq, seq
            yield sse_event(
                COMMITTED_EVENT,
                {
                    "seq": seq,
                    "previous_seq": previous,
                    "session_id": session_id,
                    "source": "polling",
                    "ts": utc_timestamp(),
                },
            )
            emitted += 1
        if max_events is not None and emitted >= max_events:
            return
        await asyncio.sleep(interval)
