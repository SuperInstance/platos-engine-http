"""Tests for the server-sent event stream.

The core has no subscription interface, so the stream polls the board
sequence. These tests cover that behavior and say so plainly: they are
evidence of a polling loop over a stub, not of a push from the core.
"""

from __future__ import annotations

import httpx
import pytest

from platos_engine_http.app import create_app
from platos_engine_http.events import event_stream
from platos_engine_http.stub import StubSDK


@pytest.fixture
def advancing_app():
    """Return an application whose stub advances the board sequence."""
    sdk = StubSDK(auto_advance=True)
    return create_app(sdk, identity="test-agent", session_id="default", event_interval=0.05)


async def test_event_stream_emits_a_committed_event_when_the_sequence_advances(
    advancing_app,
):
    transport = httpx.ASGITransport(app=advancing_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        response = await http.get("/v1/events?interval=0.05&max_events=2")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert "event: hello" in body
    assert "event: committed" in body
    assert '"previous_seq":3' in body
    assert '"seq":4' in body


async def test_event_stream_says_that_it_polls(advancing_app):
    transport = httpx.ASGITransport(app=advancing_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        response = await http.get("/v1/events?interval=0.05&max_events=1")
    assert '"source":"polling"' in response.text


async def test_event_stream_stays_quiet_when_the_sequence_does_not_move(client):
    response = await client.get("/v1/events?interval=0.05&max_polls=3")
    assert response.status_code == 200
    assert "event: hello" in response.text
    assert "event: committed" not in response.text


async def test_event_stream_generator_emits_committed_when_the_sequence_advances():
    sdk = StubSDK(auto_advance=True)
    chunks: list[str] = []
    async for chunk in event_stream(sdk, interval=0.01, max_events=2):
        chunks.append(chunk)
    assert len(chunks) == 2
    assert chunks[0].startswith("event: hello")
    assert chunks[1].startswith("event: committed")
