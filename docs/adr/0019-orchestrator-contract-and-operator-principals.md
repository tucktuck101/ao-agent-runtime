# Orchestrator contract and operator principals

An external orchestrator (n8n, Kestra or a script) coordinates the agents, and people approve effects. Both need contracts that survive retries and cannot be forged by an agent. A Trigger may carry a **Correlation ID**: Triggers with different IDs never merge, and each ID binds to exactly one Work item and exactly one **Result** (the `ao.result` schema: status, Outcome, typed fields, trust, artefact links). Results are pushed to registered callbacks as Standard Webhooks-signed requests, retried until acknowledged or the 72-hour delivery window ends, with a lookup by correlation ID as fallback; a Result is written by the data service, and a downstream Trigger refers to it by `{agent, result_id}`, so the orchestrator cannot alter its content or trust. Result cursors are `(generation, seq)`: a restore increments the generation, and a stale cursor gets `409 cursor_generation_stale`. The orchestrator follows one pattern: an event-driven router with a durable inbox. People act as individual **operator principals** with one of three fixed roles per agent (`viewer`, `approver`, `admin`); erasure requires `admin`. **Service credentials** (the orchestrator, scripts) have scoped rights and can never approve; relays may assert an end user's identity within bounds in `grants.yaml`. Human requests are either an `approval` (gates an effect, answerable only by a principal with the `approver` or `admin` role) or a `question` (answerable by the person asked, whose answer is information, never authority).

Details: `docs/design/orchestration-and-operators.md`.

## Considered Options

- **Orchestrator uses the agent's HTTP Channel and reads Outcomes as Channel deliveries** (the earlier ADR-0015 wording). Dropped: no correlation, no exactly-one Result, no signing.
- **Agent-to-agent messaging or a bus inside the template.** Rejected: workflow orchestration is a non-goal.
- **Signed attestations of Results (JWS).** Dropped: the data service resolves the stored Result by reference, which needs no key management. Cross-platform provenance is Later.
- **Custom operator roles with parameterised rights.** Dropped for three fixed roles: nothing in the factory needs finer rights, and each extra right is another path to approve or erase.
- **A waiting orchestrator execution (Pattern B) with dynamic callback URLs and reattachment.** Deferred: the event-driven router survives restarts without per-execution callbacks.
- **A shared operator login, or approval by any credential.** Rejected: no individual accountability, and a compromised orchestrator could approve its own work.
