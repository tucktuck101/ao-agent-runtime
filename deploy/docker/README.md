# Docker deployment

Docker is the initial supported deployment environment ([vision](../../docs/vision.md#deployment-model)). Tools run in Docker on every host; there is no local mode ([ADR-0020](../../docs/adr/0020-tool-runner-offline-slot-containers.md)). Docker Engine 28 or newer is required. Not yet implemented. The designs are [data-platform.md](../../docs/design/data-platform.md), [execution.md](../../docs/design/execution.md), [trust-and-egress.md](../../docs/design/trust-and-egress.md) and [operations.md](../../docs/design/operations.md).

Two compose files: one **platform** per factory (`deploy/platform/` once split out of this repository) and one stack per agent. An agent repository starts no Postgres and no data service ([ADR-0018](../../docs/adr/0018-one-data-platform-per-factory.md)).

## Platform services

| Service | Contents | Database credentials |
|---|---|---|
| `data-service` | Domain operations for every agent, routed by the caller's credential; four listeners (agent, intake, operator, internal); blobs; schedules; erasure coordinator; backup jobs; the ledger writer (M5); the audited inspect API behind `pukumahi inspect` | Yes |
| `broker` | Credential broker and egress proxy: the only network route of tool runners and the Harness's tunnel to its model provider; plus the delivery module that sends signed Result callbacks from the outbox | No |
| `postgres` | One server: `pukumahi_control` and a database per agent; pgvector and `pg_textsearch`; `pg_wal` on its own volume; WAL archiving. No pooler: the data service holds bounded pools per agent | n/a |
| ledger volume (M5), backup target | An append-only record of erasures and security events outside every database; base backups, the WAL archive and copied blobs on a separate disk | n/a |

There is no connector container and no public ingress. The orchestrator reaches the data service's intake listener on its own network.

## Agent services

| Service | Contents | Networks |
|---|---|---|
| `agent` | The Harness and the project's `agent/` directory; no inbound port; healthcheck is the exec command `pukumahi-harness health` | its own `harness-net-<agent>` |
| `tool-runner-0 ... N-1` | One slot each (`max_concurrent_runs` slots): offline, scratch and control volumes, the declared workspace areas as one private copy per slot | one `egress-<agent>-<slot>` network per slot, shared only with the broker |

## Networks

Per-agent networks (`harness-net-<agent>` and the per-slot `egress-<agent>-<slot>`) are created by `pukumahi deploy` as external networks owned by the platform, with `internal: true` and `com.docker.network.bridge.gateway_mode_ipv4=isolated` (and the IPv6 equivalent). `pukumahi deploy` connects `data-service` and `broker` to them with `docker network connect` on the running containers, so adding an agent never recreates or restarts a shared service. Shared services mount one secrets directory and load new agents' secret files on a registry rescan.

| Platform network | Members |
|---|---|
| `pukumahi-orchestrator` | `data-service` (intake listener) and the orchestrator |
| `pukumahi-operator` | `data-service` (operator listener); loopback or VPN |
| `pukumahi-internal` | `data-service` (internal listener) and `broker` |
| `pukumahi-data` | `data-service`, `postgres`, the provisioning and backup jobs |
| `pukumahi-egress` | `broker` only: its route to the Internet |
| `pukumahi-backup` | backup jobs, `postgres` WAL archive, the backup target |

`data-service` and `postgres` are never on `pukumahi-egress`; no Harness can reach `pukumahi-data`. The full table and invariants are in [data-platform §1.3](../../docs/design/data-platform.md).

## `pukumahi deploy`

`pukumahi deploy [--plan]`, run by an `admin` principal with their key (unattended CI deploy is Later), provisions the deployment from `agent.yaml` and the operator-owned files: the agent's roles and database, credentials and secrets, the bootstrap `admin`'s public key (made with `pukumahi keygen`), expand migrations, grants, schedules and Objectives, tool declarations, prices, alert rules, and the generated slot services and networks. `pukumahi deploy` and `pukumahi agent retire` delete the orphaned volumes of a removed slot or retired agent directly; the only slot tasks are `area.reset` and `scratch.wipe`. `pukumahi deploy` also closes the open tasks of removed slots and areas, and `pukumahi agent retire` cancels the agent's non-terminal items. `--plan` shows the effect on every registered agent and refuses a 21st agent or an unsupported engine version.

## Planned properties

- Zero trust and least privilege: each agent authenticates with its own secret, exchanged for short-lived tokens, and gets only the grants configured for it. There is no internal PKI or TLS on single-host Compose; TLS is required on every connection that crosses a host boundary ([data-platform §4.7](../../docs/design/data-platform.md)).
- Slot containers: all capabilities dropped except `SETUID` and `SETGID`, `no-new-privileges`, Docker's default seccomp profile, read-only root, process, memory and CPU limits, named volumes only, no Docker socket.
- Effect credentials live only in the broker's secrets directory (the one host directory the broker mounts, not Compose secrets; [operations §3.3](../../docs/design/operations.md)). The Harness holds its own model-provider key and data-service token, passed as secret files and never baked into images.
- Backups pause nothing: no special volume layout is needed for them. Workspaces are not backed up; after a restore persistent areas are re-created.
- Graceful shutdown on `SIGTERM` with a drain period; restarts are handled by the container restart policy.
- Nothing in `src/pukumahi.harness/` depends on Docker. The same shape maps onto Kubernetes (later): Deployments for the stateless components, CloudNativePG, NetworkPolicies and ServiceAccount identity.
