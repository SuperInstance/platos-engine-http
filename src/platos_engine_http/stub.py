"""An in-process stub of the core's `PlatoSDK` surface.

The stub implements the same methods, request envelopes, response payloads, and
wire errors as the core SDK facade, without contacting a model, a cloud
provider, a container, or the network. It exists so this repository's
transport layer and console can be tested and demonstrated offline while the
core is still publishing the SDK facade.

The stub answers the core's contract where the core's corpus states it: the
operations it refuses, the freshness it enforces, the provenance it assigns,
and the code it uses for each. It is a conformance target for the transport,
held against the corpus, not a second implementation of the core: it has no
persistence, no snapshots, no conflict policy, and a board that is a fixture.

The stub returns plain mappings and dataclasses where the core returns pydantic
models. The shapes are the same.
"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Any

from .envelope import PROTOCOL_VERSION, protocol_version

#: The operations the core SDK dispatches over an envelope.
OPERATIONS = (
    "submit_turn",
    "read_state",
    "read_diff",
    "propose_delta",
    "read_turn",
    "subscribe",
)

#: The fields the core assigns. A client may not supply them.
PROVENANCE_FIELDS = frozenset({"source", "agent_id"})

#: The fields a proposal body may carry, besides the reserved ones.
PROPOSAL_FIELDS = ("op", "key", "value", "confidence", "evidence_ref", "expected_seq")

#: The turn this stand-in has started. A turn it does not hold is unknown.
KNOWN_TURN_ID = "turn-0001"


@dataclass
class StubWireError:
    """A wire error with the core's field names."""

    code: str
    retryable: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    current_seq: int | None = None


@dataclass
class StubEnvelope:
    """An envelope with the core's field names."""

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


@dataclass
class SubmitTurnResponse:
    """The outcome of starting a turn, before the turn completes."""

    turn_id: str
    status: str
    action: str
    rule: str
    base_seq: int
    filler_phrase: str | None = None


@dataclass
class ReadStateResponse:
    """The whole authoritative board, not the bounded projection."""

    session_id: str
    seq: int
    mission: dict[str, Any]
    facts: dict[str, Any]
    sim_results: dict[str, Any]
    open_questions: dict[str, Any]
    notes: dict[str, Any]
    history: list[dict[str, Any]]
    complete: bool


@dataclass
class ReadDiffResponse:
    """The bounded projection, with an explicit completeness flag."""

    seq: int
    projected: dict[str, Any]
    recent_deltas: list[dict[str, Any]]
    omitted: dict[str, Any]
    complete: bool


@dataclass
class ProposeDeltaResponse:
    """The outcome of an agent-authored delta."""

    status: str
    seq: int | None = None
    applied: bool | None = None
    delta: dict[str, Any] | None = None
    error: StubWireError | None = None


@dataclass
class ReadTurnResponse:
    """The settled outcome of a turn."""

    turn_id: str
    status: str
    answer: str | None = None
    committed: list[dict[str, Any]] = field(default_factory=list)
    errors: list[StubWireError] = field(default_factory=list)
    final_seq: int = 0


def fallback_tool_specs() -> list[dict[str, Any]]:
    """Return the specifications generated from the core when it was released.

    The file is written by ``tools/generate_stub_specs.py`` and held against
    the core by the test suite, so the fallback cannot drift from the
    contract without a build going red.
    """
    text = resources.files(__package__).joinpath("stub_specs.json").read_text(encoding="utf-8")
    return json.loads(text)


def core_tool_specs() -> list[dict[str, Any]] | None:
    """Return the core's tool specifications, or None when it is not installed.

    The core owns the contract. A stand-in that publishes a hand-written copy
    of it teaches a client something the core does not say.
    """
    try:
        from platos_engine.sdk import core_tool_specs as specs
    except Exception:  # pragma: no cover - depends on the installed core
        return None
    return specs()


@lru_cache(maxsize=1)
def _proposal_operations() -> frozenset[str]:
    """Return the operations a proposal may name, as the core publishes them.

    The core's tool schema states the vocabulary. The stand-in reads it from
    the contract it publishes, so it cannot accept an operation the core
    would refuse.
    """
    specs = core_tool_specs() or fallback_tool_specs()
    for spec in specs:
        if spec.get("name") == "propose_delta":
            properties = spec.get("inputSchema", {}).get("properties", {})
            operations = properties.get("op", {}).get("enum") or ()
            return frozenset(str(operation) for operation in operations)
    return frozenset()


def _mission() -> dict[str, Any]:
    return {"goal": "Answer HTTP client requests."}


def _facts() -> dict[str, Any]:
    return {"transport": "http"}


def _proposal_from(envelope: Any) -> dict[str, Any]:
    """Read a proposal from an envelope payload, nested or carried flat.

    The flat spelling keeps the reserved fields as well, so a proposal that
    carries forged provenance is refused rather than quietly stripped of it.
    A stand-in that dropped the fields would answer a request the core
    refuses.
    """
    payload = getattr(envelope, "payload", None) or {}
    nested = payload.get("proposal")
    if isinstance(nested, dict):
        return dict(nested)
    return {
        key: value
        for key, value in payload.items()
        if key in PROPOSAL_FIELDS or key in PROVENANCE_FIELDS
    }


class StubSDK:
    """A stub of the core's `PlatoSDK` facade.

    Every result is deterministic and local. The stub records the envelopes it
    receives so tests can assert what the server sent.
    """

    def __init__(
        self,
        *,
        seq: int = 0,
        session_id: str = "default",
        auto_advance: bool = False,
        results: dict[str, dict[str, Any]] | None = None,
        errors: dict[str, StubWireError] | None = None,
    ) -> None:
        #: The board's sequence. The stand-in is a fresh board, like the one
        #: the corpus runs against, so it starts at zero.
        self.seq = seq
        self.session_id = session_id
        self.auto_advance = auto_advance
        self.results = deepcopy(results) if results else {}
        self.errors = dict(errors or {})
        self.calls: list[Any] = []
        #: The idempotency keys this stand-in has seen, and the text each was
        #: first used with.
        self._idempotency: dict[str, str] = {}

    def tool_specs(self) -> list[dict[str, Any]]:
        """Return the core's tool specifications, or the ones generated from it.

        The stub stands in for the core. When the core is installed, the stub
        publishes the core's own specifications. When it is not, it publishes
        the specifications generated from the core at release time, which the
        test suite holds against the core. Either way a client learns the
        core's contract, never a copy of it that was written by hand.
        """
        specs = core_tool_specs()
        if specs is not None:
            return deepcopy(specs)
        return fallback_tool_specs()

    def _state_payload(self) -> dict[str, Any]:
        """Return the board's whole state, as the core would give it."""
        seq = self.seq
        if self.auto_advance:
            self.seq = seq + 1
        return {
            "session_id": self.session_id,
            "seq": seq,
            "mission": _mission(),
            "facts": _facts(),
            "sim_results": {},
            "open_questions": {"q1": "Which transport?"},
            "notes": {},
            "history": [],
            "complete": True,
        }

    def _diff_payload(self) -> dict[str, Any]:
        """Return the board's bounded projection, as the core would give it."""
        return {
            "seq": self.seq,
            "projected": {"mission": _mission(), "facts": _facts()},
            "recent_deltas": [],
            "omitted": {"facts": 0, "history": 0},
            "complete": True,
        }

    def read_state(self) -> ReadStateResponse:
        """Read the whole authoritative board."""
        return ReadStateResponse(**self._state_payload())

    def read_diff(
        self,
        *,
        max_items_per_section: int = 20,
        max_recent_deltas: int = 5,
        max_chars: int = 12000,
    ) -> ReadDiffResponse:
        """Read the bounded state projection."""
        return ReadDiffResponse(**self._diff_payload())

    async def submit_turn(
        self,
        text: str,
        *,
        agent_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> SubmitTurnResponse:
        """Start a turn and return its identity and decision."""
        return SubmitTurnResponse(**self._submit_turn_answer())

    async def propose_delta(
        self, proposal: dict[str, Any], *, agent_id: str
    ) -> ProposeDeltaResponse:
        """Commit one delta the way the gatekeeper would."""
        payload = self._proposal_payload(proposal)
        error = payload.get("error")
        return ProposeDeltaResponse(
            status=payload["status"],
            seq=payload.get("seq"),
            applied=payload.get("applied"),
            delta=payload.get("delta"),
            error=StubWireError(**error) if isinstance(error, dict) else None,
        )

    async def read_turn(self, turn_id: str) -> ReadTurnResponse:
        """Read the settled outcome of a turn."""
        payload = self._turn_answer(turn_id)
        errors = payload.get("errors") or []
        return ReadTurnResponse(
            turn_id=payload["turn_id"],
            status=payload["status"],
            answer=payload.get("answer"),
            committed=list(payload.get("committed") or []),
            errors=[StubWireError(**error) for error in errors],
            final_seq=payload.get("final_seq", 0),
        )

    def _submit_turn_answer(self) -> dict[str, Any]:
        """Return one turn's handle, as the core would give it."""
        return {
            "turn_id": KNOWN_TURN_ID,
            "status": "running",
            "action": "local",
            "rule": "default",
            "base_seq": self.seq,
            "filler_phrase": None,
        }

    def _turn_answer(self, turn_id: str) -> dict[str, Any]:
        """Return one turn's outcome, as the core would give it.

        The core knows the turns it started. A turn it does not know is not
        an error: it is a read that says so, with the code the core uses.
        """
        if turn_id != KNOWN_TURN_ID:
            return {
                "turn_id": turn_id,
                "status": "unknown",
                "errors": [
                    {
                        "code": "not_found",
                        "retryable": "terminal",
                        "message": f"no turn with id {turn_id!r} is known to this session",
                        "details": {},
                        "current_seq": None,
                    }
                ],
                "final_seq": self.seq,
            }
        return {
            "turn_id": turn_id,
            "status": "completed",
            "answer": "Acknowledged.",
            "committed": [{"seq": self.seq, "op": "set_fact", "key": "transport"}],
            "errors": [],
            "final_seq": self.seq,
        }

    def _subscribe_answer(self, envelope: Any) -> dict[str, Any]:
        """Return the cursor over the board sequence, as the core would.

        The core has no push, so a subscription is a poll: the answer says
        which sequence was read and where the cursor started.
        """
        payload = getattr(envelope, "payload", None) or {}
        after_seq = int(payload.get("after_seq", 0) or 0)
        return {
            "seq": self.seq,
            "from_seq": after_seq,
            "advanced": self.seq > after_seq,
            "timed_out": False,
            "polls": 0,
            "source": "polling",
            "complete": True,
        }

    def _proposal_payload(self, proposal: dict[str, Any]) -> dict[str, Any]:
        """Return the response payload for one proposal, as the core would.

        The core decides a proposal. It refuses a proposal that names an
        operation it does not have, refuses one that carries provenance the
        core assigns itself, refuses one that declares no sequence or a
        sequence other than the board's, and commits the rest with the
        provenance the core assigns rather than the client's.

        The stand-in answers the same way, so a test that runs against it
        sees the answer the corpus states for the core.
        """
        reserved = sorted(set(proposal) & PROVENANCE_FIELDS)
        if reserved:
            return self._rejection(
                "invalid_request",
                "terminal",
                f"'{reserved[0]}' is assigned by the core and cannot be supplied",
                details={"refused": reserved},
            )
        op = proposal.get("op")
        if op not in _proposal_operations():
            return self._rejection(
                "invalid_request",
                "terminal",
                f"unknown operation: {op!r}",
                details={"op": op},
            )
        expected = proposal.get("expected_seq")
        if expected is None:
            return self._rejection(
                "validation_rejected",
                "terminal",
                (
                    f"Rejected delta {proposal.get('key')!r}: expected_seq is required, so "
                    "freshness is enforced rather than assumed."
                ),
                details={"reason": "freshness_required"},
            )
        if int(expected) != self.seq:
            return self._rejection(
                "stale_seq",
                "retryable",
                (
                    f"Rejected stale delta {proposal.get('key')!r}: expected board seq "
                    f"{expected}, current seq {self.seq}."
                ),
                details={"expected_seq": expected},
            )
        self.seq += 1
        return {
            "status": "committed",
            "seq": self.seq,
            "applied": True,
            "delta": {
                "seq": self.seq,
                "op": op,
                "key": proposal.get("key"),
                "value": proposal.get("value"),
                "source": "agent",
            },
        }

    def _rejection(
        self,
        code: str,
        retryable: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return a rejected proposal's payload, with the core's wire error."""
        return {
            "status": "rejected",
            "seq": None,
            "applied": None,
            "delta": None,
            "error": {
                "code": code,
                "retryable": retryable,
                "message": message,
                "details": details or {},
                "current_seq": self.seq,
            },
        }

    def _idempotency_conflict(self, envelope: Any) -> StubWireError | None:
        """Return the error when a key is reused for a different request.

        An idempotency key binds to the request that first used it: the same
        key with the same text returns the same turn, and the same key with
        different text is a conflict, which the core refuses.
        """
        key = getattr(envelope, "idempotency_key", None) or (
            getattr(envelope, "payload", None) or {}
        ).get("idempotency_key")
        if not key:
            return None
        text = str((getattr(envelope, "payload", None) or {}).get("text", ""))
        bound = self._idempotency.get(str(key))
        if bound is None or bound == text:
            return None
        return StubWireError(
            code="idempotency_conflict",
            retryable="terminal",
            message=f"idempotency key {key!r} was already used for another request",
            details={"idempotency_key": str(key)},
            current_seq=self.seq,
        )

    async def dispatch(self, envelope: Any) -> Any:
        """Handle one request envelope and return one response or error envelope."""
        self.calls.append(envelope)
        if getattr(envelope, "kind", None) != "request":
            return self._error(
                envelope,
                StubWireError(
                    code="invalid_request",
                    retryable="terminal",
                    message=(
                        "only request envelopes are supported, got "
                        f"{getattr(envelope, 'kind', None)!r}"
                    ),
                ),
            )
        if getattr(envelope, "v", None) != protocol_version():
            return self._error(
                envelope,
                StubWireError(
                    code="unsupported_version",
                    retryable="terminal",
                    message=f"unsupported protocol version: {getattr(envelope, 'v', None)!r}",
                ),
            )
        op = getattr(envelope, "op", None)
        if op not in OPERATIONS:
            return self._error(
                envelope,
                StubWireError(
                    code="invalid_request",
                    retryable="terminal",
                    message=f"unknown operation: {op!r}",
                ),
            )
        error = self.errors.get(str(op))
        if error is not None:
            return self._error(envelope, error)
        if op == "submit_turn":
            conflict = self._idempotency_conflict(envelope)
            if conflict is not None:
                return self._error(envelope, conflict)
        payload = self.results.get(str(op)) or self._payload_for(str(op), envelope)
        return StubEnvelope(
            v=envelope.v,
            id=envelope.id,
            ts=envelope.ts,
            kind="response",
            op=op,
            session_id=envelope.session_id,
            agent_id=envelope.agent_id,
            causation_id=envelope.causation_id,
            payload=deepcopy(payload),
        )

    def _payload_for(self, op: str, envelope: Any = None) -> dict[str, Any]:
        """Return the answer for one operation, as the core would give it."""
        if op == "submit_turn":
            key = getattr(envelope, "idempotency_key", None) or (
                getattr(envelope, "payload", None) or {}
            ).get("idempotency_key")
            if key:
                text = str((getattr(envelope, "payload", None) or {}).get("text", ""))
                self._idempotency.setdefault(str(key), text)
            return self._submit_turn_answer()
        if op == "read_state":
            return self._state_payload()
        if op == "read_diff":
            return self._diff_payload()
        if op == "propose_delta":
            return self._proposal_payload(_proposal_from(envelope))
        if op == "read_turn":
            turn_id = str((getattr(envelope, "payload", None) or {}).get("turn_id", ""))
            return self._turn_answer(turn_id)
        if op == "subscribe":
            return self._subscribe_answer(envelope)
        return {}

    def _error(self, envelope: Any, error: StubWireError) -> Any:
        return StubEnvelope(
            v=envelope.v,
            id=envelope.id,
            ts=envelope.ts,
            kind="error",
            op=envelope.op,
            session_id=envelope.session_id,
            agent_id=envelope.agent_id,
            causation_id=envelope.causation_id,
            error=error,
        )
