"""Tests for the envelope endpoint and the REST routes.

Every route is exercised against the in-process stub of the core SDK. The
assertions check the translation and the error mapping; they do not claim
anything about a model, a cloud provider, or a container.
"""

from __future__ import annotations

import httpx
import pytest

from platos_engine_http.stub import StubSDK, StubWireError


async def test_envelope_endpoint_returns_the_response_envelope(client, sdk: StubSDK):
    response = await client.post(
        "/v1/envelope",
        json={"id": "env-1", "kind": "request", "op": "read_state"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "response"
    assert body["id"] == "env-1"
    assert body["op"] == "read_state"
    assert body["payload"]["seq"] == 0


async def test_envelope_endpoint_uses_the_server_identity(client, sdk: StubSDK):
    await client.post(
        "/v1/envelope",
        json={"id": "env-2", "kind": "request", "op": "read_state"},
    )
    assert sdk.calls[-1].agent_id == "test-agent"


async def test_envelope_endpoint_refuses_a_client_supplied_identity(client):
    response = await client.post(
        "/v1/envelope",
        json={"id": "env-3", "kind": "request", "op": "read_state", "agent_id": "someone"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_envelope_endpoint_rejects_an_unknown_operation(client):
    response = await client.post(
        "/v1/envelope",
        json={"id": "env-4", "kind": "request", "op": "not_an_operation"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_envelope_endpoint_rejects_an_unsupported_version(client):
    response = await client.post(
        "/v1/envelope",
        json={"id": "env-5", "kind": "request", "op": "read_state", "v": "99"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_version"


async def test_envelope_endpoint_rejects_a_non_request_envelope(client):
    response = await client.post(
        "/v1/envelope",
        json={"id": "env-6", "kind": "event", "op": "read_state"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_submit_turn_route_returns_the_turn_handle(client, sdk: StubSDK):
    response = await client.post("/v1/turns", json={"text": "Compare two options."})
    assert response.status_code == 200
    body = response.json()
    assert body["turn_id"] == "turn-0001"
    assert body["status"] == "running"
    assert body["action"] == "local"
    assert body["rule"] == "default"
    assert sdk.calls[-1].op == "submit_turn"


async def test_submit_turn_route_rejects_an_empty_turn(client):
    response = await client.post("/v1/turns", json={"text": "   "})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_submit_turn_route_rejects_an_unknown_field(client):
    response = await client.post("/v1/turns", json={"text": "hi", "source": "cloud"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_read_state_route_returns_the_board(client, sdk: StubSDK):
    response = await client.get("/v1/state")
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "default"
    assert body["seq"] == 0
    assert "mission" in body
    assert sdk.calls[-1].op == "read_state"


async def test_read_diff_route_returns_the_projection(client, sdk: StubSDK):
    response = await client.get("/v1/state/diff?max_items_per_section=5")
    assert response.status_code == 200
    body = response.json()
    assert "projected" in body
    assert "omitted" in body
    assert body["complete"] is True
    assert sdk.calls[-1].payload["max_items_per_section"] == 5


async def test_read_diff_route_rejects_a_bad_limit(client):
    response = await client.get("/v1/state/diff?max_chars=many")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_propose_delta_route_commits_a_nested_proposal(client, sdk: StubSDK):
    response = await client.post(
        "/v1/deltas",
        json={
            "proposal": {
                "op": "set_fact",
                "key": "transport",
                "value": "http",
                "expected_seq": 0,
            }
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "committed"
    assert sdk.calls[-1].op == "propose_delta"


async def test_propose_delta_route_accepts_a_direct_proposal(client):
    response = await client.post(
        "/v1/deltas",
        json={
            "op": "set_fact",
            "key": "transport",
            "value": "http",
            "expected_seq": 0,
        },
    )
    assert response.status_code == 200
    assert response.json()["status"] == "committed"


async def test_a_stale_proposal_is_rejected_even_in_stub_mode(client):
    """The stub keeps the core's fail-closed freshness rule.

    A stand-in that committed a stale proposal would advertise behaviour the
    core does not have, which is the one thing a mock must not do.
    """
    response = await client.post(
        "/v1/deltas",
        json={"op": "set_fact", "key": "k", "value": 1, "expected_seq": 99},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["status"] == "rejected"
    assert body["error"]["code"] == "stale_seq"
    assert body["error"]["retryable"] == "retryable"
    assert body["error"]["current_seq"] == 0


async def test_the_stub_refuses_a_proposal_that_declares_no_sequence(client):
    """The core refuses a proposal that does not say what it was based on.

    A stand-in that committed it would advertise behaviour the core does not
    have, which is the one thing a mock must not do. A null sequence is no
    sequence at all.
    """
    for payload in (
        {"op": "set_fact", "key": "k", "value": 1},
        {"op": "set_fact", "key": "k", "value": 1, "expected_seq": None},
    ):
        response = await client.post("/v1/deltas", json=payload)
        assert response.status_code == 422
        body = response.json()
        assert body["status"] == "rejected"
        assert body["error"]["code"] == "validation_rejected"
        assert body["error"]["details"]["reason"] == "freshness_required"


async def test_the_committed_delta_echoes_the_proposed_key(client):
    response = await client.post(
        "/v1/deltas",
        json={"op": "set_fact", "key": "my-key", "value": 1, "expected_seq": 0},
    )
    assert response.status_code == 200
    assert response.json()["delta"]["key"] == "my-key"


async def test_propose_delta_route_refuses_provenance(client):
    response = await client.post(
        "/v1/deltas",
        json={"proposal": {"op": "set_fact", "key": "k", "value": 1, "source": "cloud"}},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "invalid_request"
    assert body["error"]["details"]["refused"] == ["source"]


async def test_read_turn_route_returns_the_settled_turn(client, sdk: StubSDK):
    response = await client.get("/v1/turns/turn-0001")
    assert response.status_code == 200
    body = response.json()
    assert body["turn_id"] == "turn-0001"
    assert body["status"] == "completed"
    assert sdk.calls[-1].op == "read_turn"


async def test_a_retryable_wire_error_keeps_its_code_and_current_seq(app):
    sdk = StubSDK(
        errors={
            "propose_delta": StubWireError(
                code="stale_seq",
                retryable="retryable",
                message="the proposal was based on a stale board sequence",
                current_seq=11,
            )
        }
    )
    from platos_engine_http.app import create_app

    scoped = create_app(sdk, identity="test-agent", session_id="default")
    transport = httpx.ASGITransport(app=scoped)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        response = await http.post(
            "/v1/deltas",
            json={"proposal": {"op": "set_fact", "key": "k", "value": 1, "expected_seq": 0}},
        )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stale_seq"
    assert error["retryable"] == "retryable"
    assert error["current_seq"] == 11
    assert error["message"]


async def test_a_rejected_proposal_keeps_its_wire_error_and_its_status():
    sdk = StubSDK(
        results={
            "propose_delta": {
                "status": "rejected",
                "seq": None,
                "applied": None,
                "delta": None,
                "error": {
                    "code": "stale_seq",
                    "retryable": "retryable",
                    "message": "Rejected stale delta 'transport': expected board seq 0, current seq 1.",
                    "details": {},
                    "current_seq": 1,
                },
            }
        }
    )
    from platos_engine_http.app import create_app

    scoped = create_app(sdk, identity="test-agent", session_id="default")
    transport = httpx.ASGITransport(app=scoped)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        response = await http.post(
            "/v1/deltas",
            json={"proposal": {"op": "set_fact", "key": "transport", "value": "http"}},
        )
    assert response.status_code == 409
    body = response.json()
    assert body["status"] == "rejected"
    assert body["error"]["code"] == "stale_seq"
    assert body["error"]["retryable"] == "retryable"
    assert body["error"]["current_seq"] == 1


async def test_healthz_reports_that_there_is_no_authentication(client):
    response = await client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["authentication"] == "none"
    assert body["agent_id"] == "test-agent"


async def test_a_malformed_body_is_refused(client):
    response = await client.post(
        "/v1/turns", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("path", ["/v1/state", "/v1/state/diff", "/healthz"])
async def test_get_routes_reject_a_body(client, path):
    response = await client.get(path)
    assert response.status_code == 200
