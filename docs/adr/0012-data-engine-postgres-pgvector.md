# Data engine: PostgreSQL with pgvector and pg_textsearch, behind three seams

All durable state lives in one engine designed to grow with the project: Docker now, Kubernetes with CloudNativePG later, possibly Kata microVMs for agents. The engine is PostgreSQL with pgvector and the `pg_textsearch` BM25 extension, plus `pg_trgm`, which ships with Postgres, from a pinned Postgres image (our image on Docker, a CloudNativePG image-volume extension on Kubernetes). It covers Sessions, the Work-item queue, the journal, audit and Memory (keyword search, vector search, graph traversal through recursive queries, time ranges). Keyword search is one derived `pg_textsearch` corpus per logical index; an M0.5 spike measures its filtered-query latency and deletion behaviour on the replay set, and if it fails the keyword channel uses Postgres built-in full-text ranking behind the same seam (TD-25). Blobs live in a content-addressed store: a directory now, S3-compatible object storage later. There is no message-queue product: Work items, maintenance jobs and deliveries are rows in our own tables, claimed with `SKIP LOCKED` in the same transaction as the state they belong to. The pgmq extension the first version of this ADR chose is removed. One Postgres server holds a database per agent (ADR-0018).

The engine has three seams and no others: the HTTP client seam (the data-service API), the retrieval seam, and `BlobStore` (filesystem or S3). Everything else is plain code over Postgres, tested against real Postgres. Migrations are engine-owned and expand-only: schema changes are additive until the first contract migration. The Postgres major version is chosen on its merits and pinned per platform, among versions that every pinned extension supports.

## Considered Options

- **pgmq for the queue** (the first version of this ADR). Dropped: the target load needs no SQS-style semantics or topics, a plain outbox and leased rows are simpler, and it pinned the Postgres major version.
- **BM25 computed in SQL by our own code, with no search extension** (the earlier choice). Replaced by `pg_textsearch`: our scoring, corpus statistics, folding and exactness proofs were machinery to build and prove for a function the extension provides. ParadeDB and VectorChord stay rejected: they are not in CloudNativePG's supported set and have non-allowlisted licences. Cost: a pinned custom image instead of stock CloudNativePG images.
- **One SQLite file (the earlier Q7 decision).** Rejected: one writer on one host cannot serve concurrent Runs and many agents.
- **SQLite for dev, Postgres later, both behind the interface.** Rejected as two implementations of every port to keep in sync.
- **Eight typed ports (`SessionStore`, `WorkQueue`, `EventBus`, `Journal`, `MemoryStore`, `BlobStore`, `Audit`, `Ledger`) registered through entry points, with Applications adding their own schemas.** Dropped: there is one engine and one implementation of each, so seven of the ports were indirection with a conformance suite to maintain; only `BlobStore` has two real implementations.
- **Postgres plus a dedicated broker, vector store or graph database.** Rejected to keep the stack minimal; each can be added later as an adapter.
- **NATS JetStream.** Rejected: it cannot share a transaction with Postgres.

## Consequences

- An agent is no longer standalone; it needs the data platform running alongside it.
- Graph queries are hand-written recursive SQL; a graph extension is deferred until those prove too slow.
