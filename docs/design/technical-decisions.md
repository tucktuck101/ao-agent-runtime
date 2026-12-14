# Technical decisions

These are implementation-level decisions that settle the questions left open by the ADRs and research reports. They change nothing a user or developer sees beyond what the ADRs already say; decisions that do change visible behaviour are listed in [Decisions needing the maintainer](#decisions-needing-the-maintainer). Terms are defined in [GLOSSARY.md](../../GLOSSARY.md).

Each decision is numbered `TD-n` so code and reviews can refer to it. A decision that turns out to be hard to reverse is promoted to an ADR.

## Packaging and code layout

**TD-1: Two import packages, one distribution, two images.** `src/ao_harness/` is the agent Harness. `src/ao_data/` is the data engine and data service. Both ship in the one `ao-agent-runtime` distribution (`uv_build` accepts several modules). Server-only dependencies sit behind a `data` extra (`ao-agent-runtime[data]`). The repo builds two images, `agent` and `data-service`. The Harness never imports `ao_data`; it reaches the data layer only through the HTTP client in `ao_harness.storage`. Contract types (request and response models) live in `ao_harness.storage.contracts` and are imported by `ao_data`, never the other way round.

**TD-2: Postgres 18, pinned.** pgmq supports Postgres 15–18, and CloudNativePG's pgvector extension image is published for 18 but lags 19. Moving to a new major version is a deliberate change.

**TD-3: Database access uses `psycopg` 3 (async) with `psycopg_pool`, and no ORM.** Queries are typed functions returning Pydantic models. pgmq is used by calling its SQL functions directly (`pgmq.send`, `pgmq.read`, `pgmq.set_vt`, `pgmq.archive`), so `pgmq-py` is not a dependency.

**TD-4: An in-house migration runner.** Plain SQL files (`NNNN_name.sql`) are applied forward-only, each in its own transaction. The runner takes a Postgres advisory lock so concurrent starters wait, and records a checksum per file so an edited migration is refused. It runs as `ao-data migrate`: a Kubernetes Job, or an init step in compose. The data service refuses to start against a schema newer or older than it expects. Application migrations live in `agent/migrations/`, apply to their own schema (`app_<name>`), and run after the engine's. The pgmq SQL install is vendored as an engine migration at a pinned version, with its licence (PostgreSQL licence) in `THIRD_PARTY_NOTICES.md`. Alembic was rejected because it brings SQLAlchemy for a forward-only workflow.

## Data service API

**TD-5: Domain operations, not generic CRUD or remote transactions.** Every atomicity requirement in the data store requirements becomes one server-side operation that commits in a single transaction. Examples:

- `POST /v1/triggers` (dedup check plus enqueue)
- `POST /v1/work/claim`
- `POST /v1/runs/{id}/entries` (append Session entries, plus spend rows, journal completions and blob references)
- `POST /v1/runs/{id}/complete` (Outcome plus outbox delivery records plus archiving the Work item message)
- `POST /v1/journal/{key}/start`
- `POST /v1/human-requests/{id}/answer` (consume exactly once, audit, enqueue the resuming Work item)
- `POST /v1/memory/facts`
- `POST /v1/deletions`

The Harness never holds a database transaction open across the network.

**TD-6: HTTP/JSON under `/v1`, built with FastAPI.** It has an OpenAPI schema, and the contracts are the shared Pydantic models from TD-1.

- Writes carry an `Idempotency-Key`; the service stores the result for 24 h and replays it for a retried request.
- Mutable objects (Objectives, Observations) use `ETag`/`If-Match` for versioned updates.
- Session appends are batched.
- `GET /v1/work/stream` long-polls the queue (default 20 s), using `LISTEN/NOTIFY` on the server.
- Large blobs are streamed: uploaded with `PUT /v1/blobs/{sha256}` (the service verifies the hash), downloaded by range.
- Errors use RFC 9457 problem details.

**TD-7: The client retries.** `ao_harness.storage` retries idempotent requests with jittered backoff and the same idempotency key. A Run whose data-service calls keep failing stops with the stop reason `error` and is resumed under ADR-0007. A Run never continues while its writes are unconfirmed.

## Identity and grants

**TD-8: Runtime identity by token exchange.** Each runtime environment presents a bootstrap credential to `POST /v1/auth/token` and receives a short-lived access token (a JWT, 15 minutes, signed by the data service with a rotating key, audience `ao-data`). It refreshes before expiry. Bootstrap credentials are pluggable identity providers:

- `static`: a per-agent secret mounted as a Docker secret, stored hashed by the data service. This is the default in compose.
- `kubernetes`: a projected ServiceAccount token checked with TokenReview.
- SPIFFE/mTLS later, as another provider.

Rotating a static secret means adding the new one, letting it overlap with the old, then removing the old.

**TD-9: Grants are deny-by-default, operator-owned, and enforced twice.** A grant names an agent identity and lists what it may do: its own Sessions and Work items; Memory scopes with read, write and promote rights; blob areas; queues and topics; and shared scopes. The data service enforces grants on every operation. As a second layer, every table carries `agent_id`, and Postgres row-level security filters on a per-transaction setting (`SET LOCAL ao.agent_id`) applied by the service. A service bug therefore cannot leak another agent's rows. Where grants are configured is a visible choice; see [M-1](#decisions-needing-the-maintainer).

**TD-10: Postgres roles.** `ao_owner` owns the schema and is used only by migrations. `ao_service` has data-level rights with row-level security enforced; it is not the owner and does not bypass it. `ao_readonly` is for operator tooling. Connections require TLS (`sslmode=verify-full` in Kubernetes). In compose, Postgres is reachable only on the `data` network.

## Schema and storage

**TD-11: Multi-agent tenancy uses an `agent_id` column on every table, not a schema per agent.** One schema scales to a fleet without per-agent migrations. Row-level security (TD-9) gives the isolation.

**TD-12: Session entries are range-partitioned by month.** Each entry has a typed envelope (type, version, timestamp) and a `jsonb` body; unknown types are preserved (R3). Large values use `lz4` TOAST compression. Old partitions can later be detached and archived to object storage (R21) without rewriting live tables. Entries are never updated (the service role has no `UPDATE` on the table); a whole Session is removed only by a deletion operation, which writes an audit record.

**TD-13: Queues are a fixed set of pgmq queues:** `triggers`, `work_high`, `work_normal`, `work_low`, `deliveries`, `maintenance`, plus an `events` topic for later messages between agents.

- **Priority:** strict, with aging. A low-priority message older than a configurable age (default 10 minutes) is claimed as if it were one level higher, so it cannot starve.
- **Leases:** the lease is pgmq's visibility timeout (default 5 minutes). A running Run heartbeats with `set_vt` every minute, and a lost heartbeat means another worker can take the Work item over (ADR-0015 (replacing ADR-0009)).
- **One Run per Session:** enforced by a `session_locks` row taken in the claim transaction. pgmq FIFO groups are not used for this, because they apply within one queue and our Work items span three priority queues.
- **Dedup keys:** in `trigger_keys`, with an expiry. A periodic job archives processed messages.

**TD-14: Blobs are content-addressed (SHA-256) and immutable.** On disk they sit under `blobs/ab/cd/<hash>`, with reference rows in Postgres and garbage collection by a maintenance job once nothing refers to them and their expiry has passed. Because blobs are immutable and always written before their references commit, a backup that copies the database first and the blobs second is always consistent (R20).

**TD-15: Memory schema.**

- **Facts and Observations:** tables with generated `tsvector` columns (text-search configuration `simple` by default, configurable per agent) plus `pg_trgm` indexes for fuzzy names.
- **Embeddings:** one table with an untyped `vector` column and an `embedding_models` registry. For each registered model, a partial HNSW expression index (`(embedding::vector(N)) WHERE model_id = …`). Changing the embedding model triggers re-embedding by maintenance jobs; both models' vectors are kept until the switch completes.
- **Graph:** `entities`, `entity_aliases` and `fact_entities` link tables, traversed with recursive queries limited to depth 2.
- **Time:** `valid_from` and `valid_to` (when true) and `learned_at` (when learned), indexed for range queries.
- **Ranking:** results are fused with reciprocal rank fusion (k = 60) in SQL, then packed to the token budget in the service.
- **Index partitioning:** every index is partitioned by `agent_id` and filtered by scope before ranking, so one large agent cannot slow another. This is the lesson from Hindsight's measured single-bank limits.

**TD-16: Time.** All timestamps are `timestamptz` in UTC. The database's `now()` is the authority for leases, expiries and dedup windows, so clock skew between runtimes does not matter.

## Model calls and memory processing

**TD-17: The data service never calls a model.** All model and embedding calls happen in the Harness, which holds the provider credentials. The data layer holds no LLM keys.

- Recall: the Harness embeds the query and sends the vector with the query text.
- Memory maintenance (extraction, Observation consolidation, re-embedding) runs as jobs on the `maintenance` queue, claimed by Harness processes that have a grant for the scope. By default each agent maintains its own Memory, using its own provider keys and Budget, in a low-priority worker inside the agent process.

**TD-18: Extraction selection.** Each Run's Run note and `remember` calls produce one extraction job. A Run whose Outcome is `nothing_to_report` and that made no `remember` calls produces no job. The full Session is read again only for Runs marked significant: a failed Outcome, a Human request, Objective progress, or a flag set by the agent. Extraction uses the configured `memory.model`, falling back to the main model.

**TD-19: `reflect` is a bounded internal loop until Sub-runs exist.** In M5 it is a capped loop (at most 6 model calls) inside the calling Run, counted against that Run's Budget, and its trace nests under the calling tool span. When Sub-runs land in M7, it becomes a Sub-run with the same interface.

## Observability and testing

**TD-20: OpenTelemetry GenAI semantic conventions.** These conventions are still marked as in development, so the attribute names are isolated in one module (`ao_harness.observability.genai`), pinned to a semantic-conventions version, and opted in via `OTEL_SEMCONV_STABILITY_OPT_IN`. Message content is emitted as the conventions' content events when `telemetry.capture_content` is on. The data service is instrumented too, with trace context propagated over HTTP (W3C `traceparent`), so one trace spans the runtime and the data layer.

**TD-21: Tests.** Harness unit tests use the faux provider and an in-memory fake of the storage client, which must pass the same client-contract tests as the real client. Integration tests run the real data service against a throwaway Postgres (testcontainers). The adapter conformance suite (R24) runs against every adapter. `make check` stays static (lint and type checks); `make test` runs the suites and needs Docker.

## Decisions confirmed by the maintainer

These affect what a user, developer or operator sees. Each was proposed and then confirmed.

- **M-1: Grants live in an operator-owned `grants.yaml`** mounted into the data service, never in `agent.yaml`, so an agent cannot grant itself access. With no entry, an agent can reach only its own Sessions, its own Memory scopes and its own queues.
- **M-2: Humans can edit Memory** through the data service API and the `ao memory` CLI (`list`, `show`, `edit`, `promote`, `forget`). A human edit has operator trust and overrides what the agent learned; the agent's version is kept as superseded, so the change stays visible.
- **M-3: The agent may propose skills but not install them.** A skill proposed from experience, or a change to an existing skill, is held until an operator approves it through a Human request.
- **M-4: Memory writes are their own Effect class, `memory`**, never asked about by default. An operator can turn approval on for it; ADR-0010's quarantine already covers external input.
- **M-5: Deleted data stays in backups until they expire**, 30 days by default, and the docs say so. Deletion takes effect immediately in the live system; backups are not rewritten.
- **M-6: Backups and restores of the workspace and the Data layer are ordered, not simultaneous.** Back up the Data layer first, then the workspace. On restore the agent reconciles using the tool-call journal: anything it cannot confirm is marked unknown and checked before it is retried. This replaces the earlier "snapshot at the same moment" requirement, which separate containers cannot meet.
- **M-7: Visible deployment changes are accepted:**
  - `docker compose up` starts three services (`agent`, `data-service`, `postgres`), and an agent cannot run without the Data layer.
  - Postgres stays on 18 until CloudNativePG publishes pgvector for 19.
  - GenAI telemetry attribute names may change when the semantic conventions are upgraded.
  - `reflect` arrives in M5 as a capped loop, becoming a Sub-run in M7 with the same interface.
  - A Run whose data-service writes keep failing stops and resumes later, instead of continuing with unconfirmed writes.
