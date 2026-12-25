"""An in-process stub of the core's `PlatoSDK` surface.

The stub implements the same methods, request envelopes, response payloads,
and wire errors as the core SDK facade, without contacting a model, a cloud
provider, a container, or the network. It exists so this repository's
transport layer and console can be tested and demonstrated offline while the
core is still publishing the SDK facade.

The stub returns plain mappings and dataclasses where the core returns pydantic
models. The shapes are the same.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from .envelope import PROTOCOL_VERSION, protocol_version

#: The operations the core SDK dispatches.
OPERATIONS = ("submit_turn", "read_state", "read_diff", "propose_delta", "read_turn")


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


def _mission() -> dict[str, Any]:
    return {"goal": "Answer HTTP client requests."}


def _facts() -> dict[str, Any]:
    return {"transport": "http"}


def _proposal_from(envelope: Any) -> dict[str, Any]:
    """Read a proposal from an envelope payload, nested or carried flat."""
    payload = getattr(envelope, "payload", None) or {}
    nested = payload.get("proposal")
    if isinstance(nested, dict):
        return dict(nested)
    return {
        key: value
        for key, value in payload.items()
        if key in {"op", "key", "value", "confidence", "evidence_ref", "expected_seq"}
    }


class StubSDK:
    """A stub of the core's `PlatoSDK` facade.

    Every result is deterministic and local. The stub records the envelopes it
    receives so tests can assert what the server sent.
    """

    def __init__(
        self,
        *,
        seq: int = 3,
        session_id: str = "default",
        auto_advance: bool = False,
        results: dict[str, dict[str, Any]] | None = None,
        errors: dict[str, StubWireError] | None = None,
    ) -> None:
        self.seq = seq
        self.session_id = session_id
        self.auto_advance = auto_advance
        self.results = deepcopy(results) if results else {}
        self.errors = dict(errors or {})
        self.calls: list[Any] = []

    def tool_specs(self) -> list[dict[str, Any]]:
        """Return tool specifications with the core's names and schemas."""
        return [
            {"name": name, "description": f"The core operation {name}.", "inputSchema": {}}
            for name in OPERATIONS
        ]

    def read_state(self) -> ReadStateResponse:
        """Read the whole authoritative board."""
        seq = self.seq
        if self.auto_advance:
            self.seq = seq + 1
        return ReadStateResponse(
            session_id=self.session_id,
            seq=seq,
            mission=_mission(),
            facts=_facts(),
            sim_results={},
            open_questions={"q1": "Which transport?"},
            notes={},
            history=[],
            complete=True,
        )

    def read_diff(
        self,
        *,
        max_items_per_section: int = 20,
        max_recent_deltas: int = 5,
        max_chars: int = 12000,
    ) -> ReadDiffResponse:
        """Read the bounded state projection."""
        return ReadDiffResponse(
            seq=self.seq,
            projected={"mission": _mission(), "facts": _facts()},
            recent_deltas=[],
            omitted={"facts": 0, "history": 0},
            complete=True,
        )

    async def submit_turn(
        self,
        text: str,
        *,
        agent_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> SubmitTurnResponse:
        """Start a turn and return its identity and decision."""
        return SubmitTurnResponse(
            turn_id="turn-0001",
            status="running",
            action="local",
            rule="default",
            base_seq=self.seq,
            filler_phrase=None,
        )

    async def propose_delta(
        self, proposal: dict[str, Any], *, agent_id: str
    ) -> ProposeDeltaResponse:
        """Commit one delta the way the gatekeeper would."""
        payload = self._proposal_payload(proposal)
        return ProposeDeltaResponse(
            status=payload["status"],
            seq=payload["seq"],
            applied=payload["applied"],
            delta=payload["delta"],
            error=None if payload["error"] is None else StubWireError(**payload["error"]),
        )

    def _proposal_payload(self, proposal: dict[str, Any]) -> dict[str, Any]:
        """Return the response payload for one proposal, as the core would.

        The stub keeps the core's fail-closed freshness rule: a proposal that
        declares no sequence is rejected, a proposal that declares a sequence
        other than the current one is rejected, and neither is committed. A
        stub that committed either would advertise behaviour the core does not
        have, which is the one thing a stand-in must not do.
        """
        refused = sorted(set(proposal) & {"source", "agent_id"})
        if refused:
            return {
                "status": "rejected",
                "seq": None,
                "applied": None,
                "delta": None,
                "error": {
                    "code": "invalid_request",
                    "retryable": "terminal",
                    "message": f"'{refused[0]}' is assigned by the core and cannot be supplied",
                    "details": {"refused": refused},
                    "current_seq": None,
                },
            }
        expected = proposal.get("expected_seq")
        if expected is None:
            return {
                "status": "rejected",
                "seq": None,
                "applied": None,
                "delta": None,
                "error": {
                    "code": "validation_rejected",
                    "retryable": "terminal",
                    "message": (
                        f"Rejected delta {proposal.get('key')!r}: expected_seq is required, "
                        "so freshness is enforced rather than assumed."
                    ),
                    "details": {"reason": "freshness_required"},
                    "current_seq": self.seq,
                },
            }
        if int(expected) != self.seq:
            return {
                "status": "rejected",
                "seq": None,
                "applied": None,
                "delta": None,
                "error": {
                    "code": "stale_seq",
                    "retryable": "retryable",
                    "message": (
                        f"Rejected stale delta {proposal.get('key')!r}: expected board seq "
                        f"{expected}, current seq {self.seq}."
                    ),
                    "details": {},
                    "current_seq": self.seq,
                },
            }
        seq = self.seq + 1
        return {
            "status": "committed",
            "seq": seq,
            "applied": True,
            "delta": {"seq": seq, "op": proposal.get("op"), "key": proposal.get("key")},
            "error": None,
        }

    async def read_turn(self, turn_id: str) -> ReadTurnResponse:
        """Read the settled outcome of a turn."""
        return ReadTurnResponse(
            turn_id=turn_id,
            status="completed",
            answer="Acknowledged.",
            committed=[{"seq": self.seq, "op": "set_fact", "key": "transport"}],
            errors=[],
            final_seq=self.seq,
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
        if op == "submit_turn":
            return {
                "turn_id": "turn-0001",
                "status": "running",
                "action": "local",
                "rule": "default",
                "base_seq": self.seq,
                "filler_phrase": None,
            }
        if op == "read_state":
            state = self.read_state()
            return {
                "session_id": state.session_id,
                "seq": state.seq,
                "mission": state.mission,
                "facts": state.facts,
                "sim_results": state.sim_results,
                "open_questions": state.open_questions,
                "notes": state.notes,
                "history": state.history,
                "complete": state.complete,
            }
        if op == "read_diff":
            diff = self.read_diff()
            return {
                "seq": diff.seq,
                "projected": diff.projected,
                "recent_deltas": diff.recent_deltas,
                "omitted": diff.omitted,
                "complete": diff.complete,
            }
        if op == "propose_delta":
            return self._proposal_payload(_proposal_from(envelope))
        return {
            "turn_id": "turn-0001",
            "status": "completed",
            "answer": "Acknowledged.",
            "committed": [{"seq": self.seq, "op": "set_fact", "key": "transport"}],
            "errors": [],
            "final_seq": self.seq,
        }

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
