# Data service contract: domain operations, token exchange, no model calls

The data service ([ADR-0018](0018-one-data-platform-per-factory.md)) needs a contract that keeps the atomicity guarantees across a network boundary, without giving runtime environments database-level power.

- **Domain operations.** Every requirement that several records change together is one server-side operation committing in one transaction (claim a Work item; append Session entries with their spend rows and journal completions; complete a Run with its Result; answer a Human request exactly once). The Harness never holds a database transaction open across the network. Writes carry idempotency keys and the Work item's epoch; mutable objects use versioned updates (`ETag`/`If-Match`).
- **One service, routed by credential.** A single data service serves every agent and routes each request to that agent's database by the caller's credential. Listeners are separate per audience, each with its own token audience; there is no gateway in front of the service.
- **Identity.** A caller exchanges a bootstrap credential (a per-agent secret in Docker, a ServiceAccount token in Kubernetes, SPIFFE later) for a short-lived access token bound to the credential's generation, so rotating or revoking the credential invalidates its tokens. Credential kinds carry different rights; service credentials can never approve (ADR-0019). The single table of credential kinds and listeners is [data-platform.md §3.1](../design/data-platform.md#31-credential-kinds-and-listeners). Grants are deny-by-default and enforced by the service.
- **No model calls.** The data layer holds no LLM credentials. Embedding, extraction and consolidation run in Harness processes, which claim maintenance jobs under their own grants and Budget.

Details: `docs/design/technical-decisions.md` (TD-5 to TD-10, TD-17) and `docs/design/data-platform.md`.

## Considered Options

- **A data service per agent** (the first version of this ADR). Dropped: more services and credentials to run for 20 agents; one service routing by credential gives the same isolation, since each agent has its own database.
- **Remote transactions (begin and commit over the API) or generic CRUD.** Rejected because a crashed or slow runtime would hold database locks, and every client would have to implement the atomicity rules correctly.
- **Long-lived API keys per agent.** Rejected because a leaked key would stay valid indefinitely.
- **Model calls inside the data service** (Hindsight-style). Rejected because the data layer would then hold provider keys and spend money outside any agent's Budget.
