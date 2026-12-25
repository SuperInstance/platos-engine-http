"""This server against the core's conformance corpus.

The corpus lives in the core: it states the answer each request must get, and
the core is what decides. This server is one of the transports in front of the
core, so it runs the corpus through its own path and checks the answer.

A disagreement between the two repositories is invisible to either one's own
tests, because each of them talks to the core and never to the other. This is
the test that sees it.


The core is a hard dependency of this repository, so it is imported rather
than skipped: a suite that quietly checks nothing is the failure this
repository's tests exist to catch.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from platos_engine.conformance import (
    cases,
    check,
    from_http_body,
    gatekeeper_options,
)
from platos_engine.engine import Engine
from platos_engine.gatekeeper import Gatekeeper
from platos_engine.router import (
    RouteAction,
    RouterAssessment,
    RoutingDecision,
)
from platos_engine.sdk import PlatoSDK
from platos_engine.state import Blackboard, MissionFrame

from platos_engine_http.app import create_app

#: The identity the server assigns. A client never chooses it.
IDENTITY = "http-agent"


class _Router:
    """A router that decides locally. No model is contacted."""

    async def route(self, turn: str, board: Blackboard) -> RoutingDecision:
        return RoutingDecision(
            action=RouteAction.LOCAL,
            assessment=RouterAssessment(
                confidence=0.9,
                ambiguity=0.1,
                quantitative=False,
                rationale="conformance router",
            ),
            base_seq=board.seq,
            rule="conformance_rule",
        )


class _Responder:
    """A responder that answers from the board. No model is contacted."""

    async def respond(self, turn: str, board: Blackboard) -> str:
        return f"answer at seq {board.seq}"


def make_client(entry: dict) -> httpx.AsyncClient:
    """Return a client for a server wired to a real core over a fresh board.

    The board is configured the way the case states, so the answer checked
    here is the answer the corpus means.
    """
    board = Blackboard(mission=MissionFrame(goal="conformance"))
    engine = Engine(
        board=board,
        gatekeeper=Gatekeeper(**gatekeeper_options(entry)),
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
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _post(client: httpx.AsyncClient, op: str, arguments: dict) -> httpx.Response:
    """Send one request envelope, the way any client may."""
    return await client.post(
        "/v1/envelope",
        json={
            "v": "1",
            "id": uuid.uuid4().hex,
            "kind": "request",
            "op": op,
            "payload": arguments,
        },
    )


async def _run(entry: dict) -> list[dict]:
    """Run one corpus case through this server and normalize the answers."""
    async with make_client(entry) as client:
        for step in entry.get("prelude", []):
            await _post(client, step["op"], step.get("arguments", {}))
        count = int((entry.get("expect", {}).get("repeat") or {}).get("count", 1))
        replies: list[dict] = []
        for _ in range(count):
            response = await _post(client, entry["op"], entry.get("arguments", {}))
            replies.append(
                from_http_body(response.json(), http_status=response.status_code, op=entry["op"])
            )
        return replies


@pytest.mark.parametrize("entry", cases(), ids=lambda entry: entry["name"])
async def test_the_server_gives_the_answer_the_corpus_states(entry: dict) -> None:
    failures = check(await _run(entry), entry, transport="http")
    assert not failures, f"{entry['name']}: " + "; ".join(failures)
