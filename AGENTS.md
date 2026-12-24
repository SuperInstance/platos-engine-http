# AGENTS.md

Rules for any agent or contributor modifying **Plato's Engine HTTP**:

1. **The core owns the contract.** Operations, payloads, and errors come from the core SDK's `dispatch`. Never re-derive an operation table, never re-implement validation, and never add an operation the core does not implement.
2. **Preserve the one-writer rule.** This server adds no write path. The only way to change state is the core's `propose_delta`, which the `Gatekeeper` validates and commits. A route must never mutate the board, the gatekeeper, or a snapshot directly.
3. **Provenance is not the client's to assign.** The core sets the source, the writer identity, and the freshness check. Refuse client-supplied `source` and `agent_id`, at the top level and inside a proposal.
4. **The identity is the server's.** `agent_id` comes from the server's configuration or the authenticated identity. A client-supplied identity is an `invalid_request`, not an override.
5. **Never swallow an error.** The core's wire error keeps its `code`, its `retryability`, its `message`, its `details`, and its `current_seq` in the JSON body. Do not replace a failure with free text, and do not retry on the client's behalf.
6. **Keep the dependency boundary.** The web framework belongs in `app.py` and nowhere else. The core must not gain an HTTP dependency, and this repository must not grow a dependency graph the core does not need.
7. **Do not describe the event stream as a push.** The core has no subscription interface. The stream polls the board sequence, and every document, event, and comment must say so.
8. **The core repository is read-only from here.** Do not modify a core checkout from this repository, and do not vendor core code.
9. **Separate target from measurement.** This server proves HTTP framing, the envelope translation, the route table, the identity rules, the error mapping, the polling loop, and the console's rendering. It does not prove a live model request, a cloud call, a cache hit, a latency number, or hardware behavior. Do not claim any of those from a mocked or stubbed test.
10. **Do not expose secrets or trigger unapproved cost.** Never commit `.env` files, credentials, or traces. Cloud escalation stays disabled by default in the core configuration; obtain owner approval before real paid requests.
11. **Validate every change.** Run `ruff check`, `ruff format --check`, and `pytest`. Keep CI independent of model servers, cloud providers, and Docker.
