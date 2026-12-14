# Technical decisions

An index of the implementation-level decisions, numbered `TD-n` so code and reviews can refer to them. Each entry says whether it still holds, was amended, or was replaced, and where the detail lives. The six specs own the detail: [execution](execution.md), [memory](memory.md), [operations](operations.md), [data-platform](data-platform.md), [trust-and-egress](trust-and-egress.md), [orchestration-and-operators](orchestration-and-operators.md). Terms are defined in [GLOSSARY.md](../../GLOSSARY.md).

A decision that turns out to be hard to reverse is promoted to an ADR. Decisions that change visible behaviour are listed in [Decisions confirmed by the maintainer](#decisions-confirmed-by-the-maintainer); the round-2 decisions are in the [rebuttal ledger](../reviews/rebuttal-ledger.md).

| TD | Status | Subject | Detail |
|---|---|---|---|
| 1 | Amended | Packages and images | below |
| 2 | Amended | Postgres major version | below |
| 3 | Amended | Database access | below |
| 4 | Amended | Migration runner | below |
| 5 | Amended | Domain operations | below |
| 6 | Amended | HTTP API | below |
| 7 | Amended | Client retries | below |
| 8 | Amended | Runtime identity | below |
| 9 | Amended | Grants | below |
| 10 | Amended | Postgres roles | below |
| 11 | **Replaced** | Tenancy | [data-platform §1, §4.6](data-platform.md) |
| 12 | Amended | Session partitions | below |
| 13 | **Replaced** | Queues | [execution §3, §4](execution.md), [data-platform §3.5](data-platform.md) |
| 14 | Amended | Blobs | below |
| 15 | **Replaced** | Memory schema | [memory MEM-2 to MEM-6](memory.md) |
| 16 | Amended | Time | below |
| 17 | Amended | No model calls in the platform | below |
| 18 | **Replaced** | Extraction selection | [memory MEM-10](memory.md) |
| 19 | Amended | `reflect` | below |
| 20 | Amended | OpenTelemetry | below |
| 21 | Amended | Tests | below |
| 22 | New | Cleartext `CONNECT` leg | below |
| 23 | New | Default Harness provider route | below |
| 24 | New | Pooled-connection rules | below |
| 25 | New | BM25 in SQL, no extension | below |

## Packaging and code layout

**TD-1: Three import packages, one distribution, several images.** `src/ao_harness/` is the agent Harness. `src/ao_data/` is the Data layer: the data service plus the gateway, delivery worker and broker components, each its own subpackage. `src/ao_runner/` is the tool-runner supervisor. All ship in the one `ao-agent-runtime` distribution (`uv_build` accepts several modules); server-only dependencies sit behind a `data` extra. Images: `agent` (Harness), `tool-runner` (supervisor and toolchain, no `ao_harness` code), `data-service`, `ingress-gateway`, `delivery-worker`, `broker`. The gateway, delivery worker and broker hold no database credentials and never import the database access code. The Harness never imports `ao_data`; it reaches the platform only through the HTTP client in `ao_harness.storage`. Contract types live in `ao_harness.storage.contracts` and are imported by `ao_data`, never the other way round. The sink decision function is a shared pure module in the contracts package with golden tests ([trust §2.5](trust-and-egress.md)).

**TD-2: The Postgres major version is chosen on its merits, then pinned.** pgmq no longer constrains it. pgvector 1.0.0 is available for PostgreSQL 18 and 19 on CloudNativePG. The spec statements were verified against the 18 documentation and are unverified for 19 ([operations §2.9](operations.md)). The platform spike (M0.5) picks the major version; moving to a new major version is a deliberate platform event for all agents at once.

**TD-3: Database access uses `psycopg` 3 (async) with `psycopg_pool`, and no ORM.** Queries are typed functions returning Pydantic models. The service reaches Postgres through PgBouncer in transaction mode and obeys TD-24. The migration runner uses a direct connection.

**TD-4: An in-house migration runner.** Plain SQL files (`NNNN_name.sql`), forward-only, each in its own transaction unless the header says otherwise. Each file declares a phase (`expand`, `online`, `contract`) and the service-version range it needs or breaks; the runner records both with a checksum, refuses an edited file, and refuses a `contract` step whose gates do not hold. The service starts when every migration it requires is applied and no applied migration breaks it, and tolerates unknown `expand` and `online` migrations, so the supported combinations are data service {N, N-1} with Harness {N, N-1} ([operations §2.3, §2.4](operations.md)). The runner is `ao-data migrate`, run by `ao deploy` per database as `agent_<id>_owner` over a direct connection, holding a transaction-level or session lock on that connection. There are no Application migrations: server-side plugins were dropped, and applications use the per-agent document store ([data-platform §7](data-platform.md)). Alembic was rejected because it brings SQLAlchemy for a forward-only workflow.

## Data service API

**TD-5: Domain operations, not generic CRUD or remote transactions.** Every atomicity requirement in the [data store requirements](../research/data-store-requirements.md) becomes one server-side operation that commits in one transaction, for example Trigger intake with dedup, work claim under an epoch, appending Session entries with spend rows and journal completions, terminal completion (Result, outbox rows and the Work item state), journal start (which creates Permits), answering a Human request (consume once, audit, resume), broker authorise and complete, and document-store writes. The set grows with the specs ([orchestration §12](orchestration-and-operators.md) lists the orchestrator and operator surface). The Harness never holds a database transaction open across the network.

**TD-6: HTTP/JSON under `/v1`, FastAPI, three listeners.** OpenAPI schema; contracts are the shared Pydantic models (TD-1). The agent, operator and internal listeners each have their own network and token audience ([data-platform §3.1](data-platform.md)).

- Writes carry an `Idempotency-Key`; the service stores the result for 24 h and replays it.
- Mutable objects use `ETag`/`If-Match`; conflicts are `412`.
- Session appends are batched.
- `GET /v1/work/stream` wakes a waiting claim in process and polls the database (every 1 s, jittered, backing off to 5 s when idle). There is no `LISTEN` or `NOTIFY`: transaction pooling breaks `LISTEN`, and one notification queue would couple 20 databases ([data-platform §1.5, T2](data-platform.md)).
- Large blobs are streamed: `PUT /v1/blobs/{sha256}` (the service verifies the hash), range reads.
- Errors use RFC 9457 problem details; `503` with `Retry-After` for `db_busy` and `checkpoint_pause`.
- `GET /v1/meta` returns the service version and API level; the API is additive within a major version.

**TD-7: The client retries.** `ao_harness.storage` retries idempotent requests with jittered backoff and the same idempotency key. A `checkpoint_pause` or planned-outage `503` is an outage pause, never a crash. A Run whose data-service calls keep failing stops with the stop reason `error` and is resumed under ADR-0007. A Run never continues while its writes are unconfirmed.

## Identity and grants

**TD-8: Runtime identity by token exchange.** The Harness presents its credential to `POST /v1/auth/token` on the agent listener and receives a 15-minute JWT carrying `sub` (agent), `cid` (credential), `gen` (generation), `inc` (Incarnation, minted by the service), `jti` and an audience per listener. The service looks up `cid` on every request, so revocation takes effect on the next request and is written to the ledger first. Credential kinds: `agent` (a per-agent secret mounted as a Docker secret, stored as a SHA-256 of 256 random bits), `service` (orchestrator, CI: scoped roles that can never approve), `relay`, and `principal` (an individual operator, never shared). Static secrets are described by the support policy in [operations §3.9](operations.md). The Kubernetes provider (a projected ServiceAccount token checked with TokenReview) comes with the Kubernetes milestone. Rotation overlaps the old and new secret.

**TD-9: Grants are deny-by-default, operator-owned, and enforced by the service.** A grant names an agent and what it may do: Memory scopes with read, write and promote rights, document-store collections, blob areas and shared scopes. Grants live in `grants.yaml`, never in `agent.yaml` ([M-1](#decisions-confirmed-by-the-maintainer)); `ao deploy` loads them into `agent_grants`, versioned. Agents are separated by database, not by row-level security (TD-11); the routing layers are in [data-platform §4.5](data-platform.md). Scope and confidentiality enforcement inside an agent stays in the query ([memory MEM-7](memory.md)).

**TD-10: Postgres roles.** `ao_admin` exists only for provisioning, held by the `ao-provision` job. Per agent: `agent_<id>_owner` (DDL, migrations only), `agent_<id>` (runtime role: data rights, no DDL, no `CREATE`) and optionally `agent_<id>_ro`. The control database has its own roles. The data service never holds `CREATEDB`, `CREATEROLE` or superuser rights. Connections use TLS (`verify-full`); Postgres and PgBouncer are reachable only on the `ao-data` network.

## Schema and storage

**TD-11: Replaced. One database per agent, no `agent_id` column.** One Postgres server holds `ao_control` and a database per agent, behind PgBouncer with an allocation, a byte quota and monitoring per agent ([data-platform §1, §2](data-platform.md), [ADR-0018](../adr/0018-one-data-platform-per-factory.md)). Row-level security between agents is dropped.

**TD-12: Session entries are range-partitioned by month.** Each entry has a typed envelope (type, version, timestamp, provenance, trust) and a `jsonb` body; unknown types are preserved (R3). Large values use `lz4` TOAST compression. Partitions older than six months are archived to object storage and become searchable after a thaw; digests stay available ([memory MEM-2.7](memory.md)). Entries are never updated; a whole Session is removed only by a deletion operation that writes an audit record. Erasure rewrites archived objects without the matched rows within `erasure_archive_sla` ([data-platform §6.1](data-platform.md)).

**TD-13: Replaced. There are no queues.** Work items, outbox rows, schedule fires and maintenance jobs are rows in the agent's own tables, claimed with `SKIP LOCKED` under claim epochs and fencing. Ownership belongs to an Incarnation, not a wall-clock lease. One Run per Session is a lock row taken in the claim transaction. Admission is by Session heads, earliest deadline and fair sharing across sources. Advisory locks, if any, are transaction-level ([execution §3, §4](execution.md), [ADR-0007](../adr/0007-at-least-once-runs-with-side-effect-journal.md)).

**TD-14: Blobs are content-addressed (SHA-256) and immutable.** On disk under `blobs/<agent>/ab/cd/<hash>`, with reference rows in the agent database and garbage collection by a maintenance job once nothing refers to them and their expiry has passed. Blobs are written before their references commit. A fleet **Checkpoint** reads each agent's blob manifest inside the bounded pause and suspends GC until the blob copy completes ([data-platform §5.2](data-platform.md)), which replaces "back up the database first, then the blobs".

**TD-15: Replaced. Memory schema.** See [memory MEM-3 to MEM-6](memory.md): scope as a column, confidentiality labels, `tsvector` with BM25 statistics maintained by the service, embeddings registered per model with a partial HNSW index per model, entity tables from Stage A, a derived-table registry for the deletion cascade, an active-Fact cap with archival. Reciprocal rank fusion with k = 60 stays.

**TD-16: Time.** All timestamps are `timestamptz` in UTC. The database's `now()` is the authority for expiries and dedup windows. Each schedule carries its own time zone for evaluating cron and daylight-saving changes; the budget day follows the agent's `timezone`.

## Model calls and memory processing

**TD-17: The platform never calls a model.** All model and embedding calls happen in the Harness, which holds the provider credentials; the data service holds no LLM keys and has no route to the internet. Recall embeds the query in the Harness. Memory maintenance (extraction, consolidation, re-embedding) runs as leased jobs in the agent's own tables, executed by a low-priority worker in the agent's Harness, using its provider key and the protected maintenance floor of its Budget.

**TD-18: Replaced.** Extraction selection is in [memory MEM-10](memory.md): one job per Run with a non-empty Run note or any `remember` call; a Run skips extraction only if it is quiet in every observed respect. This is user-visible behaviour.

**TD-19: `reflect` is a bounded internal loop until Sub-runs exist.** At most 6 model calls inside the calling Run, counted against its Budget, nested under the calling tool span. It becomes a Sub-run with the same interface when Sub-runs land (later milestone).

## Observability and testing

**TD-20: OpenTelemetry GenAI semantic conventions, three profiles.** The conventions are still in development, so attribute names are isolated in one module (`ao_harness.observability.genai`), pinned to a version (resource attribute `ao.semconv.version`) and opted in via `OTEL_SEMCONV_STABILITY_OPT_IN`. Profiles: `metadata` (default; an attribute allowlist), `reference` (adds entry references; content is fetched through the viewer or `ao inspect`), `content` (opt-in; needs a `grants.yaml` entry; outside the deletion boundary). The Harness builds its exporters itself, ignores `OTEL_EXPORTER_OTLP_*` variables, and applies the allowlist at the export boundary. Trace context propagates over HTTP (W3C `traceparent`) so one trace spans the Harness and the platform ([operations §6](operations.md)).

**TD-21: Tests.** Harness unit tests use the faux provider and an in-memory fake of the storage client, which must pass the same client-contract tests as the real client. Integration tests run the real data service against a throwaway Postgres with a real PgBouncer in transaction mode (testcontainers). The tool-runner conformance suite runs on Linux and Docker Desktop; the adapter and storage conformance suites run against every adapter. `make check` stays static; `make test` runs the suites and needs Docker.

## Decisions added in the integration pass

**TD-22: The `CONNECT` request line is cleartext on the isolated broker network.** "TLS on every connection" has one accepted exception: a client that cannot speak TLS to an HTTPS proxy sends `CONNECT host:443` in cleartext to the broker on its isolated internal network. The payload inside the tunnel is TLS to the origin, end to end. Reverse endpoints on the broker use TLS ([trust §5.2, §13 item 2](trust-and-egress.md)).

**TD-23: The default Harness provider route is `broker_tunnel`.** The Harness reaches model providers, the embedding endpoint and the collector through the broker's tunnel listener, restricted to the agent's provider hosts. The profile `direct` is an explicit, logged deployment choice with a startup warning ([trust §5.11](trust-and-egress.md)).

**TD-24: Pooled-connection rules.** The data service uses only transaction-scoped constructs through PgBouncer: no `SET`, `LISTEN`, SQL `PREPARE`, `WITH HOLD` or session advisory locks; protocol-level prepared statements with `max_prepared_statements`; `SET LOCAL` only inside a transaction. A lint and test P4 enforce it ([data-platform §1.5](data-platform.md)).

**TD-25: BM25 keyword search is computed in SQL.** No extension: none fits CloudNativePG's supported set with an acceptable licence. The service maintains corpus statistics, global across partitions ([memory MEM-2](memory.md), [ADR-0012](../adr/0012-data-engine-postgres-pgvector.md)).

## Decisions confirmed by the maintainer

These affect what a user, developer or operator sees. Each was proposed and then confirmed.

- **M-1: Operator-owned files the agent cannot write.** Grants live in `grants.yaml`, egress allowlists and credential records in `egress.yaml`, tool declarations in `tool-declarations.yaml`, provider limits in `providers.yaml`, prices in `prices.yaml`; all are mounted into the platform, never `agent.yaml`. With no grant entry, an agent can reach only its own Sessions, its own Memory scopes and its own database.
- **M-2: Humans can edit Memory** through the operator API and the `ao memory` CLI (`list`, `show`, `edit`, `promote`, `forget`). A human edit has operator trust and overrides what the agent learned; the agent's version is kept as superseded.
- **M-3: The agent may propose skills but not install them.** A proposed skill, or a change to one, is held until an operator approves it through a Human request.
- **M-4: Memory writes are their own Effect class, `memory`,** never asked about by default. External-derived Memory is labelled and quoted as data, and reading it marks the Run's Exposure ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).
- **M-5: Deleted data stays in backups until they expire,** 30 days by default, and the docs say so. Deletion takes effect at once in the live system; the ledger replays erasures after any restore or import.
- **M-6: Backups are consistent through Checkpoints.** The unit of backup is the whole cluster; a Checkpoint aligns the WAL restore point, workspace snapshots and blob manifests inside a bounded pause. Restores go to a Checkpoint or a point in time, and every Work item unfinished at the restore point is blocked for operator review. This replaces "back up the Data layer first, then the workspace".
- **M-7: Visible deployment changes are accepted:**
  - A platform (`data-service`, `ingress-gateway`, `delivery-worker`, broker, PgBouncer, Postgres) runs once per factory; an agent's compose file holds its Harness and tool-runner slots and attaches to the platform's networks. An agent cannot run without the platform.
  - Tools run in slot containers on every host; there is no local mode.
  - GenAI telemetry attribute names may change when the semantic conventions are upgraded.
  - `reflect` arrives with Memory Stage D as a capped loop, becoming a Sub-run later with the same interface.
  - A Run whose data-service writes keep failing stops and resumes later, instead of continuing with unconfirmed writes.
  - There is no daily Budget unless `agent.yaml` sets one.
  - A credentialed action asks for approval unless the operator's destination entry lists it in `auto_effects`, whether or not the Run has seen external content; approving offers "allow once" (the default) or "always allow" (never for classes in `egress.always_allow_forbidden`, default `[destructive]`; a relay can only allow once).
