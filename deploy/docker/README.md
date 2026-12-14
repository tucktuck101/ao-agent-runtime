# Docker deployment

Docker is the initial supported deployment environment ([vision](../../docs/vision.md#deployment-model)). Tools run in Docker on every host; there is no local mode ([ADR-0020](../../docs/adr/0020-tool-runner-offline-slot-containers.md)). Not yet implemented. The designs are [data-platform.md](../../docs/design/data-platform.md), [execution.md](../../docs/design/execution.md), [trust-and-egress.md](../../docs/design/trust-and-egress.md) and [operations.md](../../docs/design/operations.md).

Two compose files: one **platform** per factory (`deploy/platform/` once split out of this repository) and one stack per agent that attaches to the platform's external networks. An agent repository starts no Postgres and no data service ([ADR-0018](../../docs/adr/0018-one-data-platform-per-factory.md)).

## Platform services

| Service | Contents | Database credentials |
|---|---|---|
| `data-service` | Domain operations for every agent, routed by the caller's credential; three listeners (agent, operator, internal); blobs; schedules; checkpoints and erasure coordinators; the ledger writer; the Run viewer | Yes |
| `ingress-gateway` | The only host-published port; Trigger intake, results, signed artefact links, inbound Channel adapters (generic signed webhook, GitHub, Slack) | No |
| connector containers | Polling inbound sources such as email and RSS, with credentials from the broker | No |
| `delivery-worker` | Delivers signed Result callbacks and Channel messages from the outbox to allowlisted recipients | No |
| `broker` | Credential broker and egress proxy: the only network route of tool runners and MCP hosts, and the Harness's tunnel to its model provider | No |
| `pgbouncer` | Transaction-mode pool with one entry per agent database | holds role secrets |
| `postgres` | One server: `ao_control` and a database per agent; pgvector and `pg_trgm`; `pg_wal` on its own volume; WAL archiving | n/a |
| ledger volume, backup target | An append-only ledger outside every database; base backups, WAL archive, checkpoint bundles on a separate disk | n/a |

## Agent services

| Service | Contents | Networks |
|---|---|---|
| `agent` | The Harness and the project's `agent/` directory; no inbound port | `ao-agent`, its own `harness-net` to the broker tunnel |
| `tool-runner-0 ... N` | One slot each (`max_concurrent_runs` plus borrow capacity): offline, scratch and control volumes, the declared workspace areas mounted behind permission gates | one internal egress network per slot, shared only with the broker (profile `none` if the agent declares no destination) |
| `mcp-<name>` | One container per declared stdio MCP server, same hardening as a slot | its own internal egress network |

Platform networks: `ao-ingress` (gateway only), `ao-agent`, `ao-operator` (loopback or VPN), `ao-internal`, `ao-data`, `ao-egress` (broker and delivery worker), `ao-backup`. `data-service` and `postgres` are never on `ao-egress`; no Harness can reach `ao-data`.

## `ao deploy`

`ao deploy [--plan] [--finalize]` provisions the deployment from `agent.yaml` and the operator-owned files: the agent's roles and database, the PgBouncer entry, credentials, the deployment PKI and secrets, expand migrations, grants, schedules and Objectives, tool declarations, prices, alert rules, and the generated slot and area services. `--plan` shows the effect on every registered agent and refuses a 21st agent or an unsupported engine version.

## Planned properties

- Zero trust and least privilege: each agent authenticates with its own secret, exchanged for short-lived tokens, and gets only the grants configured for it. TLS on every connection; the deployment CA is trusted explicitly by each tool, never added to a system store.
- Slot containers: all capabilities dropped except `SETUID` and `SETGID`, `no-new-privileges`, Docker's default seccomp profile, read-only root, process, memory and CPU limits, named volumes only, no Docker socket.
- Effect credentials live only in the broker's Docker secrets. The Harness holds its model-provider key and data-service token; provider keys are passed as secrets, never baked into images.
- Compose needs a snapshot-capable volume layout if the checkpoint pause cannot otherwise fit its bound; the supported layout is stated here once the M0.5 spike has measured it.
- Graceful shutdown on `SIGTERM` with a drain period; restarts are handled by the container restart policy.
- Nothing in `src/ao_harness/` depends on Docker. The same shape maps onto Kubernetes (later): Deployments for the stateless components, CloudNativePG, NetworkPolicies and ServiceAccount identity.
