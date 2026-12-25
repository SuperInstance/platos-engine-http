"""Translation between HTTP requests and core envelopes.

The core owns the wire contract: `platos_engine.protocol` defines
`PROTOCOL_VERSION`, `Envelope`, `WireError`, the error vocabulary, and the
retryability vocabulary. This module uses the core's classes when the core is
installed and falls back to a local envelope with the same field names
otherwise, so the transport layer can be exercised against a stub before the
core is installed.

Two rules are enforced here rather than in the routes:

* The agent identity is the server's. A client never supplies it.
* A wire error is never replaced with free text. The core's `code`,
  `retryable`, `message`, `details`, and `current_seq` survive into the
  JSON body, and the HTTP status is derived from the error code.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

#: Protocol version used when the installed core does not expose one.
PROTOCOL_VERSION = "1"

#: The fields a client may send in an envelope. Anything else is refused.
REQUEST_FIELDS = frozenset(
    {
        "v",
        "id",
        "ts",
        "kind",
        "op",
        "session_id",
        "causation_id",
        "idempotency_key",
        "payload",
    }
)

#: The fields the core assigns. A client may not supply them.
PROVENANCE_FIELDS = frozenset({"source", "agent_id"})

#: The HTTP status for each core error code.
#:
#: The mapping is fixed and documented in the README so a client can predict
#: the status from the code alone. An unknown code falls back to 500.
STATUS_BY_CODE: dict[str, int] = {
    "invalid_request": 400,
    "unsupported_version": 400,
    "session_not_found": 404,
    "not_found": 404,
    "stale_seq": 409,
    "conflict": 409,
    "idempotency_conflict": 409,
    "validation_rejected": 422,
    "inference_failed": 502,
    "transport_failed": 502,
    "route_unavailable": 503,
    "persistence_failed": 503,
    "commit_indeterminate": 500,
    "commit_unpublished": 500,
    "internal": 500,
}


@dataclass
class FallbackEnvelope:
    """A local stand-in for the core's `Envelope`.

    The field names, kinds, and defaults mirror `platos_engine.protocol`.
    """

    v: str = PROTOCOL_VERSION
    id: str = ""
    ts: str = ""
    kind: str = "request"
    op: str | None = None
    session_id: str | None = None
    agent_id: str | None = None
    causation_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    error: Any = None


def core_protocol() -> Any | None:
    """Return the core's protocol module, or `None` when it is unavailable."""
    try:
        import platos_engine.protocol as core
    except Exception:  # pragma: no cover - depends on the installed core
        return None
    return core


def protocol_version() -> str:
    """Return the protocol version the installed core speaks."""
    core = core_protocol()
    version = getattr(core, "PROTOCOL_VERSION", None) if core is not None else None
    return str(version) if version else PROTOCOL_VERSION


@lru_cache(maxsize=1)
def envelope_class() -> type:
    """Return the core's `Envelope` class, or the local fallback."""
    core = core_protocol()
    envelope = getattr(core, "Envelope", None) if core is not None else None
    return envelope if isinstance(envelope, type) else FallbackEnvelope


def new_envelope_id() -> str:
    """Return a fresh envelope identifier."""
    return uuid.uuid4().hex


def utc_timestamp() -> str:
    """Return the current time as an ISO-8601 UTC string."""
    return datetime.now(UTC).isoformat()


def build_envelope(
    *,
    op: str | None,
    payload: dict[str, Any] | None = None,
    session_id: str | None = None,
    agent_id: str | None = None,
    causation_id: str | None = None,
    idempotency_key: str | None = None,
    envelope_id: str | None = None,
    v: str | None = None,
    kind: str = "request",
) -> Any:
    """Build one envelope for the core SDK.

    The envelope carries the server-side agent identity. A client never
    supplies it.
    """
    return envelope_class()(
        v=v or protocol_version(),
        id=envelope_id or new_envelope_id(),
        ts=utc_timestamp(),
        kind=kind,
        op=op,
        session_id=session_id,
        agent_id=agent_id,
        causation_id=causation_id,
        idempotency_key=idempotency_key,
        payload=dict(payload or {}),
    )


def _field(source: Any, name: str, default: Any = None) -> Any:
    """Read one field from a wire error, whether it is a model or a mapping."""
    if isinstance(source, dict):
        value = source.get(name)
    else:
        value = getattr(source, name, None)
    return default if value is None else value


def invalid_request(message: str, *, details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a wire-shaped error body for a request this server refused."""
    return {
        "code": "invalid_request",
        "retryable": "terminal",
        "message": message,
        "details": details or {},
        "current_seq": None,
    }


def wire_error_to_json(error: Any) -> dict[str, Any]:
    """Return the core's wire error as a JSON body, field for field."""
    return {
        "code": str(_field(error, "code", "internal")),
        "retryable": str(_field(error, "retryable", "terminal")),
        "message": str(_field(error, "message", "unknown error")),
        "details": dict(_field(error, "details", {}) or {}),
        "current_seq": _field(error, "current_seq", None),
    }


def status_for_code(code: Any) -> int:
    """Return the HTTP status that belongs to a core error code."""
    return STATUS_BY_CODE.get(str(code), 500)


def envelope_to_json(envelope: Any) -> dict[str, Any]:
    """Return one envelope as a JSON-serializable mapping."""
    if isinstance(envelope, dict):
        data = dict(envelope)
    else:
        dump = getattr(envelope, "model_dump", None)
        if callable(dump):
            data = dump(mode="json")
        else:
            data = dict(vars(envelope))
    error = data.get("error")
    if error is not None and not isinstance(error, dict):
        data["error"] = wire_error_to_json(error)
    return data


def parse_request_envelope(
    body: Any,
    *,
    identity: str,
    session_id: str | None = None,
) -> tuple[Any | None, dict[str, Any] | None]:
    """Build a request envelope from a client body.

    Returns `(envelope, None)` when the body is a usable request envelope and
    `(None, error)` when it is not. The client-supplied `agent_id` is
    refused: the identity is the server's.
    """
    if not isinstance(body, dict):
        return None, invalid_request("the request body must be a JSON object")

    refused = sorted(set(body) & PROVENANCE_FIELDS)
    if refused:
        return None, invalid_request(
            "the agent identity is assigned by the server and cannot be supplied",
            details={"refused": refused},
        )

    unknown = sorted(set(body) - REQUEST_FIELDS)
    if unknown:
        return None, invalid_request(
            f"unknown envelope field(s): {', '.join(unknown)}",
            details={"unknown": unknown},
        )

    envelope_id = body.get("id")
    if not isinstance(envelope_id, str) or not envelope_id.strip():
        return None, invalid_request("the envelope 'id' must be a non-empty string")

    kind = body.get("kind", "request")
    if kind != "request":
        return None, invalid_request(f"only request envelopes are accepted, got {kind!r}")

    op = body.get("op")
    if op is not None and not isinstance(op, str):
        return None, invalid_request("the envelope 'op' must be a string")

    payload = body.get("payload", {})
    if not isinstance(payload, dict):
        return None, invalid_request("the envelope 'payload' must be a JSON object")

    version = body.get("v") or protocol_version()
    if not isinstance(version, str):
        return None, invalid_request("the envelope 'v' must be a string")

    idempotency_key = body.get("idempotency_key")
    if idempotency_key is not None and not isinstance(idempotency_key, str):
        return None, invalid_request("the envelope 'idempotency_key' must be a string")

    requested_session = body.get("session_id")
    if requested_session is not None and requested_session != session_id:
        return None, invalid_request(
            "the session is assigned by the server and cannot be selected by a client",
            details={"session_id": session_id},
        )

    envelope = build_envelope(
        op=op,
        payload=payload,
        session_id=session_id,
        agent_id=identity,
        causation_id=body.get("causation_id"),
        idempotency_key=idempotency_key,
        envelope_id=envelope_id,
        v=version,
        kind="request",
    )
    return envelope, None
