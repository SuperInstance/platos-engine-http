"""The HTTP application: the routes, the translation, and the CLI.

Every operation this server exposes goes through the core SDK's
`dispatch`. The REST routes do not re-implement validation, routing, or the
commit path; they build an envelope, dispatch it, and translate the answer.
The only write path is the core's `propose_delta`, which the core's
`Gatekeeper` validates and commits.

This module is the only place in the repository that imports the web
framework. The envelope translation lives in `platos_engine_http.envelope` and
the event stream in `platos_engine_http.events`, so both can be tested
without a server.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import __version__
from .envelope import (
    build_envelope,
    envelope_to_json,
    invalid_request,
    parse_request_envelope,
    protocol_version,
    status_for_code,
    wire_error_to_json,
)
from .events import DEFAULT_INTERVAL, clamp_interval, event_stream

#: The identity used when the operator configures none. It is a server-side
#: value; a client can never choose it.
DEFAULT_IDENTITY = "http-agent"

#: The default session the engine talks to.
DEFAULT_SESSION_ID = "default"

#: The directory holding the static console.
CONSOLE_DIR = Path(__file__).parent / "console"

#: The fields a proposal body may carry. The core validates the values.
PROPOSAL_FIELDS = frozenset({"op", "key", "value", "confidence", "evidence_ref", "expected_seq"})

#: The fields the core assigns. A client may not supply them.
PROVENANCE_FIELDS = frozenset({"source", "agent_id"})


def resolve_identity(value: str | None) -> str:
    """Return the server-side agent identity.

    The identity comes from the operator's configuration or the environment,
    never from a request body sent by the client.
    """
    identity = value or os.environ.get("PLATO_HTTP_AGENT_ID") or DEFAULT_IDENTITY
    if not identity.strip():
        raise SystemExit("the agent identity must not be empty")
    return identity


def resolve_session_id(value: str | None) -> str:
    """Return the session the engine talks to."""
    session_id = value or os.environ.get("PLATO_HTTP_SESSION_ID") or DEFAULT_SESSION_ID
    if not session_id.strip():
        raise SystemExit("the session id must not be empty")
    return session_id


def _rejection_status(payload: dict[str, Any]) -> int | None:
    """Return the HTTP status of a proposal the core rejected, if it did.

    The core answers a rejected proposal with a successful read whose payload
    carries `status: "rejected"` and the wire error. The wire error keeps its
    own code, so the HTTP status follows that code instead of staying 200.
    """
    if payload.get("status") != "rejected":
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    if not code:
        return None
    return status_for_code(code)


def _positive_int(raw: str | None) -> int | None:
    """Return a positive integer bound from a query parameter, or `None`."""
    if raw is None:
        return None
    try:
        return max(1, int(raw))
    except ValueError:
        return None


def _bad_request(message: str, *, details: dict[str, Any] | None = None) -> JSONResponse:
    body = invalid_request(message, details=details)
    return JSONResponse({"error": body}, status_code=status_for_code(body["code"]))


async def _json_body(request: Request) -> tuple[Any, JSONResponse | None]:
    """Read and parse one JSON request body."""
    try:
        return await request.json(), None
    except Exception:
        return None, _bad_request("the request body must be valid JSON")


async def _dispatch(request: Request, envelope: Any, *, whole: bool) -> tuple[dict[str, Any], int]:
    """Dispatch one envelope and return the JSON body and the HTTP status.

    The core decides what happened. A wire error keeps its code, its
    retryability, its message, its details, and the board sequence it
    considers current.
    """
    sdk = request.app.state.sdk
    try:
        response = await sdk.dispatch(envelope)
    except Exception as exc:  # pragma: no cover - defensive boundary
        return (
            {
                "error": {
                    "code": "internal",
                    "retryable": "terminal",
                    "message": "the core SDK raised an unexpected exception",
                    "details": {"exception": type(exc).__name__},
                    "current_seq": None,
                }
            },
            500,
        )
    kind = getattr(response, "kind", None)
    if kind == "response":
        payload = getattr(response, "payload", None)
        body_payload = dict(payload) if isinstance(payload, dict) else None
        status = 200
        if body_payload is not None:
            rejection = _rejection_status(body_payload)
            if rejection is not None:
                status = rejection
        if whole:
            return envelope_to_json(response), status
        if body_payload is not None:
            return body_payload, status
        return {"result": payload}, status
    if kind == "error":
        error = getattr(response, "error", None)
        if error is None:
            return (
                {
                    "error": {
                        "code": "internal",
                        "retryable": "terminal",
                        "message": "the core returned an error envelope without a wire error",
                        "details": {},
                        "current_seq": None,
                    }
                },
                500,
            )
        wire = wire_error_to_json(error)
        if whole:
            body = envelope_to_json(response)
            body["error"] = wire
            return body, status_for_code(wire["code"])
        return {"error": wire}, status_for_code(wire["code"])
    return (
        {
            "error": {
                "code": "internal",
                "retryable": "terminal",
                "message": f"the core returned an unexpected envelope kind: {kind!r}",
                "details": {},
                "current_seq": None,
            }
        },
        500,
    )


async def envelope_endpoint(request: Request) -> Response:
    """Handle one envelope posted to `/v1/envelope`."""
    body, failure = await _json_body(request)
    if failure is not None:
        return failure
    envelope, error = parse_request_envelope(
        body,
        identity=request.app.state.identity,
        session_id=request.app.state.session_id,
    )
    if error is not None:
        return JSONResponse({"error": error}, status_code=status_for_code(error["code"]))
    payload, status = await _dispatch(request, envelope, whole=True)
    return JSONResponse(payload, status_code=status)


async def submit_turn_endpoint(request: Request) -> Response:
    """Submit one user turn and return the turn handle."""
    body, failure = await _json_body(request)
    if failure is not None:
        return failure
    if not isinstance(body, dict):
        return _bad_request("the request body must be a JSON object")
    unknown = sorted(set(body) - {"text", "idempotency_key"})
    if unknown:
        return _bad_request(f"unknown field(s): {', '.join(unknown)}", details={"unknown": unknown})
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return _bad_request("the field 'text' must be a non-empty string")
    key = body.get("idempotency_key")
    if key is not None and not isinstance(key, str):
        return _bad_request("the field 'idempotency_key' must be a string")
    envelope = build_envelope(
        op="submit_turn",
        payload={"text": text, "idempotency_key": key},
        session_id=request.app.state.session_id,
        agent_id=request.app.state.identity,
        idempotency_key=key,
    )
    payload, status = await _dispatch(request, envelope, whole=False)
    return JSONResponse(payload, status_code=status)


async def read_state_endpoint(request: Request) -> Response:
    """Read the authoritative board."""
    envelope = build_envelope(
        op="read_state",
        payload={},
        session_id=request.app.state.session_id,
        agent_id=request.app.state.identity,
    )
    payload, status = await _dispatch(request, envelope, whole=False)
    return JSONResponse(payload, status_code=status)


async def read_diff_endpoint(request: Request) -> Response:
    """Read the bounded state projection."""
    limits: dict[str, int] = {}
    for name, default in (
        ("max_items_per_section", 20),
        ("max_recent_deltas", 5),
        ("max_chars", 12000),
    ):
        raw = request.query_params.get(name)
        if raw is None:
            limits[name] = default
            continue
        try:
            value = int(raw)
        except ValueError:
            return _bad_request(f"the query parameter '{name}' must be an integer")
        if value < 0:
            return _bad_request(f"the query parameter '{name}' must not be negative")
        limits[name] = value
    envelope = build_envelope(
        op="read_diff",
        payload=limits,
        session_id=request.app.state.session_id,
        agent_id=request.app.state.identity,
    )
    payload, status = await _dispatch(request, envelope, whole=False)
    return JSONResponse(payload, status_code=status)


def _proposal_from(body: Any) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """Read a proposal body from a request.

    The proposal may be nested under a `proposal` key or carried directly in
    the body. Both spellings are accepted. Provenance is refused: the core
    assigns the source, the writer identity, and the freshness check.
    """
    if not isinstance(body, dict):
        return None, _bad_request("the request body must be a JSON object")
    if "proposal" in body:
        extra = sorted(set(body) - {"proposal"})
        if extra:
            return None, _bad_request(
                f"unknown field(s): {', '.join(extra)}", details={"unknown": extra}
            )
        proposal = body["proposal"]
        if not isinstance(proposal, dict):
            return None, _bad_request("the field 'proposal' must be a JSON object")
    else:
        proposal = dict(body)
    refused = sorted(set(proposal) & PROVENANCE_FIELDS)
    if refused:
        return None, _bad_request(
            "the core assigns the source and the writer identity; a proposal may "
            f"not carry: {', '.join(refused)}",
            details={"refused": refused},
        )
    unknown = sorted(set(proposal) - PROPOSAL_FIELDS)
    if unknown:
        return None, _bad_request(
            f"unknown proposal field(s): {', '.join(unknown)}", details={"unknown": unknown}
        )
    return dict(proposal), None


async def propose_delta_endpoint(request: Request) -> Response:
    """Propose one structured delta for the gatekeeper to validate and commit."""
    body, failure = await _json_body(request)
    if failure is not None:
        return failure
    proposal, failure = _proposal_from(body)
    if failure is not None:
        return failure
    envelope = build_envelope(
        op="propose_delta",
        payload={"proposal": proposal},
        session_id=request.app.state.session_id,
        agent_id=request.app.state.identity,
    )
    payload, status = await _dispatch(request, envelope, whole=False)
    return JSONResponse(payload, status_code=status)


async def read_turn_endpoint(request: Request) -> Response:
    """Read the settled outcome of one turn."""
    turn_id = request.path_params.get("turn_id", "")
    if not turn_id.strip():
        return _bad_request("the turn id must not be empty")
    envelope = build_envelope(
        op="read_turn",
        payload={"turn_id": turn_id},
        session_id=request.app.state.session_id,
        agent_id=request.app.state.identity,
    )
    payload, status = await _dispatch(request, envelope, whole=False)
    return JSONResponse(payload, status_code=status)


async def events_endpoint(request: Request) -> Response:
    """Stream board events as server-sent events.

    The stream polls the board sequence. The core does not push.
    """
    raw_interval = request.query_params.get("interval")
    interval = request.app.state.event_interval
    if raw_interval is not None:
        try:
            interval = clamp_interval(float(raw_interval))
        except ValueError:
            interval = request.app.state.event_interval
    max_events = _positive_int(request.query_params.get("max_events"))
    max_polls = _positive_int(request.query_params.get("max_polls"))
    sdk = request.app.state.sdk
    stream = event_stream(
        sdk,
        interval=interval,
        session_id=request.app.state.session_id,
        max_events=max_events,
        max_polls=max_polls,
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


async def healthz_endpoint(request: Request) -> Response:
    """Report that the server is up and how it is configured."""
    return JSONResponse(
        {
            "status": "ok",
            "version": __version__,
            "protocol_version": protocol_version(),
            "session_id": request.app.state.session_id,
            "agent_id": request.app.state.identity,
            "authentication": "none",
        }
    )


async def console_redirect(request: Request) -> Response:
    """Send `/console` to the console index."""
    return RedirectResponse("/console/", status_code=307)


def create_app(
    sdk: Any,
    *,
    identity: str = DEFAULT_IDENTITY,
    session_id: str = DEFAULT_SESSION_ID,
    event_interval: float = DEFAULT_INTERVAL,
) -> Starlette:
    """Create the HTTP application for one core SDK instance."""
    app = Starlette(
        routes=[
            Route("/healthz", healthz_endpoint, methods=["GET"]),
            Route("/v1/envelope", envelope_endpoint, methods=["POST"]),
            Route("/v1/turns", submit_turn_endpoint, methods=["POST"]),
            Route("/v1/turns/{turn_id}", read_turn_endpoint, methods=["GET"]),
            Route("/v1/state", read_state_endpoint, methods=["GET"]),
            Route("/v1/state/diff", read_diff_endpoint, methods=["GET"]),
            Route("/v1/deltas", propose_delta_endpoint, methods=["POST"]),
            Route("/v1/events", events_endpoint, methods=["GET"]),
            Route("/console", console_redirect, methods=["GET"]),
            Mount("/console", StaticFiles(directory=str(CONSOLE_DIR), html=True), name="console"),
        ]
    )
    app.state.sdk = sdk
    app.state.identity = identity
    app.state.session_id = session_id
    app.state.event_interval = float(event_interval)
    return app


def build_sdk(
    *,
    config_path: str,
    goal: str,
    session_id: str,
) -> tuple[Any, Any]:
    """Build the core runtime and wrap it in the core SDK facade.

    The core is imported here, lazily, so importing this module does not
    require an installed core.
    """
    try:
        from platos_engine.cli import build_runtime
        from platos_engine.config import load_config
        from platos_engine.sdk import PlatoSDK
    except ImportError as exc:
        raise SystemExit(
            "Plato's Engine is not importable. Install it with "
            "'pip install platos-engine-http' and make sure the core package "
            "is on the import path."
        ) from exc

    config = load_config(Path(config_path))
    runtime = build_runtime(config, goal=goal)
    sdk = PlatoSDK(
        engine=runtime.engine,
        gatekeeper=runtime.engine.gatekeeper,
        board=runtime.engine.board,
        session_id=session_id,
    )
    return runtime, sdk


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser."""
    parser = argparse.ArgumentParser(
        prog="platos-engine-http",
        description=(
            "Serve Plato's Engine over HTTP. The server exposes the core's "
            "operations as one envelope endpoint and five REST routes, and it "
            "assigns the agent identity on the server side."
        ),
    )
    parser.add_argument(
        "--config",
        default=os.environ.get("PLATO_HTTP_CONFIG", "configs/thor_128gb.yaml"),
        help="Path to the core's engine configuration file.",
    )
    parser.add_argument(
        "--goal",
        default=os.environ.get("PLATO_HTTP_GOAL", "Answer HTTP client requests."),
        help="Mission goal for the engine (env: PLATO_HTTP_GOAL).",
    )
    parser.add_argument(
        "--session-id",
        default=None,
        help="Session the engine talks to (env: PLATO_HTTP_SESSION_ID).",
    )
    parser.add_argument(
        "--agent-id",
        default=None,
        help=(
            "Server-side agent identity (env: PLATO_HTTP_AGENT_ID). Clients cannot "
            "supply this value."
        ),
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("PLATO_HTTP_HOST", "127.0.0.1"),
        help="Address to bind (env: PLATO_HTTP_HOST). Defaults to localhost.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PLATO_HTTP_PORT", "8080")),
        help="Port to bind (env: PLATO_HTTP_PORT).",
    )
    parser.add_argument(
        "--event-interval",
        type=float,
        default=DEFAULT_INTERVAL,
        help="Poll interval for the event stream, in seconds.",
    )
    parser.add_argument(
        "--stub",
        action="store_true",
        help=(
            "Serve the deterministic in-process stub instead of a live core. "
            "No model, cloud, container, or network request is made."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the HTTP server."""
    args = build_parser().parse_args(argv)
    identity = resolve_identity(args.agent_id)
    session_id = resolve_session_id(args.session_id)

    runtime = None
    if args.stub:
        from .stub import StubSDK

        sdk = StubSDK(session_id=session_id)
    else:
        runtime, sdk = build_sdk(config_path=args.config, goal=args.goal, session_id=session_id)

    app = create_app(
        sdk,
        identity=identity,
        session_id=session_id,
        event_interval=args.event_interval,
    )

    import uvicorn

    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    except KeyboardInterrupt:
        return 0
    finally:
        if runtime is not None:
            import asyncio

            asyncio.run(runtime.aclose())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
