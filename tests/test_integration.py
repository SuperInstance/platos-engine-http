"""Integration tests against the real Plato's Engine SDK.

These run only when the core package is importable. They are the tests that
catch a disagreement between the two repositories, which unit tests against a
stub cannot: the HTTP layer translates, and only the real core decides
whether a proposal is committed, rejected, or refused.

The MCP sibling carries the same kind of test, and it earned its place. The
two repositories disagreed about the freshness declaration, the MCP server
refused to forward it, and every proposal it sent would have been rejected.
Neither repository's own suite could see that.

The core is a hard dependency of this repository, so it is imported rather
than skipped: a suite that quietly checks nothing is the failure these tests
exist to catch.
"""

from __future__ import annotations

import httpx
import platos_engine.sdk  # noqa: F401
import pytest
from platos_engine.engine import Engine
from platos_engine.gatekeeper import Gatekeeper
from platos_engine.router import (
    RouteAction,
    RouterAssessment,
    RoutingDecision,
)
from platos_engine.sdk import PlatoSDK  # noqa: E402
from platos_engine.state import Blackboard, MissionFrame  # noqa: E402

from platos_engine_http.app import create_app  # noqa: E402

#: The identity the server assigns. A client never chooses it.
IDENTITY = "http-agent"


class _Router:
    """A deterministic router. No model is contacted."""

    async def route(self, turn: str, board: Blackboard) -> RoutingDecision:
        return RoutingDecision(
            action=RouteAction.LOCAL,
            assessment=RouterAssessment(
                confidence=0.9,
                ambiguity=0.1,
                quantitative=False,
                rationale="integration stub",
            ),
            base_seq=board.seq,
            rule="stub_rule",
        )


class _Responder:
    """A deterministic responder. No model is contacted."""

    async def respond(self, turn: str, board: Blackboard) -> str:
        return f"answer at seq {board.seq}"


@pytest.fixture
async def core():
    """Return an HTTP client wired to a real core SDK, and the board."""
    board = Blackboard(mission=MissionFrame(goal="integration"))
    engine = Engine(
        board=board,
        gatekeeper=Gatekeeper(),
        router=_Router(),
        responder=_Responder(),
    )
    sdk = PlatoSDK(
        engine=engine,
        gatekeeper=engine.gatekeeper,
        board=board,
        session_id="default",
    )
    app = create_app(sdk, identity=IDENTITY, session_id="default")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, board


async def test_a_fresh_proposal_commits_with_core_assigned_provenance(core) -> None:
    """The core assigns the source and the writer identity, not the client."""
    client, board = core
    response = await client.post(
        "/v1/deltas",
        json={"op": "set_fact", "key": "k", "value": 1, "expected_seq": 0},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "committed"
    assert body["delta"]["source"] == "agent"
    assert body["delta"]["agent_id"] == IDENTITY
    assert board.facts["k"] == 1


async def test_a_nested_proposal_commits_too(core) -> None:
    client, board = core
    response = await client.post(
        "/v1/deltas",
        json={"proposal": {"op": "set_fact", "key": "k", "value": 1, "expected_seq": 0}},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "committed"
    assert board.facts["k"] == 1


async def test_a_stale_proposal_is_a_conflict_with_the_current_sequence(core) -> None:
    """The core fails closed. The HTTP status follows the error code."""
    client, board = core
    first = await client.post(
        "/v1/deltas",
        json={"op": "set_fact", "key": "first", "value": 1, "expected_seq": 0},
    )
    assert first.status_code == 200
    response = await client.post(
        "/v1/deltas",
        json={"op": "set_fact", "key": "second", "value": 2, "expected_seq": 0},
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stale_seq"
    assert error["retryable"] == "retryable"
    assert error["current_seq"] == board.seq == 1


async def test_a_client_cannot_forge_the_source(core) -> None:
    client, board = core
    response = await client.post(
        "/v1/deltas",
        json={
            "op": "set_fact",
            "key": "k",
            "value": 1,
            "expected_seq": 0,
            "source": "cloud",
        },
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert board.facts == {}


async def test_the_state_and_diff_routes_read_the_real_board(core) -> None:
    client, _ = core
    state = await client.get("/v1/state")
    assert state.status_code == 200
    assert state.json()["seq"] == 0
    assert state.json()["mission"]["goal"] == "integration"

    diff = await client.get("/v1/state/diff")
    assert diff.status_code == 200
    assert diff.json()["seq"] == 0
    assert diff.json()["complete"] is True


async def test_the_envelope_endpoint_round_trips_through_the_core(core) -> None:
    client, _ = core
    response = await client.post(
        "/v1/envelope",
        json={"id": "env-1", "kind": "request", "op": "read_state"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "response"
    assert body["id"] == "env-1"
    assert body["payload"]["seq"] == 0


async def test_a_turn_reaches_the_core_and_comes_back(core) -> None:
    client, _ = core
    started = await client.post("/v1/turns", json={"text": "hello"})
    assert started.status_code == 200
    turn_id = started.json()["turn_id"]

    settled = await client.get(f"/v1/turns/{turn_id}")
    assert settled.status_code == 200
    assert settled.json()["status"] == "completed"
    assert settled.json()["answer"] == "answer at seq 0"
