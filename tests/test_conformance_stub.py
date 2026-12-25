"""This server's stand-in answers the corpus the way the core does.

The corpus states the answer each request must get, and the core is what
decides. The stand-in stands in for the core when the core is not installed,
so the stand-in's answers are held against the same corpus: a stand-in that
committed a stale proposal, or answered an unknown operation as if it were
fine, would teach a client something the core does not say.

This is the fidelity number as a test. It was eight disagreements out of
thirteen; it is zero now, and the next change that breaks it says so.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from platos_engine.conformance import (
    cases,
    check,
    from_http_body,
)

from platos_engine_http.app import create_app
from platos_engine_http.stub import StubSDK

#: The identity the server assigns. A client never chooses it.
IDENTITY = "http-agent"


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
    """Run one corpus case through this server against the stand-in."""
    app = create_app(StubSDK(), identity=IDENTITY, session_id="default")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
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
async def test_the_stand_in_answers_the_corpus_the_way_the_core_does(entry: dict) -> None:
    failures = check(await _run(entry), entry, transport="http")
    assert not failures, f"{entry['name']}: " + "; ".join(failures)
