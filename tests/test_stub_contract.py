"""The stand-in answers the way the core answers.

The core decides what a request gets. The stand-in stands in for the core
when the core is not installed, so a client that talks to the stand-in must
get the same answer it would get from the core: the same refusals, with the
same codes, and the same status.

These tests say what each refusal is, one by one. The corpus test next door
holds the whole set together; these say what broke when one of them does.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from platos_engine_http.app import create_app
from platos_engine_http.stub import StubSDK


@pytest.fixture
async def client():
    """Return a client for a server wired to the stand-in."""
    app = create_app(StubSDK(), identity="test-agent", session_id="default")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


async def _envelope(client: httpx.AsyncClient, op: str, payload: dict) -> httpx.Response:
    """Send one request envelope, the way any client may."""
    return await client.post(
        "/v1/envelope",
        json={
            "v": "1",
            "id": uuid.uuid4().hex,
            "kind": "request",
            "op": op,
            "payload": payload,
        },
    )


async def test_the_stand_in_refuses_an_operation_the_core_does_not_have(client) -> None:
    """A proposal naming an unknown operation is refused, not committed."""
    response = await client.post(
        "/v1/deltas",
        json={"op": "not_an_operation", "key": "k", "value": 1, "expected_seq": 0},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["status"] == "rejected"
    assert body["error"]["code"] == "invalid_request"
    assert body["error"]["retryable"] == "terminal"


async def test_the_stand_in_refuses_forged_provenance(client) -> None:
    """Provenance is the core's to assign, in either spelling of a proposal.

    The REST route refuses it before the stand-in sees it. The envelope path
    carries it through, so the stand-in has to refuse it too: dropping the
    field would answer a request the core refuses.
    """
    for payload in (
        {"op": "set_fact", "key": "k", "value": 1, "expected_seq": 0, "agent_id": "someone"},
        {"proposal": {"op": "set_fact", "key": "k", "value": 1, "agent_id": "someone"}},
    ):
        response = await _envelope(client, "propose_delta", payload)
        assert response.status_code == 400
        body = response.json()
        assert body["payload"]["status"] == "rejected"
        assert body["payload"]["error"]["code"] == "invalid_request"


async def test_the_stand_in_commits_with_the_core_assigned_provenance(client) -> None:
    """The committed delta carries the source the core assigns, not the client's."""
    response = await client.post(
        "/v1/deltas",
        json={"op": "set_fact", "key": "k", "value": 1, "expected_seq": 0},
    )
    assert response.status_code == 200
    delta = response.json()["delta"]
    assert delta["source"] == "agent"
    assert delta["op"] == "set_fact"
    assert delta["key"] == "k"
    assert delta["seq"] == 1


async def test_the_stand_in_detects_an_idempotency_conflict(client) -> None:
    """A key that is reused for another request is a conflict, not a new turn."""
    first = await client.post(
        "/v1/turns", json={"text": "the first request", "idempotency_key": "key-one"}
    )
    assert first.status_code == 200
    second = await client.post(
        "/v1/turns", json={"text": "another request", "idempotency_key": "key-one"}
    )
    assert second.status_code == 409
    error = second.json()["error"]
    assert error["code"] == "idempotency_conflict"
    assert error["retryable"] == "terminal"


async def test_the_stand_in_answers_an_unknown_turn(client) -> None:
    """A turn the stand-in does not hold is unknown, with the core's code."""
    response = await client.get("/v1/turns/no-such-turn")
    assert response.status_code == 200
    body = response.json()
    assert body["turn_id"] == "no-such-turn"
    assert body["status"] == "unknown"
    assert body["errors"][0]["code"] == "not_found"
    assert body["errors"][0]["retryable"] == "terminal"


async def test_the_stand_in_answers_a_subscription_with_the_core_cursor(client) -> None:
    """The core has no push, so the answer says which it was: a poll."""
    response = await _envelope(client, "subscribe", {})
    assert response.status_code == 200
    payload = response.json()["payload"]
    assert payload["source"] == "polling"
    assert payload["complete"] is True
    assert payload["from_seq"] == 0
    assert payload["advanced"] is False
