# Separate data layer, with zero trust and least privilege by default

Storage is a separate boundary from the runtime environment that agents execute in. The data layer is two containers on a private network: `data-service` (the API, plus blob storage on its own volume) and `postgres`, which only `data-service` can reach. A runtime environment (container now, possibly a Kata microVM later) holds no database credentials and has no embedded engine. It reaches only the data service's versioned HTTP API, and its filesystem access is limited to the files it creates in its own workspace, plus any long-term storage explicitly granted to it. Sessions, Memory, the queue, the journal, audit and blobs are all reached through the API. This holds in dev too; only the engine's own tests talk to Postgres directly.

Everything is zero trust and least privilege by default. Each runtime authenticates with its own short-lived credential and receives no permissions until they are granted. Grants are explicit and configurable per runtime: which Memory scopes, Session sets, blob areas and queues it may read or write. Operators extend permissions deliberately. The data service enforces agent isolation, Memory scope, quarantine (ADR-0010) and deletion cascades itself. Postgres uses dedicated least-privilege roles (a migration owner, and a read-write role for the service), TLS, no port exposed on the host, credentials as secrets, and its own volume and backups.

## Considered Options

- **Engine embedded in each agent, with direct database credentials.** Rejected because a compromised or prompt-injected runtime could read every agent's data in a shared store.
- **Agents connect directly to Postgres, isolated by per-agent roles and row-level security.** Rejected because trust and scope rules would live in SQL policies, and changing the engine would mean upgrading every agent at once.
- **The whole data layer in one container with a process supervisor.** Rejected because it goes against one main process per container, and CloudNativePG manages Postgres in its own pods anyway. The two-container boundary maps directly onto a data-service Deployment, a CloudNativePG Cluster and a NetworkPolicy.

## Consequences

- Every storage operation is a network call to the data service; the API must batch and stream sensibly.
- The grant model and credential issuance are defined in [ADR-0014](0014-data-service-contract.md). Grants live in an operator-owned `grants.yaml` mounted into the data service, never in `agent.yaml`.
