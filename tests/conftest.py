"""Shared fixtures for the HTTP sibling's tests.

The tests run against an in-process stub of the core SDK. No test contacts a
model server, a cloud provider, a container, or the network.
"""

from __future__ import annotations

import httpx
import pytest

from platos_engine_http.app import create_app
from platos_engine_http.stub import StubSDK


@pytest.fixture
def sdk() -> StubSDK:
    """Return a deterministic stub of the core SDK facade."""
    return StubSDK()


@pytest.fixture
def app(sdk: StubSDK):
    """Return the HTTP application wired to the stub."""
    return create_app(
        sdk,
        identity="test-agent",
        session_id="default",
        event_interval=0.05,
    )


@pytest.fixture
async def client(app):
    """Return an HTTP client bound to the application."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http
