# Data service contract: domain operations, token exchange, no model calls

The data service ([ADR-0013](0013-data-layer-boundary-zero-trust.md)) needs a contract that keeps the atomicity guarantees across a network boundary, without giving runtime environments database-level power.

- **Domain operations.** Every requirement that several records change together is one server-side operation committing in one transaction (claim a Work item; append Session entries with their spend rows and journal completions; complete a Run with its Outcome and outbox records; answer a Human request exactly once). The Harness never holds a database transaction open across the network. Writes carry idempotency keys; mutable objects use versioned updates (`ETag`/`If-Match`).
- **Identity.** A runtime exchanges a bootstrap credential (a per-agent secret in Docker, a ServiceAccount token in Kubernetes, SPIFFE later) for a short-lived access token. Grants are deny-by-default and enforced by the service, with Postgres row-level security on `agent_id` as a second layer.
- **No model calls.** The data layer holds no LLM credentials. Embedding, extraction and consolidation run in Harness processes, which claim maintenance jobs from the queue under their own grants and Budget.

Details: `docs/design/technical-decisions.md` (TD-5 to TD-10, TD-17).

## Considered Options

- **Remote transactions (begin and commit over the API) or generic CRUD.** Rejected because a crashed or slow runtime would hold database locks, and every client would have to implement the atomicity rules correctly.
- **Long-lived API keys per agent.** Rejected because a leaked key would stay valid indefinitely.
- **Model calls inside the data service** (Hindsight-style). Rejected because the data layer would then hold provider keys and spend money outside any agent's Budget.
