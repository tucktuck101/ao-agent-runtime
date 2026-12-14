# Docker deployment

Docker is the initial supported deployment environment ([vision](../../docs/vision.md#deployment-model)). Not yet implemented.

## Services

| Service | Contents | Network | Reaches |
|---|---|---|---|
| `agent` | Harness process and the project's `agent/` directory; workspace volume | `runtime` | `data-service`, LLM providers, configured MCP servers, OTLP |
| `data-service` | Data engine API; blob volume | `runtime`, `data` | `postgres` |
| `postgres` | PostgreSQL with pgvector; pgmq installed as plain SQL by migrations; state volume | `data` only | nothing |

The `agent` and `postgres` share no network, so a runtime environment cannot reach the database ([ADR-0013](../../docs/adr/0013-data-layer-boundary-zero-trust.md)).

## Planned properties

- Zero trust and least privilege by default: each agent authenticates to `data-service` with its own short-lived credential and gets only the grants configured for it.
- `postgres`: dedicated least-privilege roles (migration owner; read-write role for `data-service`), TLS, no port exposed on the host, credentials as Docker secrets, its own volume and backups. The Postgres major version is pinned.
- `agent` runs as a non-root user and sees only its own workspace volume, plus any long-term storage explicitly granted to it. It holds no database credentials. Tool subprocesses have no network (ADR-0008).
- Provider credentials are passed as environment variables or secrets, never baked into images.
- Graceful shutdown on `SIGTERM`; restarts are handled by the container restart policy.
- Nothing in `src/ao_harness/` depends on Docker. The same shape maps onto Kubernetes as an agent workload (optionally Kata), a `data-service` Deployment, a CloudNativePG Cluster and NetworkPolicies.
