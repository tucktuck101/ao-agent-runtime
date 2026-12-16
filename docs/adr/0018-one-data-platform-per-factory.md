# One data platform per factory

Storage is a separate boundary from the runtime environments agents execute in, shared by all agents of a factory. The platform is one data service that routes by the caller's credential, the broker (egress proxy, credential broker and delivery module), and one PostgreSQL server holding a database per agent, plus a control database for the registry, credentials and principals. The orchestrator calls the data service's intake listener on its own network; there is no gateway in front of the service. Each agent has a bounded connection pool in the data service (its allocation) backed by Postgres per-database `CONNECTION LIMIT`, a byte quota and monitoring. Backup never pauses the platform: a Postgres base backup plus continuous WAL archive (point-in-time recovery, RPO about 2 minutes) and a continuous blob copy, with a per-agent logical export and import (an import replays the agent's whole erasure ledger); restore ends in a fail-closed recovery mode that blocks every unfinished item, invalidates every open or answered approval and resets persistent areas. Triggers from the last couple of minutes before a disaster restore may run twice. Identity is by token exchange; there is no internal PKI or TLS on single-host Compose, and TLS is required on every connection that crosses a host boundary (Kubernetes, remote Postgres, provider and egress traffic). Runtime environments hold no database credentials and embed no engine; they reach only the versioned API, with deny-by-default grants in an operator-owned `grants.yaml`, never `agent.yaml`. The data service enforces Memory scope and deletion cascades; erasure is complete inside the platform: the subject index and a complete scan across every agent run first, operator-reviewed and with no hold; the affected agents then stop claims, cancel every non-terminal Run (deleting scratch and stashes), rescan only what was written since, finalise and reset every area copy; control-plane personal data (operator display names, contact fields, source addresses in audit tables) is pseudonymised for an operator subject; and the platform records erasure events in a ledger kept outside the databases (built late, M7) so erasures are re-applied after a restore. The ledger is the only hash-chained record. Each agent has its own database, so tables carry no `agent_id` and no row-level security between agents.

Details: `docs/design/data-platform.md`.

## Considered Options

- **Two containers per agent: its own data service plus Postgres** (the earlier ADR-0013, then a data service per agent on a shared server). Dropped: it multiplies services, credentials and upgrades for 20 agents.
- **A fully separate Postgres per agent.** Rejected: N servers to operate.
- **One shared database for all agents, kept apart by row-level security.** Rejected: multi-tenancy machinery, one failure domain.
- **Agents connect directly to Postgres with per-agent roles.** Rejected: trust and scope rules would live in SQL policies, and an engine change would upgrade every agent at once.
- **Embedding the engine in each agent.** Rejected: a compromised runtime could read its store.
- **PgBouncer in front of Postgres.** Dropped: for 20 agents bounded psycopg pools and `CONNECTION LIMIT` give the same cap without another process, TLS hop and transaction-pooling rules. A transaction-scope lint stays, so adding a pooler later is configuration.
- **An ingress gateway with built-in inbound adapters and connector containers.** Dropped: the orchestrator (n8n or Kestra) already handles Slack, GitHub and email and calls the intake listener. Public listeners are Later.
- **A fleet-wide Checkpoint taken by quiescing the platform (with workspace snapshots).** Replaced by zero-pause backup: pausing every agent for each backup and requiring snapshot-capable volumes cost more than re-cloning areas and accepting a short window of lost blobs, which restore reports.
- **An import that replays only ledger records after an export boundary (`ledger_seq`).** Replaced by replaying the agent's whole ledger idempotently: a boundary was one more value to keep consistent with the bundle.
- **Holding the affected agents before the scan and review, and waiting for in-flight Runs.** Replaced: scan and review run with no hold, and the hold cancels every non-terminal Run, so it is short and needs no human step.
- **A hash-chained ledger on the hot path (Trigger ledgering).** Reduced to erasure and security records outside the databases.
- **Hash chains inside the databases** (on audit, auth, operator, egress and memory-decision tables). Dropped: anyone able to rewrite a row can recompute a chain kept beside it, so only the ledger, which sits outside the databases, claims tamper evidence.
- **Internal PKI and TLS between containers on one Docker host.** Dropped: certificate issuance and rotation protect a network that the host and its Docker bridge already isolate.

## Consequences

- The data service holds the credentials of every agent database; no other platform component holds any.
- Every storage operation is a network call; the API batches and streams.
