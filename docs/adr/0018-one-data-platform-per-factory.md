# One data platform per factory

Storage is a separate boundary from the runtime environments agents execute in, shared by all agents of a factory. The platform is one ingress gateway, one data service that routes by the caller's credential, one delivery worker, the broker and egress proxy, and one PostgreSQL server holding a database per agent behind a PgBouncer pooler, plus a control database for the registry, credentials and principals. Each agent has a connection allocation, a byte quota and monitoring. Backup is fleet-wide with a per-agent logical export and import; restore ends in a fail-closed recovery mode. Runtime environments hold no database credentials and embed no engine; they reach only the versioned API, with deny-by-default grants in an operator-owned `grants.yaml`, never `agent.yaml`. The data service enforces Memory scope, labels and deletion cascades; erasure is complete inside the platform, following lineage IDs across agents and recording erasure events. Each agent has its own database, so tables carry no `agent_id` and no row-level security between agents.

Details: `docs/design/data-platform.md`.

## Considered Options

- **Two containers per agent: its own data service plus Postgres** (the earlier ADR-0013, then a data service per agent on a shared server). Dropped: it multiplies services, credentials and upgrades for 20 agents.
- **A fully separate Postgres per agent.** Rejected: N servers to operate.
- **One shared database for all agents, kept apart by row-level security.** Rejected: multi-tenancy machinery, one failure domain.
- **Agents connect directly to Postgres with per-agent roles.** Rejected: trust and scope rules would live in SQL policies, and an engine change would upgrade every agent at once.
- **Embedding the engine in each agent.** Rejected: a compromised runtime could read its store.

## Consequences

- The data service holds the credentials of every agent database; the gateway holds none.
- Every storage operation is a network call; the API batches and streams.
