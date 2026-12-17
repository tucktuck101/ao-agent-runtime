# Technical decisions

An index of the implementation-level decisions, numbered `TD-n` so code and reviews can refer to them. Each entry says whether it still holds, was amended, or was replaced, and where the detail lives. The six specs own the detail: [execution](execution.md), [memory](memory.md), [operations](operations.md), [data-platform](data-platform.md), [trust-and-egress](trust-and-egress.md), [orchestration-and-operators](orchestration-and-operators.md). Terms are defined in [GLOSSARY.md](../../GLOSSARY.md).

A decision that turns out to be hard to reverse is promoted to an ADR. Decisions that change visible behaviour are listed in [Decisions confirmed by the maintainer](#decisions-confirmed-by-the-maintainer); their rationale and the review history are in the [rebuttal ledger](../reviews/rebuttal-ledger.md).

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
| 12 | Amended | Session tables | below |
| 13 | **Replaced** | Queues | [execution §3, §4](execution.md), [data-platform §3.5](data-platform.md) |
| 14 | Amended | Blobs | below |
| 15 | **Replaced** | Memory schema | [memory MEM-2 to MEM-6](memory.md) |
| 16 | Amended | Time | below |
| 17 | Amended | No model calls in the platform | below |
| 18 | **Replaced** | Extraction selection | [memory MEM-10](memory.md) |
| 19 | Amended | `reflect` | below |
| 20 | Amended | OpenTelemetry | below |
| 21 | Amended | Tests | below |
| 22 | **Removed** | Cleartext `CONNECT` leg | [data-platform §4.7](data-platform.md) |
| 23 | New | Default Harness provider route | below |
| 24 | Amended | Bounded pools, no external pooler | below |
| 25 | Amended | Keyword search with `pg_textsearch` | below |

## Packaging and code layout

**TD-1: Three import packages, one distribution, several images.** `src/pukumahi.harness/` is the agent Harness. `src/pukumahi.data/` is the Data layer: the data service plus the broker (credential broker, egress proxy and delivery module), each its own subpackage. `src/pukumahi.runner/` is the tool-runner supervisor. All ship in the one `pukumahi` distribution (`uv_build` accepts several modules); server-only dependencies sit behind a `data` extra. Images: `agent` (Harness), `tool-runner` (supervisor and toolchain, no `pukumahi.harness` code), `data-service`, `broker`. The broker holds no database credentials and never imports the database access code. The Harness never imports `pukumahi.data`; it reaches the platform only through the HTTP client in `pukumahi.harness.storage`. Contract types live in `pukumahi.harness.storage.contracts` and are imported by `pukumahi.data`, never the other way round. The sink decision function and the canonical-operation derivation are shared pure modules in the contracts package with golden tests, so the data service and the broker compute the same result ([trust §2.5](trust-and-egress.md)).

**TD-2: The Postgres major version is chosen on its merits, then pinned.** pgmq no longer constrains it. pgvector 1.0.0 is available for PostgreSQL 18 and 19 on CloudNativePG; the spec statements were verified against the 18 documentation and are unverified for 19 ([operations §2.9](operations.md)). The platform spike (M0.5) picks the major version, checking pgvector and `pg_textsearch` availability; moving to a new major version is a deliberate platform event for all agents at once.

**TD-3: Database access uses `psycopg` 3 (async) with `psycopg_pool`, and no ORM.** Queries are typed functions returning Pydantic models. The data service holds one bounded pool per agent database and obeys TD-24; the migration runner uses its own direct connection.

**TD-4: An in-house migration runner.** Plain SQL files (`NNNN_name.sql`), forward-only, each in its own transaction unless the header says otherwise. The runner records a checksum per file and refuses an edited file. Schema changes are expand-only and the API is additive until the first contract migration is needed ([operations §2](operations.md)). The runner is `pukumahi-data migrate`, run by `pukumahi deploy` per database as `agent_<id>_owner` over a direct connection, holding a lock on that connection. There are no Application migrations: server-side plugins were dropped, and a document store for applications is Later ([data-platform §7](data-platform.md)). Alembic was rejected because it brings SQLAlchemy for a forward-only workflow.

## Data service API

**TD-5: Domain operations, not generic CRUD or remote transactions.** Every atomicity requirement in the [data store requirements](../research/data-store-requirements.md) becomes one server-side operation that commits in one transaction, for example Trigger intake with correlation binding, work claim under an epoch, appending Session entries with spend rows and journal completions, terminal completion (Result, outbox rows and the Work item state), journal start (which creates Permits), answering a Human request (consume once, audit, resume), broker authorise and complete. The set grows with the specs ([orchestration §12](orchestration-and-operators.md) lists the orchestrator and operator surface). The Harness never holds a database transaction open across the network. The seams are the HTTP client (`pukumahi.harness.storage`, the data-service API), the retrieval seam, and `BlobStore` (filesystem or S3-compatible); there are no other registered ports.

**TD-6: HTTP/JSON under `/v1`, FastAPI, four listeners.** OpenAPI schema; contracts are the shared Pydantic models (TD-1). The agent, intake, operator and internal listeners each have their own network and token audience ([data-platform §3.1](data-platform.md)).

- Writes carry an `Idempotency-Key`; the service stores the result for 24 h and replays it. Trigger submission is outside this store: the permanent correlation binding is its idempotency (a repeat returns the same Result, a different fingerprint gets `409`).
- Mutable objects use `ETag`/`If-Match`; conflicts are `412`.
- Session appends are batched.
- `GET /v1/work/stream` wakes a waiting claim in process and polls the database (every 1 s, jittered, backing off to 5 s when idle). There is no `LISTEN` or `NOTIFY`: one notification queue would couple 20 databases, and the lint of TD-24 keeps a pooler possible ([data-platform §1.5](data-platform.md)).
- Large blobs are streamed: `PUT /v1/blobs/{sha256}` (the service verifies the hash), range reads.
- Errors use RFC 9457 problem details; `503` with `Retry-After` for `db_busy` and `recovery_mode`.
- `GET /v1/meta` returns the service version and API level; the API is additive within a major version.

**TD-7: The client retries.** `pukumahi.harness.storage` retries idempotent requests with jittered backoff and the same idempotency key. A planned-outage `503` is an outage pause, never a crash. A Run whose data-service calls keep failing stops with the stop reason `data_unavailable` and is resumed under ADR-0007. A Run never continues while its writes are unconfirmed.

## Identity and grants

**TD-8: Runtime identity by token exchange.** The Harness presents its credential to `POST /v1/auth/token` on the agent listener and receives a 15-minute JWT carrying `sub` (agent), `cid` (credential), `gen` (generation), `rg` (the agent's revocation generation), `inc` (Incarnation, minted by the service), `jti`, `exp` and an audience per listener. The service looks up `cid` on every request, so revocation takes effect on the next request. Credential rows belong to a stable service principal per agent; rotation issues a new credential for the same principal, and correlations and result reads are owned by the principal, with the issuing credential kept for audit. The credential kinds (`runtime`, `service`, `internal`; operators hold no stored credential, only 15-minute tokens), their listeners and what each can never do are defined once, in [data-platform §3.1](data-platform.md). A `runtime` secret is mounted as a Docker secret and stored as a SHA-256 of 256 random bits. An operator authenticates with an Ed25519 key pair: the CLI sends one signed login assertion (platform ID, listener, key ID, issue time and nonce; accepted within ±60 seconds, no challenge round trip, no database row) and receives a 15-minute `operator` token carrying `sub`, `aud`, `jti`, `exp` and the key ID `kid`; every request checks that the key is still registered and the principal enabled ([orchestration §8](orchestration-and-operators.md)). Static secrets are described by the support policy in [operations §3](operations.md). The Kubernetes provider (a projected ServiceAccount token checked with TokenReview) comes with the Kubernetes milestone. Rotation overlaps the old and new secret.

**TD-9: Grants are deny-by-default, operator-owned, and enforced by the service.** A grant names an agent and what it may do: Memory scopes with read and write rights, and the service credentials and callbacks bound to it. Grants live in `grants.yaml`, never in `agent.yaml` ([M-1](#decisions-confirmed-by-the-maintainer)); `pukumahi deploy` loads them into `agent_grants`, versioned. Agents are separated by database, not by row-level security (TD-11); the routing layers are in [data-platform §4.5](data-platform.md). Scope enforcement inside an agent stays in the query ([memory MEM-7](memory.md)).

**TD-10: Postgres roles.** `pukumahi_admin` exists only for provisioning, held by the `pukumahi-provision` job. Per agent: `agent_<id>_owner` (DDL, migrations only), `agent_<id>` (runtime role: data rights, no DDL, no `CREATE`) and optionally `agent_<id>_ro`. The control database has its own roles. The data service never holds `CREATEDB`, `CREATEROLE` or superuser rights. Postgres is reachable only on the `pukumahi-data` network; TLS (`verify-full`) is required once Postgres is remote or on Kubernetes ([data-platform §4.7](data-platform.md)).

## Schema and storage

**TD-11: Replaced. One database per agent, no `agent_id` column.** One Postgres server holds `pukumahi_control` and a database per agent, with a pool allocation, a byte quota and monitoring per agent ([data-platform §1, §2](data-platform.md), [ADR-0018](../adr/0018-one-data-platform-per-factory.md)). Row-level security between agents is dropped.

**TD-12: Session entries live in unpartitioned tables in v1.** Each entry has a typed envelope (type, version, timestamp, provenance, trust) and a `jsonb` body; unknown types are preserved (R3). Large values use `lz4` TOAST compression. Entries are never updated, with one audited exception: an operator redaction replaces or removes one entry to honour an erasure ([memory MEM-9](memory.md)). A whole Session is removed only by a deletion operation that writes an audit record. Session text stays hot; partitioning and archival are Later.

**TD-13: Replaced. There are no queues.** Work items, outbox rows, schedule fires and maintenance jobs are rows in the agent's own tables, claimed with `SKIP LOCKED` under claim epochs and fencing. Ownership belongs to an Incarnation, not a wall-clock lease. One Run per Session is a lock row taken in the claim transaction. Admission is by Session heads, priority class and arrival order, with per-source caps. Advisory locks, if any, are transaction-level ([execution §3, §4](execution.md), [ADR-0007](../adr/0007-at-least-once-runs-with-side-effect-journal.md)).

**TD-14: Blobs are content-addressed (SHA-256) and immutable.** On disk under `blobs/<agent>/ab/cd/<hash>`, with reference rows in the agent database and garbage collection by a maintenance job once nothing refers to them and their expiry has passed. Blobs are written before their references commit. Each new blob is copied to the backup target continuously ([data-platform §5.2](data-platform.md)).

**TD-15: Replaced. Memory schema.** See [memory MEM-2 to MEM-6](memory.md): scope as a column, one `pg_textsearch` corpus per logical index, one embedding model per agent in a typed vector column with one HNSW index (changing the model is a re-embedding backfill), entity tables from Stage A, a derived-table registry for the deletion cascade, an active-Fact cap enforced by retirement. Reciprocal rank fusion with k = 60 stays.

**TD-16: Time.** All timestamps are `timestamptz` in UTC. The database's `now()` is the authority for expiries and idempotency windows. Each schedule carries its own time zone for evaluating cron and daylight-saving changes.

## Model calls and memory processing

**TD-17: The platform never calls a model.** All model and embedding calls happen in the Harness, which holds its own per-agent provider key and its data-service token; the data service holds no LLM keys and has no route to the internet. Recall embeds the query in the Harness. Memory maintenance (extraction, re-embedding) runs as jobs in the agent's own tables, owned by the Incarnation that claimed them, executed by a low-priority worker in the agent's Harness, with cost gates expressed per Run ([memory MEM-1.2](memory.md)).

**TD-18: Replaced.** Extraction selection is in [memory MEM-10](memory.md): one job per Run with a non-empty Run note or any `remember` call; a Run skips extraction only if it is quiet in every observed respect. This is user-visible behaviour.

**TD-19: `reflect` is Later, with Memory Stage D, and is a bounded internal loop until Sub-runs exist.** When it lands it makes at most 6 model calls inside the calling Run, counted against its Budget, nested under the calling tool span. It becomes a Sub-run with the same interface when Sub-runs land.

## Observability and testing

**TD-20: OpenTelemetry GenAI semantic conventions, one profile.** The conventions are still in development, so attribute names are isolated in one module (`pukumahi.harness.observability.genai`), pinned to a version (resource attribute `pukumahi.semconv.version`) and opted in via `OTEL_SEMCONV_STABILITY_OPT_IN`. There is no profile setting: every span carries its opaque entry and journal references for `pukumahi inspect`, and content never leaves through telemetry (an attribute allowlist). The Harness builds its exporters itself, ignores `OTEL_EXPORTER_OTLP_*` variables, and applies the allowlist at the export boundary. Trace context propagates over HTTP (W3C `traceparent`) so one trace spans the Harness and the platform ([operations §6](operations.md)).

**TD-21: Tests.** Harness unit tests use the faux provider and recorded HTTP fixtures of the data service; a verification suite replays the fixtures against the real data service so they cannot drift. There is no in-memory storage fake. Integration tests run the real data service against a throwaway Postgres (testcontainers). `make check` is static: lint and typecheck. `make test` needs Docker and runs the suites, including the tool-runner conformance suite (Linux and Docker Desktop), the adapter conformance suite, the fixture verification and the wheel build.

## Decisions added in the integration pass

**TD-22: Removed.** There is no internal PKI or TLS on single-host Compose, so a cleartext `CONNECT` request line is not an exception to anything ([data-platform §4.7](data-platform.md)).

**TD-23: The default Harness provider route is `broker_tunnel`.** The Harness reaches model providers, the embedding endpoint and the collector through the broker's tunnel listener, restricted to the agent's provider hosts. The profile `direct` is an explicit, logged deployment choice with a startup warning ([trust §5.11](trust-and-egress.md)).

**TD-24: Bounded pools, no external pooler.** The data service holds a bounded psycopg pool per agent database (`max_size` = the agent's allocation) and a small one for `pukumahi_control`; Postgres `CONNECTION LIMIT` per database and role is the backstop. Service code uses only transaction-scoped constructs (no `SET`, `LISTEN`, SQL `PREPARE`, `WITH HOLD` or session advisory locks; `SET LOCAL` only inside a transaction), enforced by a CI lint, so adding a pooler later is configuration ([data-platform §1.5](data-platform.md)).

**TD-25: Keyword search uses `pg_textsearch`.** Stage A's lexical channel uses the `pg_textsearch` BM25 extension from a pinned Postgres image (Docker: our image; Kubernetes: the CloudNativePG image-volume extension), one derived corpus per logical index ([memory MEM-2](memory.md), [ADR-0012](../adr/0012-data-engine-postgres-pgvector.md)). The M0.5 search spike measures filtered-query latency and deletion behaviour on the replay set. **Fallback:** if the spike fails, Postgres built-in full-text ranking runs behind the same seam.

## Decisions confirmed by the maintainer

These affect what a user, developer or operator sees. Each was proposed and then confirmed.

- **M-1: Operator-owned files the agent cannot write.** Grants live in `grants.yaml`, egress allowlists and effect credential records in `egress.yaml`, tool declarations in `tool-declarations.yaml`, prices in `prices.yaml`; all are mounted into the platform, never `agent.yaml`. With no grant entry, an agent can reach only its own Sessions, its own Memory scopes and its own database.
- **M-2: Humans can edit Memory** through the operator API and the `pukumahi memory` CLI (`add`, `edit`, `forget`, and the `review` queue for promotion). A human edit has operator trust and overrides what the agent learned; the agent's version is kept as superseded.
- **M-3: The agent may propose skills but not install them.** A proposed skill, or a change to one, is held until an operator approves it through a Human request.
- **M-4: Memory writes are their own Effect class, `memory`,** never asked about by default. Everything a Run writes to Memory is `external`, labelled and quoted as data; there is no per-Run exposure level, and `operator` items come only from the operator surface such as `pukumahi memory add` ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).
- **M-5: Deleted data stays in backups until they expire,** 30 days by default, and the docs say so. Confirmed deletion takes effect at once in the live system; the ledger (M5) re-applies erasures and security records after any restore or import.
- **M-6: Backups never pause anything.** Postgres base backups plus a continuous WAL archive give point-in-time restore (RPO about 2 minutes), and blobs are copied continuously. After a restore the agent is in Recovery mode: every item that had started is blocked for operator review (queued items stay queued), open questions are held, every open or answered approval is invalidated, and persistent areas are wiped and re-created. Blobs written in the last copy interval may be missing; the restore reports them.
- **M-7: Visible deployment changes are accepted:**
  - A platform (`data-service`, broker with its delivery module, Postgres) runs once per factory; an agent's compose file holds its Harness and tool-runner slots and attaches to the platform's networks. An agent cannot run without the platform. There is no PgBouncer and no public ingress.
  - Triggers come only from the orchestrator (which handles Slack, GitHub and email) and from `pukumahi run`; there are no built-in inbound adapters.
  - Tools run in slot containers on every host; there is no local mode.
  - Each persistent workspace area is a private copy per slot; scratch is deleted when the Run ends.
  - Operators have three fixed roles: `viewer`, `approver`, `admin`. They authenticate with an Ed25519 key pair (`pukumahi keygen`; an `admin` registers the public key with `pukumahi operator add`; the CLI sends one signed login assertion for each 15-minute token); removing the key takes effect at once, because every request checks the token's key ID, and a lost key is replaced by an `admin` registering a new one. SSO is Later.
  - Each agent uses its own provider key with provider-side limits; there is no shared rate limiter.
  - GenAI telemetry attribute names may change when the semantic conventions are upgraded.
  - `reflect` is Later, with Memory Stage D; it will arrive as a capped loop, becoming a Sub-run later with the same interface.
  - A Run whose data-service writes keep failing stops (`data_unavailable`) and resumes later, instead of continuing with unconfirmed writes.
  - There is no daily Budget in v1; each model call is charged when it settles and the per-Run cap stops the Run, overshooting by at most one call.
  - A credentialed action asks for approval unless the operator's destination entry lists it in `auto_effects`, whether or not the Run has seen external content; approving offers "allow once" (the default) or, for an `admin`, `always_allow`. Destructive effects, skill installs and Objective approvals always ask and never offer `always_allow`.
  - Approvers answer with `pukumahi approve` and `pukumahi answer`; there is no HTML viewer. There is no Slack Relay in v1; the orchestrator receives a `human_request.opened` event and may post a notice with the request ID, the `pukumahi approve` / `pukumahi answer` command and the inspect reference (`pukumahi inspect`, M7).
  - One agent's Result reaches the next as ordinary external content; there are no Results by reference, and orchestrator credentials have a fixed `external` ceiling.
  - Memory ships Stages A and B; Stages C and D are Later.
  - There are no runtime follow-ups and no schedule tools in v1: schedules come only from `agent.yaml` and, as the one exception, from the review schedule of an approved Objective (M8).
  - `pukumahi deploy` is run by an `admin` principal with their key; unattended CI deploy is Later.
  - n8n is the tested orchestrator; Kestra is documented as a polling router and is untested in v1.
  - People are notified by the orchestrator from the Results and events it receives; there is no direct human delivery, and Extensions register no outbound delivery formats.
  - The orchestrator fetches artefacts with `GET /v1/artefacts/{id}` under its bearer token and grant; there are no signed links.
  - The result-cursor generation is an opaque token minted on restore and import; an upgrade does not rewind data.
  - Trust levels are `operator` and `external`; answers given with `pukumahi answer` are `operator`.
  - A blocked item is its own operator review, resolved with `pukumahi work` and `pukumahi recovery review`; only an operator or an erasure hold (which ends it `failed/erased`, or `cancelled/erased` for an item with no correlation ID) ends it. Human requests are only `approval` and `question`.
  - An area copy over its quota is reset; there is no block mode.
  - There is no per-Run exposure level: everything a Run writes is `external`; a Run can `forget` or supersede only `external` items; approvals still ask per `auto_effects`.
  - Import restores the same agent on the same platform only, into a new database the agent switches to at success (a failed import drops it and leaves the agent on the old one); there is no `pukumahi import --as` and no cross-platform bundle.
  - There is no HTML viewer in v1: `pukumahi inspect` over the audited operator API, with inspect references on spans and `human_request.opened`. A web viewer with the approval page is Later.
  - The per-agent document store is Later.
  - Questions have no addressees: any `approver` or `admin` answers, and one cap bounds the open questions per agent.
  - A Trigger declares no trust: the credential's ceiling is the stamp.
  - Every Trigger carries a correlation ID (`pukumahi run` mints one): there are no dedup keys and no coalescing, and a known correlation ID with a different fingerprint gets `409`. Trigger submission is outside the generic `Idempotency-Key` store. Steering a running Work item is Later.
  - Erasure is a reviewed loop: each pass scans all retained content of every registered agent (held or not; the scan is read-only), an operator reviews the hits, and only agents with confirmed hits are held while their confirmed content is revoked and purged. Every erasure kind holds the agent and cancels its Runs, and an `erased` item may be retried at once unless its Result carries `input_erased`. It finishes when a review closes with no confirmed hit, every area copy on every agent has been reset and every Run that was non-terminal when the area-reset tasks were created has ended.
  - Session tables are unpartitioned in v1; request manifests list every reference of an attempt; a late model response is discarded; attempts are kept with their Session; the `tablespace-quota` profile is Later.
