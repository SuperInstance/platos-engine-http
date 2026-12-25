# Plato's Engine HTTP Server

> An HTTP front-end is a sibling of the core. It adds a dependency graph and a security surface, so it lives beside the core instead of inside it.

[Plato's Engine](https://github.com/SuperInstance/platos_engine) is a shared-state asynchronous multi-agent orchestrator: an authoritative `Blackboard`, a single-writer `Gatekeeper` that validates and atomically commits structured `DeltaProposal` objects, a deterministic `Router`, and four workers. Its core package stays dependency-light and offline-CI friendly.

This repository is an HTTP sibling of the core. It serves the core's operations over HTTP and ships a small static console. It depends on the core and on a web framework; the core depends on neither.

## What this server does

- Exposes **one envelope endpoint** that speaks the core's wire protocol directly: one request envelope in, one response or error envelope out.
- Exposes **five REST routes**, one per core operation. Each route builds an envelope and goes through the same `dispatch`. The REST layer translates; it never decides.
- Assigns the **agent identity on the server side**. A client can neither choose its identity nor supply provenance.
- Maps the core's **wire errors** onto HTTP statuses without losing the error code, the retryability, or the board sequence number.
- Serves a **static console** that submits a turn, shows the routing decision, reads the turn's result, and renders the bounded state projection with its omission counts.
- Streams **server-sent events** that report when the board sequence advances. The stream polls; the core does not push.

## Install

```bash
git clone https://github.com/SuperInstance/platos-engine-http.git
cd platos-engine-http
python3 -m pip install -e ".[dev]"
```

The core is consumed from GitHub (`platos-engine @ git+https://github.com/SuperInstance/platos_engine.git`); it is not on PyPI yet. The dependency is pinned to a commit, `79af5f3`, so the core cannot change underneath this server without a pull request here. The HTTP layer imports the core lazily, so the package installs and the transport layer can be tested without a core build.

## Run

```bash
python3 -m pip install -e ".[dev]"

# Serve the deterministic in-process stub. No model, cloud, container, or network request.
platos-engine-http --stub --host 127.0.0.1 --port 8080

# Serve a live core. The configuration is the core's own engine configuration.
platos-engine-http --config configs/thor_128gb.yaml --goal "Compare two options."
```

Then open <http://127.0.0.1:8080/console/>.

| Option | Environment variable | Default | Purpose |
| --- | --- | --- | --- |
| `--config` | `PLATO_HTTP_CONFIG` | `configs/thor_128gb.yaml` | Path to the core's engine configuration file. |
| `--goal` | `PLATO_HTTP_GOAL` | `Answer HTTP client requests.` | Mission goal for the engine. |
| `--session-id` | `PLATO_HTTP_SESSION_ID` | `default` | Session the engine talks to. |
| `--agent-id` | `PLATO_HTTP_AGENT_ID` | `http-agent` | Server-side agent identity. |
| `--host` | `PLATO_HTTP_HOST` | `127.0.0.1` | Address to bind. |
| `--port` | `PLATO_HTTP_PORT` | `8080` | Port to bind. |
| `--event-interval` | — | `1.0` | Poll interval of the event stream, in seconds. |
| `--stub` | — | off | Serve the deterministic in-process stub instead of a live core. |

## Routes

| Method | Path | Core operation | Purpose |
| --- | --- | --- | --- |
| `POST` | `/v1/envelope` | any | One request envelope in, one response or error envelope out. |
| `POST` | `/v1/turns` | `submit_turn` | Submit one user turn. Body: `text`, optional `idempotency_key`. |
| `GET` | `/v1/turns/{turn_id}` | `read_turn` | Read the status, answer, and committed deltas of one turn. |
| `GET` | `/v1/state` | `read_state` | Read the whole authoritative board. |
| `GET` | `/v1/state/diff` | `read_diff` | Read the bounded projection. Query: `max_items_per_section`, `max_recent_deltas`, `max_chars`. |
| `POST` | `/v1/deltas` | `propose_delta` | Propose one structured delta for the gatekeeper to validate and commit. |
| `GET` | `/v1/events` | — | Server-sent events for the board sequence. Query: `interval`, `max_events`, `max_polls`. |
| `GET` | `/console/` | — | The static console. |
| `GET` | `/healthz` | — | Liveness and the server's configuration. |

The REST routes return the operation's payload. The envelope endpoint returns the whole envelope, because the envelope **is** the protocol.

Every REST route builds a request envelope and calls the core SDK's `dispatch`. The server adds no validation of its own beyond refusing fields the core owns, no second write path, and no decision of its own about routing.

```bash
curl -s http://127.0.0.1:8080/v1/turns \
  -H 'content-type: application/json' \
  -d '{"text": "Compare two implementation options."}'

curl -s http://127.0.0.1:8080/v1/state/diff

curl -s http://127.0.0.1:8080/v1/envelope \
  -H 'content-type: application/json' \
  -d '{"id": "env-1", "kind": "request", "op": "read_state"}'
```

A proposal body may be nested under a `proposal` key or carried directly in the request body. Both spellings are accepted:

```bash
curl -s http://127.0.0.1:8080/v1/deltas \
  -H 'content-type: application/json' \
  -d '{"proposal": {"op": "set_fact", "key": "transport", "value": "http", "expected_seq": 0}}'

curl -s http://127.0.0.1:8080/v1/deltas \
  -H 'content-type: application/json' \
  -d '{"op": "set_fact", "key": "transport", "value": "http", "expected_seq": 0}'
```

## Identity and provenance

The agent identity comes from the server's own configuration (`--agent-id` or `PLATO_HTTP_AGENT_ID`) and is placed on every request envelope. A client-supplied `agent_id` is refused with `invalid_request`. The session is the server's too; a client may not select one. The core's proposal schema requires an agent id that matches `^[a-z][a-z0-9_.-]{0,63}$`, so the configured identity should be lowercase.

Provenance is assigned by the core, not by the model and not by this server. The server refuses client-supplied `source` and `agent_id`, at the top level and inside a proposal. The freshness check (`expected_seq`), the writer identity, and the source of a committed delta are the core's business. The only write path here is `propose_delta` through the gatekeeper.

**This server has no authentication.** There is no token, no session cookie, and no user model. Every client that can reach the socket has the server's identity. The server therefore binds to `127.0.0.1` by default; put it behind an authenticating proxy before it listens on a routable address, and do not expose it to an untrusted network.

## Errors

A failed request returns the core's wire error verbatim in the body:

```json
{
  "error": {
    "code": "stale_seq",
    "retryable": "retryable",
    "message": "the proposal was based on a stale board sequence",
    "details": {},
    "current_seq": 11
  }
}
```

- `code` is the core's error code.
- `retryable` is the core's retryability: `retryable` or `terminal`. It tells the client whether another attempt can help.
- `current_seq` is the board sequence the core considers current. A stale write needs it to be rebuilt.
- `details` carries whatever structured context the core attached.

The HTTP status is derived from the code, and the mapping is fixed:

| Core error code | HTTP status | Meaning |
| --- | --- | --- |
| `invalid_request` | 400 | The request was refused before it reached the core, or the core refused it. |
| `unsupported_version` | 400 | The envelope's protocol version is not supported. |
| `session_not_found` | 404 | The session is unknown. |
| `not_found` | 404 | The turn or object is unknown. |
| `stale_seq` | 409 | The proposal was based on a stale board sequence. |
| `conflict` | 409 | The write conflicted with another write. |
| `idempotency_conflict` | 409 | The idempotency key was already used for another request. |
| `validation_rejected` | 422 | The gatekeeper rejected the proposal. |
| `persistence_failed` | 503 | The board could not be written; the write did not happen. |
| `commit_indeterminate` | 500 | The commit may or may not have happened; the state is unknown. |
| `commit_unpublished` | 500 | The commit stands, but the board was not advanced to it. |
| `internal` | 500 | The core failed unexpectedly. |
| `inference_failed` | 502 | The worker could not produce an answer. |
| `transport_failed` | 502 | The transport to the worker failed. |
| `route_unavailable` | 503 | The selected route is unavailable. |

An unknown code maps to 500. The body always carries the wire error, so a client never has to parse free text to decide whether to retry.

A proposal the gatekeeper **rejects** is not a transport failure. The core answers it with a successful read whose payload carries `status: "rejected"` and the wire error, and the HTTP status follows that error code: a stale proposal is a `409`, a validation rejection is a `422`. The wire error stays in the body, so the client can read the board sequence the core considers current and rebuild the proposal.

A turn that completed with worker errors is reported as a successful read whose `errors` array holds the same wire-error shape.

## The console

The console is one static page at `/console/`. It is plain HTML, CSS, and JavaScript: no build step, no framework, no CDN dependency, and no external host in any of its files.

It does four things:

1. **Submits a turn** with `POST /v1/turns`.
2. **Shows the routing decision** the core returned: the turn id, the action, the rule, the base sequence, and the cloud filler phrase if the core produced one.
3. **Reads the turn to completion** with `GET /v1/turns/{turn_id}`, showing the status, the answer, and any worker errors.
4. **Renders the bounded state projection** from `GET /v1/state/diff`, section by section, with the core's omission counts and completeness flag visible. The projection is the core's bounded view for a model, not the whole board, and the console says so.

## The event stream is a poll

`GET /v1/events` is a server-sent event stream. **It is a poll, not a push from the core.**

The core has no subscription interface, no callback registration, and no change notification. The stream therefore reads the board sequence through the SDK's `read_state` on an interval and emits a `committed` event when the sequence advances:

```text
event: hello
data: {"seq": 0, "session_id": "default", "source": "polling", "interval_sec": 1.0, "ts": "..."}

event: committed
data: {"seq": 1, "previous_seq": 0, "session_id": "default", "source": "polling", "ts": "..."}
```

The first event states `"source": "polling"` so a client cannot mistake it for a core push. A commit that happens between two polls is reported at the next poll; the sequence is authoritative, the timing is not. `max_events` bounds the number of events and `max_polls` bounds the number of polls, so a client can always bound the stream.

## Evidence boundary

**This server exposes deterministic Python behavior of the core: HTTP framing, the envelope translation, the route table, the identity rules, the error mapping, the polling loop, and the console's rendering. It is not evidence of any live model request, cloud call, cache hit, latency measurement, or hardware validation.**

Concretely:

- The test suite runs against an in-process stub of the core SDK, and the conformance suite runs against the real core in the same process, checked against the corpus the core ships. No test contacts a model server, a cloud provider, a container, or the network.
- `--stub` serves that same stub. It proves the transport and the console, not engine behavior.
- The stub answers the core's contract where the core's conformance corpus states it: it refuses a stale proposal, a proposal naming an operation the core does not have, a proposal carrying provenance the core assigns itself, and a key that was already used for another request; it answers an unknown turn and a subscription the way the core does; and it commits with the provenance the core assigns. It is still not the core: it has no persistence, no snapshots, and no conflict policy, and its board is a fixture. The authoritative behaviour is the core's, and the conformance corpus is what checks the two against each other: the corpus test runs the whole set through this server against the stand-in, and the number of disagreements is zero and stays zero.
- No latency, throughput, memory-residency, token-throughput, or cache-reuse measurement has been recorded, and none is claimed.
- A successful `submit_turn` over a live core means the engine accepted a turn. It does not mean a model was reached, that a proposal was committed, or that an answer was produced.
- The event stream's `committed` event means the board sequence changed between two polls. It does not mean the core pushed an event, and it does not say what changed.
- The core's own guarantees apply here unchanged: the gatekeeper is the only writer, stale proposals are rejected rather than rebased, and a failed worker cannot invent state or an answer.

## Development

```bash
python3 -m pip install -e ".[dev]"
python3 -m ruff check .
python3 -m ruff format --check .
python3 -m mypy
python3 -m pytest -q
```

The tests need no services. CI runs the same commands on Python 3.11 and 3.12.

The stand-in's fallback tool specifications are generated from the core rather than written by hand. After the core pin moves, regenerate them and commit the result:

```bash
python3 tools/generate_stub_specs.py
```

The test suite then says whether the file and the pinned core still agree.

## Repository map

```text
platos-engine-http/
├── src/platos_engine_http/
│   ├── app.py            # the routes, the REST-to-envelope translation, and the CLI
│   ├── envelope.py       # request to envelope, envelope to JSON, and the error mapping
│   ├── events.py         # the polling server-sent event stream
│   ├── stub.py           # in-process stub of the core SDK facade
│   ├── stub_specs.json   # the core's tool specifications, generated from the core
│   └── console/          # the static console: index.html, app.js, style.css
├── tools/
│   └── generate_stub_specs.py  # writes stub_specs.json from the core's own contract
├── tests/                # route, event-stream, console, and conformance tests
└── .github/workflows/ci.yml
```

## Contributing

Read [AGENTS.md](AGENTS.md) before changing the design. The core owns the contract, the core owns provenance, and the core owns the only write path.

## License

MIT — see [LICENSE](LICENSE).
