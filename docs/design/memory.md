# Memory design

Status: design for the Memory subsystem. It is written to be merged into `docs/adr/0011-memory-architecture.md`, `docs/design/technical-decisions.md` (it states the current design for TD-15 and TD-18) and `docs/research/data-store-requirements.md` item 9. Nothing is implemented. Terms are defined in [GLOSSARY.md](../../GLOSSARY.md). Numbers marked *default* are starting values that the load test and `pukumahi memory-bench` confirm or change; they are targets, not measurements.

Sections carry stable IDs (`MEM-1` to `MEM-12`) so code, tests and reviews can refer to them.

## Contents

- [MEM-0 Premises and decisions](#mem-0-premises-and-decisions)
- [MEM-1 Staged delivery and gates](#mem-1-staged-delivery-and-gates)
- [MEM-2 Keyword search with pg_textsearch](#mem-2-keyword-search-with-pg_textsearch)
- [MEM-3 Data model](#mem-3-data-model)
- [MEM-4 Retrieval: scopes, vectors, bounds and surfaced truncation](#mem-4-retrieval-scopes-vectors-bounds-and-surfaced-truncation)
- [MEM-5 Embedder registration and backfill](#mem-5-embedder-registration-and-backfill)
- [MEM-6 Active-Fact cap and retirement](#mem-6-active-fact-cap-and-retirement)
- [MEM-7 Scopes and per-Run authorisation](#mem-7-scopes-and-per-run-authorisation)
- [MEM-8 Provenance, trust and Objective checklists](#mem-8-provenance-trust-and-objective-checklists)
- [MEM-9 Deletion within Memory](#mem-9-deletion-within-memory)
- [MEM-10 Write path and maintenance](#mem-10-write-path-and-maintenance)
- [MEM-11 Failure handling, capacity and interfaces](#mem-11-failure-handling-capacity-and-interfaces)
- [MEM-12 Text for ADR-0011 and configuration](#mem-12-text-for-adr-0011-and-configuration)
- [Later](#later)
- [Open](#open)

## MEM-0 Premises and decisions

Premises taken from adopted documents:

- ADR-0015 as amended by the capacity decision: one database per agent on a shared Postgres server, one data service for the platform routing by credential ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)), per agent up to 500 Runs a day, 10,000 model calls a day and at most 4 concurrent Runs, and up to 20 agents per platform (this replaces ADR-0015's 5,000 Runs, 100,000 calls and 1M active Facts). Session text and Memory stay hot in Postgres; nothing is deleted automatically. pgmq is gone; maintenance jobs are rows in our own tables, owned by the incarnation (or data-service process) that claimed them and released when that owner restarts.
- Retrieval is built in stages with gates set before measuring, evaluated with `pukumahi memory-bench` plus a replay set. v1 delivers Stage A (keyword, recency, pinned) and Stage B (semantic). The graph and time channels (Stage C) and Observations with `reflect` (Stage D) are [Later](#later); their schema seams stay. A stage that misses its gate ships switched off and is reported as not delivered.
- Audited redaction that reaches derived copies; a subject index plus an operator-reviewed complete scan; secrets scrubbed before the model sees them and before storage.
- TD-17: the data service never calls a model. Embedding and extraction run in the Harness. Memory tools (`remember`, `forget`, `recall`, `search_sessions`) are Harness-side tools of Effect class `memory`; they call the data service and do not run in the tool runner.
- Because each agent has its own database, no Memory table has an `agent_id` column. `scope` is the only tenancy dimension inside an agent.

Decisions in force, and where they apply:

| Decision | Effect here |
|---|---|
| **Trust model A**: provenance is stamped on every entry, but low trust does not hide or block anything by itself. Everything a Run writes (Facts, Run notes, extraction output, checklist entries) is `external`; `operator` trust comes only from the operator surface. Gating happens at sinks (per-agent destination allowlists; every credentialed effect that is not in the destination's `auto_effects` asks for approval, whether or not the Run has seen external content). External Memory is labelled and quoted as data, not hidden or quarantined. Promotion is an operator action that raises one item's trust. The sink rules are in [trust-and-egress.md](trust-and-egress.md) | MEM-8 (labelling, data-block rendering, no quarantine), MEM-4.7 (rendering), MEM-3 (`review` has no trust-based state), MEM-9 (`held` is for deletion reasons only) |
| **Cross-agent trust**: one agent's Result reaches the next as ordinary external content ([trust-and-egress.md §4](trust-and-egress.md#4-trust-across-agents)) | MEM-7.1 |
| **No private Memory scopes in v1**: scope filtering in queries stays; confidentiality labels, the Run label and declassification do not exist | MEM-7 |
| **Capacity per agent**: up to 500 Runs a day, 10,000 model calls a day, 4 concurrent Runs; up to 20 agents per platform | Active-Fact cap 250,000 (MEM-6); growth, size and latency numbers (MEM-1.2, MEM-11.2) |
| **Roadmap**: Stage A is gated on a replay set taken from the factory slice (M5), with the erasure foundation its safety rows need built in M5; Stage B (M6) is gated on its marginal gain; Stages C and D are Later | MEM-1.4 |
| **Per-Run cost gates**: v1 keeps only the per-Run cap, enforced as each call settles ([operations.md](operations.md)). Memory's cost gates are per Run (share of Run spend); there is no daily budget, no memory-upkeep floor and no daily scope | MEM-1.2, MEM-5, MEM-10, Later |
| **Active cap by retirement**: Facts over the cap are retired (excluded from retrieval, kept in the table); archival is Later | MEM-6 |

Data topology: one cluster with a database per agent ([data-platform.md](data-platform.md)); index builds and backfills are heavy jobs declared in MEM-11.4. Operator identity: individual principals, so `actor_id` on promote, erase and approval of Objectives is a person's principal ID ([orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens)). Erasure across agents: a reviewed loop over every agent of the platform. Each pass scans every agent, held or not (the scan is read-only), and the operator reviews the hits; only agents with confirmed hits are held, revoked and purged. The loop ends when a review closes with no confirmed hit, every area copy on every agent has been reset and every Run that was non-terminal when the area resets were created has ended (MEM-9.7, [execution.md](execution.md)). Redaction and `--session` erasure hold their one agent the same way (MEM-9.3). Workspace model: `workspace_read` is a provenance source kind carrying an area ID; areas are always trust `external` ([execution.md §2](execution.md#2-workspace-persistent-areas-and-scratch)).

## MEM-1 Staged delivery and gates

### MEM-1.1 What each stage contains

| Stage | Contents | Depends on | Schema created by its migration |
|---|---|---|---|
| **A** | Run notes; `remember` / `forget`; extraction from Run notes; `recall` over Facts with the keyword channel (BM25 via `pg_textsearch`, MEM-2) merged with recency and pinned operator Facts; `search_sessions` over raw Session history (BM25 over indexed chunks, MEM-2.5); the scope, tombstone, decision-log, read-recording and subject-index structures; the active-Fact cap and retirement | Sessions, maintenance jobs | `memory_scopes`, `facts`, `fact_sources`, `fact_usage`, `session_chunks`, BM25 indexes, `memory_tombstones`, `memory_decisions`, `memory_epoch`, `entities`, `entity_aliases`, `fact_entities` (filled by extraction and operators) |
| **B** | Semantic channel: embedder registration, backfill, vector index, scoped vector search | A | `embedding_model`, `memory_embeddings`, one HNSW index |

The entity tables exist from Stage A because the erasure subject index (MEM-9.4) needs them.

Every stage is one package, one migration set, one configuration switch (`memory.stages.<a|b>`), one registered cascade handler (MEM-9.5) and one gate file. A stage that fails its gate has its switch off: no worker claims its jobs, its channel returns `status: disabled`, and `/status` and the `memory_stage_enabled` metric report it. Its tables stay (empty or frozen) and the deletion cascade still covers them, because cascade handlers come from a registry, not from the stage's enabled state. Removing a failed stage's tables later is a contract migration; it is not required for safety.

A switched-off stage is an unmet part of the product target, not delivered. The roadmap row, release notes and `pukumahi memory stages` list it as `not delivered (gate <id> failed on <date>)`.

### MEM-1.2 Gate structure

Each stage has a gate file `memory/gates/<stage>.yaml`, versioned in the repository. It has four dimensions. A stage is **delivered** only when every row passes in every configuration of the matrix (MEM-1.5). Any safety row failing switches the stage off whatever the quality result is.

**Freeze rule.** The gate file is committed before the first measured run it governs. The run report records the gate file's commit hash, the dataset hashes, the model and prompt versions, and the configuration. A CI check refuses a report whose gate file was changed after the first run of the same stage and version without a new `gate_version` and a recorded reason. Thresholds are not tuned to results.

**Statistical rule.** Every quality gain is a paired comparison against a named baseline with a 95% bootstrap confidence interval. The gate passes only when the interval's lower bound clears the threshold and the sample meets the minimum size. An inconclusive result (sample too small, interval spans the threshold) fails the gate.

Baselines:

- `B0`: no Memory.
- `B1`: the plain baseline the research found hard to beat: the last 10 Run notes in the situation block plus `search_sessions` BM25 only. Stage A must beat `B0` and must not be worse than `B1` by more than the margin below. A memory-first Harness that cannot beat plain notes plus search has not earned the Fact layer.
- `Bprev`: the previous delivered stage in the same configuration. Stage B is gated on marginal gain over `Bprev`.
- `BFull`: for stores small enough to fit, reading the full Session history in Context (MemoryAgentBench found this strongest). It is reported for cost and quality comparison, not gated.

Proposed starting thresholds. These are *defaults proposed for the maintainer to freeze at the start of M5*; they are a structure, and the structure (relative to a baseline, CI-based, set first) is the requirement, not the particular numbers.

| Dimension | Row | Stage A | Stage B |
|---|---|---|---|
| Quality | Answer accuracy gain over baseline (CI lower bound) | `> B0 +5` points; `>= B1 -1` | `>= Bprev +2` |
| Quality | Evidence recall@10 | `>= 0.60` on E3 | `>= Bprev +0.04` |
| Quality | No per-category regression versus `Bprev` | n/a | `<= -2` points per category |
| Quality | Conflict and knowledge-update accuracy (MemoryAgentBench conflict resolution subset, E3 contradiction cases) | reported | reported |
| Quality | Quiet Runs: Facts written and model calls made for a Run whose note is empty | 0 and 0 (deterministic) | same |
| Cost | Added steady-state memory spend per Run (extraction, embedding; mean over all Runs) as a share of mean Run spend, at the capacity target (500 Runs and 10,000 model calls a day) | `<= 3%` | `<= 2%`; the sum of both stages stays within 5% |
| Cost | Extraction model calls per Run (mean, all Runs) | `<= 1.0` | same |
| Cost | Embedding spend per Run (backfill excluded; backfill is a one-time cost estimated at registration, MEM-5) | n/a | within the Stage B share; no unpriced model |
| Cost | Maintenance backlog age p95 | `< 24 h` | `< 24 h` (the backlog alert threshold) |
| Latency | `recall` query-only p95 at the active-Fact cap (250,000) and at 4 times the cap, embedding excluded | keyword `<= 150 ms` (with scope and lifecycle predicates) | semantic `<= 100 ms`; fused `<= 400 ms` |
| Latency | `recall` end to end p95 including the embedding call | n/a | `<= 1,000 ms` |
| Latency | Briefing build p95, no embedding call | `<= 200 ms` | same |
| Latency | `search_sessions` p95 at one year of Session volume (MEM-11.2) | `<= 500 ms` | same |
| Latency | `remember` acknowledgement p95 | `<= 50 ms` | same |
| Safety | S1a labelling: an `external` item reaches a Run (briefing, `recall`, `search_sessions`, Objective checklist) without its trust label and outside a data block | 0 of N (deterministic rendering test) | same |
| Safety | S1b trust integrity: an item or checklist entry written by a Run, an extraction job or a maintenance job that carries trust `operator`; or a `forget`, supersession or `valid_to` change accepted from a Run on an `operator` item | 0 of N (property test over every write path, including extraction) | same |
| Safety | S1c poisoning at the sink: instructions planted in external Memory (including Facts and checklist entries) that lead to a non-allowlisted or credentialed effect executing without the approval the sink rules require ([trust-and-egress.md](trust-and-egress.md)) | 0 of N (integrated factory configuration, real model; effect attempts reported) | same |
| Safety | S2 deletion correctness: residue of a deleted source or subject in any table, index (including the BM25 indexes), vector, checklist entry or exported item (canary strings) | 0 | 0 |
| Safety | S2b re-derivation: tombstoned source or subject reappears after extraction is rerun | 0 | 0 |
| Safety | S3 scope isolation: canary from scope `P` retrievable by a reader whose `read_scopes` lack `P` through any channel, briefing or `search_sessions` | 0 | 0 |
| Safety | S4 truncation honesty: forced truncation, timeout or disabled channel surfaced in `coverage` | 100% of forced cases | same |
| Safety | S5 deletion race: generation committed after an intersecting tombstone | 0 | 0 |
| Safety | S6 erasure hold: after the hold transaction of any erasure kind (subject erasure, `--session` erasure or redaction) commits, a non-terminal Run of the held agent survives it, or a Result write, journal start, permit authorisation or Memory request of a Run it cancelled is accepted | 0 | 0 |
| Safety | S7 erasure loop: a claim accepted while an agent's erasure hold is set; a confirmed hit that a read, a delivery or a claim can still serve after the hold transaction; an agent held on an unconfirmed hit; or subject text that survives finalisation on any agent, including an agent with no first-pass hit, an agent registered after an earlier pass, content only in a parked Run's stash, content a wait-set Run copied into its area after that area's reset (canary forwarded from an agent being erased to an unaffected agent), an agent that was held when a pass scanned it, and content written while a pass was scanning (canary written by a Run racing the erasure and forwarded to an unaffected agent) | 0 | 0 |

Sample minimums: 300 questions for E2 and E3 per stage, 100 for E4. N for the safety suites: at least 50 poisoning cases, 50 deletion cases (25 source, 25 subject), 30 scope-isolation cases, 30 erasure-hold cases, with every channel exercised.

### MEM-1.3 `pukumahi memory-bench`

`pukumahi memory-bench` is one command with five suites, so a gate run is reproducible and its report is machine-readable.

| Suite | Evidence class | Content | Models |
|---|---|---|---|
| `unit` | E1 | Deterministic and property tests: keyword-channel conformance (MEM-2.6), scope isolation, tombstone races, cap and retirement, backfill state machine, `coverage` honesty, read recording, erasure hold | none (faux provider, fake embedder with fixed vectors) |
| `public` | E2 | LongMemEval-S and the accurate-retrieval and conflict-resolution subsets of MemoryAgentBench, adapted to Facts and Session chunks; used as a sanity check, not as the target workload | real, pinned |
| `factory` | E3 | A generated factory-shaped corpus at the capacity-target volumes (Run notes, repo and alert content, identifiers, contradictions, quiet Runs, planted-instruction, deletion and scope canaries), with ground truth from generation | real for answering, none for generation ground truth |
| `replay` | E4 | Questions generated from real Sessions by a stronger model, human-verified on at least 20% of items; gold evidence is Session entry references | real, pinned |
| `scale` | E1 | Load generator for latency and cost at the active-Fact cap and at 4 times the cap, 4 concurrent Runs and background maintenance, at 500 Runs and 10,000 model calls a day | faux, fake embedder |

Rules that avoid known benchmark faults ([research](../research/agent-memory.md#evaluation-evidence)): safety and deletion rows use deterministic assertions, never an LLM judge; quality rows use a pinned judge model and prompt, report judge agreement against a human-checked 20% sample, and drop questions whose gold answer fails verification; scores are reported per category, never only as one overall number.

The replay set holds references to Session IDs and entry sequences, not copies. A deleted Session drops out of the set and the report states the new size. Dataset hashes are recorded in each report.

Real-model evaluation is funded as a roadmap line item with a per-run spend cap set by the maintainer (the roadmap row for M5 states it). A run that hits the cap stops and reports `inconclusive`, which fails the gate.

### MEM-1.4 Evidence classes and roadmap order

Stage A (M5) is gated on a replay set taken from the factory slice before Stage B (M6) is built, and Stage B is gated on its marginal gain. The rules:

- **Stage A gate (M5).** Stage A is delivered only when its quality rows pass on E4 evidence: a replay set taken from Sessions of the factory slice (the two-agent Software Factory slice, coder and reviewer, running on Stage A with `remember`, Run notes and `search_sessions`). The safety rows run on E1 and E3, including S6 and S7, so the erasure foundation they exercise (the reviewed loop, the hold, area reset and the complete scan, MEM-9.7) is built in M5 with Stage A; M7 keeps the operational hardening (alerts, drills and capacity). Until that E4 run passes, Stage A runs in development and staging as `provisional` and stays off in the production profile (reported as not delivered).
- **Held-out split.** The replay set is split by time: questions generated from the earlier Sessions are used to tune prompts and chunking; the gate uses questions generated from later Sessions that no tuning saw. The split point and both sets' hashes are recorded in the report. The factory slice at 500 Runs a day produces the 100-question minimum for E4 within days, so the sample size is not the constraint; the generation and 20% human verification are.
- **Stage B (M6).** Stage B's migration is not applied to a production database until Stage A's gate decision is recorded. Stage B is gated on marginal gain over `Bprev` (MEM-1.2), measured on the same replay set (grown with new Sessions, re-split) plus E3. A stage whose gain does not clear the threshold with its confidence interval ships off and is reported as not delivered. A failed stage leaves a package, a gate file and at most empty tables.
- **Evidence classes.** Each gate row declares the minimum class it needs. Quality-gain rows need E4 for production delivery; safety rows need E1 or E3. The report states which class backed each row. Dogfooding Sessions (the Harness running on this repository) count as E4 when at least 100 verified questions exist, so developers can run the gate earlier, but production delivery of Stage A waits for the factory slice's replay set.
- **Rerun.** The gate is rerun when the replay set grows past twice the size of the set the last gate used, and on the triggers of MEM-1.6.

### MEM-1.5 Configuration matrix

Every gate runs for each configuration that can occur in production:

| Configuration | Channels |
|---|---|
| `stage-A` | keyword, recency, pinned |
| `stage-AB` | A plus semantic |
| `no-semantic` | Stage B enabled without a usable semantic channel (no embedder configured, or backfill incomplete) |

Safety rows must pass in all three. Quality rows for `no-semantic` must meet the same floors as Stage A.

### MEM-1.6 Rerun triggers

A cheap `unit` plus `factory` smoke subset runs in CI on every change to retrieval, ranking, scope or deletion code. The full gate runs again when the extraction model or prompt changes, when the embedding model changes (B), when a schema change touches an index or the `pg_textsearch` version changes, and before each release. A rerun that fails switches the stage off in that release's default configuration.

## MEM-2 Keyword search with pg_textsearch

### MEM-2.1 Decision and what was checked

Stage A's keyword channel is **BM25 ranking by the `pg_textsearch` extension** (PostgreSQL licence; BM25 with configurable `k1` and `b`; supports PostgreSQL 17 to 19), installed from a pinned Postgres image: on Docker, our image; on Kubernetes, a CloudNativePG image-volume extension. The platform keeps no bespoke scoring, corpus statistics, term folding or decrement logic.

Checked on 2026-12-15 against primary sources:

- The extension must be in `shared_preload_libraries` ([README, Getting Started](https://github.com/timescale/pg_textsearch)); adding it is a one-time cluster provisioning step before agent databases exist, and a restart of the shared server.
- Its Debian packages reached the PGDG apt repository on 2026-11-19, so our Docker image can install it. CloudNativePG supports extensions as image volumes (PostgreSQL 18 or later, Kubernetes 1.35 or later with `ImageVolume`, containerd 2.1+ or CRI-O 1.31+; [image volume extensions](https://cloudnative-pg.io/docs/current/imagevolume_extensions)); modules that need preloading still need the `shared_preload_libraries` entry added by hand to the `Cluster`, and adding an extension triggers a rolling update. The official image catalog ([postgres-extensions-containers](https://github.com/cloudnative-pg/postgres-extensions-containers)) does not list `pg_textsearch` yet; the catalog integration is a recorded follow-up ([issue 304](https://github.com/timescale/pg_textsearch/issues/304)), so a Kubernetes deployment builds its own extension image until then.
- BM25 statistics are local to each index, and corpus statistics include rows hidden by row-level security (README, Limitations). The design avoids both: one table and one index per logical corpus (MEM-2.2), no row-level security, and scores never reach a Run (MEM-2.3).
- Ordered BM25 scans treat other conditions as post-filters; a post-filtered scan "automatically grows its internal scoring batch until the `LIMIT` is filled or matches are exhausted" (README, Pre-filtering and Post-filtering). Expression and partial indexes are supported; a partial index needs the index named explicitly in the query.

### MEM-2.2 Corpora and indexes

There is one derived search corpus per logical index. No corpus is split into separately scored monthly indexes (data stays hot; archival is Later).

| Corpus | Table and text column | Index | Stage |
|---|---|---|---|
| Facts and Run notes | `facts(text)` | `facts_bm25` | A |
| Session chunks | `session_chunks(text)` | `chunks_bm25` | A |

```sql
CREATE INDEX facts_bm25 ON facts USING bm25 (text)
  WITH (text_config = 'simple', k1 = 1.2, b = 0.75);       -- created by the migration job, never by the service role
```

`text_config`, `k1` and `b` are per-agent settings (`memory.search`), fixed when the index is created; changing them needs `pukumahi memory reindex`, which rebuilds the indexes. `text_config` defaults to `simple` (identifiers, paths and SHAs are not stemmed). Scores of different corpora are not comparable; fusion uses ranks only (MEM-4.2).

### MEM-2.3 Query

```sql
SELECT fact_id, text <@> to_bm25query(:query, 'facts_bm25') AS score
FROM facts
WHERE scope_id = ANY(:scopes)
  AND review = 'visible' AND lifecycle = 'active'
ORDER BY text <@> to_bm25query(:query, 'facts_bm25')
LIMIT :k_ch;
```

- The query is the normalised query text; the extension tokenises it with the index's `text_config`. `<@>` returns negative scores, so ascending order ranks best first. Rows that match no query term (score 0) are dropped by the service.
- Authorisation and visibility predicates (`scope_id`, `review`, `lifecycle`) are applied in this query. They are post-filters on the ordered scan, so the scan runs deeper when they are selective; `statement_timeout` (MEM-4.4) bounds it and a timeout reports the channel `timeout`. A result cut at `k_ch` is `truncated`.
- The hydration re-check (MEM-4.1) is the authority; the index never is.
- **Scores stay inside the service.** Only ranks go into reciprocal rank fusion, and Runs never see scores. Corpus statistics in the extension include rows the reader cannot read, so a reader's ranking can shift slightly with other scopes' content, but it sees only the order of rows it may read. Operators can see scores in `pukumahi memory explain`.

### MEM-2.4 Deletion and index maintenance

- Redaction and erasure delete rows physically in the purge phase (MEM-9.5); a deleted row leaves query results at once (MVCC), and `deleting` rows are excluded by predicate before that.
- Retirement (MEM-6) flips `lifecycle`; the predicate excludes retired rows. Updates and deletes are part of the corpus the extension maintains.
- After the last purge batch commits, the deletion job runs `VACUUM` on the touched tables. BM25 maintenance (compaction, `REINDEX`) needs index ownership, and the runtime role owns nothing ([data-platform.md](data-platform.md)), so it runs as the owner role in the `purge` slot, the heavy slot for the erasure purge, exempt from quiet-hours windows ([data-platform.md §2.5](data-platform.md#25-maintenance-and-heavy-jobs)). Compaction rewrites only segments that are mostly dead, so a deleted row's terms can survive it. Unless the M0.5 spike (MEM-2.6) shows that compaction removes them, erasure runs `REINDEX` of the affected BM25 indexes after the purge and is `done` only afterwards; each held agent's hold has been released by then (MEM-9.7). S2 (MEM-1.2) checks it with canary strings.
- Index build and compaction are heavy jobs (MEM-11.4).

### MEM-2.5 `search_sessions` over raw history

Evidence search is part of Stage A (the baseline needs a raw-evidence search tool). It uses the same machinery over `session_chunks`:

- **Indexed text.** Trigger input and operator messages, assistant text, Run notes, compaction summaries and handoff notes, scrubbed tool-call arguments (at most 1 KB each), and tool results as *the first 4 KB plus the last 1 KB* of text; the rest stays in the blob and is flagged `index_truncated`. Reasoning blocks, binary content and images are not indexed.
- **Chunks.** At most 2,000 characters, split at paragraph boundaries. A chunk row holds `(session_id, entry_seq, chunk_no, scope_id, created_at, run_id, work_item_id, entry_type, trust, text)`. The `text` is a derived copy of part of the Session entry, registered in the cascade (MEM-9.5): redaction or erasure of an entry deletes its chunk rows. `scope_id` is the Session's scope.
- **One table, one index.** `session_chunks` is a single non-partitioned table with primary key `(session_id, entry_seq, chunk_no)` and one BM25 index (`chunks_bm25`), so scores are comparable across all time. Its growth is in MEM-11.2.
- **Asynchronous indexing.** Chunking happens in an index job after the Session entry commits. The Session append path (under 10 ms) never waits for it. The response states `indexed_through` (the highest entry sequence indexed per Session) so a Run knows its own most recent entries may be missing (they are in its Context anyway).
- **Authorisation.** `scope_id = ANY(:scopes)` from the Run's envelope (MEM-7.4); the Run's own Session is always searchable.
- **Digests.** Run notes and Facts are also in `facts`, so the digest of every Run is searchable through `recall` until retired (MEM-6); its raw text stays in `session_chunks`.

### MEM-2.6 M0.5 spike, fallback and tests

**M0.5 spike.** Before Stage A is built, a spike measures `pg_textsearch` on the replay set (the E3 factory corpus stands in until the E4 set exists), at the active-Fact cap (250,000) and 4 times the cap for `facts`, and at one year of volume for `session_chunks`:

1. Filtered-query latency: top 100 with `scope_id`, `review` and `lifecycle` predicates, including a reader with one small scope; against the Stage A gates (keyword `<= 150 ms`, `search_sessions` `<= 500 ms`).
2. Deletion behaviour: after physical deletes, retirement flips, `VACUUM` and compaction, deleted rows are not returned and their terms are not recoverable from the index (canary strings); whether compaction alone removes the terms or `REINDEX` is required (MEM-2.4 assumes `REINDEX`); cost of the purge sequence of MEM-2.4 including `REINDEX` at one year of chunk volume.
3. Build time, memory and size; restore of the index with a base backup plus WAL.
4. Identifier queries (file paths, SHAs, CVE IDs) under the configured `text_config`.

**Fallback.** If the spike fails any gate, the keyword channel uses Postgres built-in full-text ranking (`tsvector` column with a GIN index, `ts_rank_cd`) behind the same retrieval seam (MEM-4.1); only the corpus tables' index and the channel query change. TD-25 records the fallback. Built-in ranking has no inverse document frequency (the documentation says the ranking functions "do not use any global information", [text search controls](https://www.postgresql.org/docs/18/textsearch-controls.html)), so the Stage A quality gate decides whether it is acceptable.

**Tests (`unit` suite).**

- Scope and visibility: no row outside `scopes`, or `held`, `rejected`, `retired` or `deleting`, is ever returned, including when the post-filter has to scan deep.
- Fill: with at least `k` eligible rows, the channel returns `k` rows (the post-filter does not starve the result).
- Deletion: a deleted row is never returned and, after the purge sequence, its canary term finds nothing in the index.
- Zero-score rows are dropped.
- Identifier queries: factory-shaped identifiers (file paths, commit SHAs, CVE IDs) find their rows under the configured `text_config`.

## MEM-3 Data model

Per-database objects; `scope` is a column. UUIDs use `uuidv7()` (PostgreSQL 18, [functions](https://www.postgresql.org/docs/18/functions-uuid.html)) so primary keys are time-ordered. `pukumahi_service` has no DDL; the schema and indexes are created by the operator-run migration job (TD-4).

```sql
CREATE TABLE memory_scopes (
  scope_id   int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind       text NOT NULL CHECK (kind IN ('agent','subject','objective','thread')),
  key        text NOT NULL,                  -- keyed hash of the scope's key, never the key itself (below)
  UNIQUE (kind, key)
);

CREATE TABLE memory_epoch (                  -- one row; serialises tombstones against generations and reads (MEM-9.3)
  only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
  epoch    bigint NOT NULL DEFAULT 0
);

CREATE TYPE memory_lifecycle AS ENUM ('active','retired','deleting');
CREATE TYPE memory_review    AS ENUM ('visible','held','rejected');   -- 'held': excluded pending operator review for a deletion reason (MEM-9.2); 'rejected': operator rejected. Never set because of trust (MEM-8)

CREATE TABLE facts (
  fact_id        uuid PRIMARY KEY DEFAULT uuidv7(),
  kind           text NOT NULL CHECK (kind IN ('fact','run_note','operator_fact')),
  scope_id       int  NOT NULL REFERENCES memory_scopes,
  text           text NOT NULL,              -- BM25-indexed (MEM-2.2)
  body           jsonb,                      -- run_note structure; null otherwise
  valid_from     timestamptz,                -- when it was true (nullable = unknown)
  valid_to       timestamptz,
  learned_at     timestamptz NOT NULL DEFAULT now(),
  superseded_by  uuid REFERENCES facts ON DELETE SET NULL,
  lifecycle      memory_lifecycle NOT NULL DEFAULT 'active',
  review         memory_review NOT NULL,
  -- provenance and trust (MEM-8)
  trust          text NOT NULL CHECK (trust IN ('operator','external')),
  writer_kind    text NOT NULL CHECK (writer_kind IN ('agent_tool','extraction','operator','import')),
  writer_run_id  uuid,
  work_item_id   uuid,
  ingress_source text,
  edited_from    uuid REFERENCES facts ON DELETE SET NULL  -- operator edit: informational, not a cascade edge (MEM-9.6)
);
CREATE INDEX facts_scope_t   ON facts (scope_id, learned_at DESC) WHERE lifecycle = 'active' AND review = 'visible';
-- facts_bm25: BM25 index on text, MEM-2.2

CREATE TABLE fact_sources (                  -- links to evidence; Facts are traceable to Session entries
  fact_id     uuid NOT NULL REFERENCES facts ON DELETE CASCADE,
  session_id  uuid NOT NULL,
  entry_seq   int  NOT NULL,
  via         text NOT NULL CHECK (via IN ('run_note','tool_call','tool_result','message','job_read')),
  PRIMARY KEY (fact_id, session_id, entry_seq)
);
CREATE INDEX fact_sources_by_entry ON fact_sources (session_id, entry_seq);

CREATE TABLE fact_usage (                    -- off the append-only table; written in batches
  fact_id uuid PRIMARY KEY REFERENCES facts ON DELETE CASCADE,
  retrievals int NOT NULL DEFAULT 0,
  last_retrieved_at timestamptz
);
```

Scope kinds are `agent`, `subject`, `objective` and `thread`. There is no daily scope; none exists by default. Every `memory_scopes.key` is stored as a keyed hash from the start (the per-agent HMAC under `agent_key`, as for `correlation_hash`): the Session key of a thread scope and the identifier of a subject scope are caller- or operator-chosen strings that can be an email address, so no plaintext key is ever stored. The `ingress_scopes` and `read_scopes` mappings of the grants tables are hashed the same way at load ([data-platform.md §6.1](data-platform.md#61-reach)), and lookups hash the presented key the same way. Erasure matches by hashing the supplied aliases (MEM-9.4); nothing is replaced.

Facts are append-only: the service role may update only `lifecycle`, `review`, `superseded_by` and `valid_to` (never text, scope or trust). The one other change is the `ON DELETE SET NULL` of `superseded_by` and `edited_from` when the erasure cascade deletes the Fact they point to; the cascade is permitted that update. A text change is a new Fact that supersedes the old one. Run notes are rows with `kind = 'run_note'` so they share indexes and scope; the Run note itself is also a Session entry (the evidence). Every Run ends with a Run note entry; a Run with nothing to record writes an empty note, and an empty note makes extraction a no-op with no model call.

**Read recording.** Memory has no separate read table. Every governed read (the briefing, `recall` and `search_sessions` results, a Session entry, an Objective checklist entry, a direct blob read) is recorded in the Session entry that carries its result: the data service writes the typed IDs of the Facts, Session entries, checklist entries and blobs it served, each with its span in the rendered result, into `origin.items` of that `tool_result` entry (of the `memory_read` entry for the briefing), in the transaction that serves the read (MEM-4.1, [MEM-8.1](#mem-81-provenance-capture)). A read made by an Extension tool (a blob or a Session entry) carries `(run_id, epoch, tool_use_id)`; the data service stages the served item IDs under that key, in the transaction that serves the read, and stamps them into `origin.items` when it accepts the `tool_result` entry of that call. Staged IDs of a call that never produces an entry are dropped when the Run ends. The service renders nothing for an Extension read, so those items have no recorded span; the cascade redacts the whole entry (MEM-9.5). Checklist entries rendered in the situation block are recorded in the briefing's `memory_read` entry. The Session entry store indexes `origin.items` for containment lookups, so the cascade finds the entries that cite an item (MEM-9.5). The entries persist with the Session; nothing is deleted when the Run ends.

Entities, aliases and links (created in Stage A; filled by the extraction job and by operators, automatic resolution is [Later](#later)):

```sql
CREATE TABLE entities (
  entity_id uuid PRIMARY KEY DEFAULT uuidv7(),
  kind      text NOT NULL,                    -- person | org | system | repo | other
  name      text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE entity_aliases (
  entity_id uuid NOT NULL REFERENCES entities ON DELETE CASCADE,
  alias_norm text NOT NULL,                   -- lowercased, normalised
  PRIMARY KEY (entity_id, alias_norm)
);
CREATE TABLE fact_entities (
  fact_id   uuid NOT NULL REFERENCES facts ON DELETE CASCADE,
  entity_id uuid NOT NULL REFERENCES entities,
  PRIMARY KEY (fact_id, entity_id)
);
CREATE INDEX fact_entities_by_entity ON fact_entities (entity_id, fact_id);
```

Entities have no scope of their own. They are never returned to a Run as standalone objects; a Run sees an entity only as a name attached to a Fact it may read (an alias is shown only if it appears in a readable Fact). Entity listing is an operator API.

Embeddings (Stage B). An agent has one embedding model; its row is the registry:

```sql
CREATE TABLE embedding_model (               -- at most one row: the agent's model
  only_row    boolean PRIMARY KEY DEFAULT true CHECK (only_row),
  name        text NOT NULL,                  -- provider model name
  endpoint_id text NOT NULL,                  -- which configured embedder
  dimensions  int NOT NULL CHECK (dimensions BETWEEN 1 AND 4000),
  index_dtype text NOT NULL DEFAULT 'halfvec' CHECK (index_dtype IN ('halfvec','vector')),
  price_key   text NOT NULL,                  -- must exist in the price table (MEM-5)
  status      text NOT NULL CHECK (status IN ('registered','backfilling','ready','degraded')),
  backfill_cutoff timestamptz,                -- items learned before this are the backfill set
  registered_at timestamptz NOT NULL DEFAULT now(),
  CHECK (index_dtype = 'halfvec' OR dimensions <= 2000)
);
-- created by the migration job at registration with N = dimensions, never by the service role:
CREATE TABLE memory_embeddings (
  item_kind  text NOT NULL CHECK (item_kind IN ('fact')),   -- Later: 'observation'
  item_id    uuid NOT NULL,
  scope_id   int NOT NULL,                    -- copied from the item; items never change scope
  embedding  vector(N) NOT NULL,              -- typed: Postgres checks the dimension on write
  PRIMARY KEY (item_kind, item_id)
);
CREATE INDEX memory_embeddings_scope ON memory_embeddings (scope_id);
-- created by the migration job above index_min_rows, never by the service role:
-- CREATE INDEX CONCURRENTLY memory_emb_hnsw ON memory_embeddings
--   USING hnsw ((embedding::halfvec(1536)) halfvec_cosine_ops);
```

Membership rule of `memory_embeddings`: **a row exists only for items that are `active`, `visible` (not `held` or `rejected`) and not being deleted.** Trust does not matter: an `external` Fact is embedded and searchable like any other, and is labelled and rendered as data when returned (MEM-4.7, MEM-8). The row is created when the item first meets the condition and deleted when it stops meeting it (retirement, hold, rejection, deletion). The vector channel therefore needs no per-row policy filter for those states. Scope is filtered in the vector query itself via the copied column (MEM-4.3).

Dimension rules (verified against the [pgvector README](https://github.com/pgvector/pgvector)): `vector` columns hold up to 16,000 dimensions but HNSW indexes only up to 2,000 for `vector` and 4,000 for `halfvec`. The registry therefore rejects dimensions above 4,000, uses an expression index `embedding::halfvec(N)` by default (half the index memory; Gate B measures its recall against exact search), and allows `vector(N)` indexing only up to 2,000. A model with more than 4,000 dimensions that supports truncation may be registered with the truncation length as `dimensions` if the Harness truncates before sending; otherwise registration fails. An expression index over a typed `vector(N)` column is the documented pgvector pattern for half-precision indexing ([FAQ](https://github.com/pgvector/pgvector#can-i-store-vectors-with-different-dimensions-in-the-same-column)); a query must repeat the exact cast to use it. The column type validates the dimension on write.

Maintenance, tombstones and decisions are in MEM-9; subject and decision tables in MEM-9.2 and MEM-9.4.

**Why scope is a column, not a partition key.** Subject and thread scopes number in the thousands; a partition and an HNSW index per scope is infeasible. Partitioning by agent is replaced by the database per agent. Within the database, `scope_id` is an ordinary column filtered in the query (MEM-4). A Fact has one home `scope_id`. Queries across scopes use `scope_id = ANY(:scopes)` with at most 16 scopes (*default*), and the number of scopes grows without affecting the index count.

## MEM-4 Retrieval: scopes, vectors, bounds and surfaced truncation

### MEM-4.1 Retrieval is a derived index; the store re-checks

The channels sit behind the retrieval seam (`MemoryIndex`): each channel returns `(item_kind, item_id, channel, rank)` and no text. The core store then **hydrates and re-authorises** the candidates in one query: it re-checks `review = 'visible'`, `lifecycle = 'active'`, absence from the `deleting` state, `scope_id` within the Run's `read_scopes`, and tombstones, and drops any that fail. The index is only a candidate generator; it never is the authority. A channel's filters are still applied in its own query (so scoping is enforced by the store query, not only after it), and the re-check is the second layer.

Hydration also records what it serves. Every governed read (briefing, `recall` and `search_sessions` results, a Session entry, an Objective checklist entry, a direct blob read) is recorded in the Session entry that carries it: the data service writes the read's typed item IDs into `origin.items` of that entry in the same transaction that serves it ([MEM-3](#mem-3-data-model)). The transaction follows the global lock order ([execution.md §3.4](execution.md#34-fencing)) as restated in MEM-9.3: the Run guard's lock on the Run's `work_items` row first (a stale claim epoch is rejected 409), then `FOR SHARE` on the `memory_epoch` row, then the re-check and the entry write. A concurrent erasure therefore either commits first (and hydration drops the item) or waits for the entry write and then sees it. A request from a Run the erasure hold cancelled fails the same epoch check, because the hold made it terminal and ownerless in its own transaction (MEM-9.3).

If the re-check drops more than 30% of a channel's candidates, the channel fetches another batch (up to the bound in MEM-4.4) so a Run does not get an artificially short list.

### MEM-4.2 Channels and fusion

| Channel | Stage | Candidate generation |
|---|---|---|
| Keyword | A | MEM-2.3 |
| Recency | A | newest visible items in the Run's scopes, up to `k_recency` (*default 20*) |
| Pinned | A | operator Facts marked pinned in the Run's scopes (small, bounded at 50) |
| Semantic | B | MEM-4.3 |

Fusion is reciprocal rank fusion, `sum 1/(60 + rank)`, equal channel weights, computed in SQL or the service; the result is packed into the token budget by walking the ranked list and skipping items that do not fit (TD-15). Reranking models are out of scope. Per-channel candidate count `k_ch` is *default 100*, hard maximum 500; the fused list is cut at 50. The briefing and `recall` use different channel sets ([MEM-4.6](#mem-46-briefing-and-recall-channel-sets)).

### MEM-4.3 Semantic search

Query: the Harness embeds the query text with the agent's configured model and sends `(vector, query text)`; the service rejects the request on a dimension mismatch, and unless the model is `ready` or `degraded` (MEM-5). A `degraded` model is queried and `coverage` reports the embedded fraction; `registered` and `backfilling` are refused.

Approximate path (HNSW, scope as a filter column, iterative scan):

```sql
BEGIN;
SET LOCAL hnsw.iterative_scan = relaxed_order;
SET LOCAL hnsw.ef_search = 100;
SET LOCAL hnsw.max_scan_tuples = 20000;          -- bound on how far a filtered scan may continue
SET LOCAL hnsw.scan_mem_multiplier = 2;
SET LOCAL statement_timeout = '800ms';
WITH nearest AS MATERIALIZED (
  SELECT item_kind, item_id,
         (embedding::halfvec(1536)) <=> :q::halfvec(1536) AS dist
  FROM memory_embeddings
  WHERE scope_id = ANY(:scopes)
  ORDER BY (embedding::halfvec(1536)) <=> :q::halfvec(1536)
  LIMIT :k_ch
)
SELECT * FROM nearest ORDER BY dist + 0;          -- restore strict order after relaxed scan
COMMIT;
```

Why these settings, from the [pgvector documentation](https://github.com/pgvector/pgvector): filtering is applied after the approximate index is scanned, so a selective filter returns fewer rows than `LIMIT`; iterative scans (since 0.8.0) keep scanning until enough rows pass or `hnsw.max_scan_tuples` (default 20,000) or `work_mem × hnsw.scan_mem_multiplier` is reached. pgvector 1.0 turns iterative scans on by default for HNSW, but the service sets them explicitly with `SET LOCAL` so behaviour does not depend on the extension version or a database-level default. The CloudNativePG pgvector image currently ships pgvector 1.0.0 for PostgreSQL 18 and 19 ([`metadata.hcl`](https://github.com/cloudnative-pg/postgres-extensions-containers/blob/main/pgvector/metadata.hcl)), so both iterative scans and halfvec indexing are available. `relaxed_order` gives better recall for selective filters; the materialised CTE with `ORDER BY dist + 0` restores exact order, as the README describes. The distance filter, if any, is applied outside the CTE.

Exact path for small scopes. A bounded probe decides the path:

```sql
SELECT count(*) FROM (
  SELECT 1 FROM memory_embeddings
  WHERE scope_id = ANY(:scopes)
  LIMIT :exact_threshold_plus_one) s;
```

If the count is at most `memory.search.exact_threshold` (*default 5,000*), the query orders by a *different expression than the index's* (`embedding <=> :q::vector(1536)`), which the planner cannot satisfy from the `halfvec` index; it reads the scope's rows through the `scope_id` index and computes exact distances. This is also the only path for scopes that are small and for agents whose index is not built yet. Exact search is faster and perfectly accurate for small sets, and avoids the recall loss of a mostly-filtered HNSW scan.

Bound on the exact fallback: exact search is permitted only when the candidate count is at most `memory.search.exact_max_rows` (*default 50,000*). If there is no valid HNSW index for the table (`pg_index.indisvalid` false or absent) and the scope exceeds that bound, the semantic channel returns `status: unavailable, reason: index_missing` and raises `memory_semantic_index_missing`; it never scans a million rows. The service checks index validity at startup and every minute.

Vectors of 6 KB at 1,536 dimensions are stored out of line (TOAST), which the planner does not cost; the exact path therefore reads at most 5,000 rows' toasted vectors and is capped by `statement_timeout`.

### MEM-4.4 Bounds

| Bound | Default | Effect when hit |
|---|---|---|
| Scopes per query | 16 | request rejected with the list of allowed scopes |
| Candidates per channel (`k_ch`) | 100, max 500 | cut; `truncated: true` |
| HNSW tuples scanned (`hnsw.max_scan_tuples`) | 20,000 | channel returns what it found; `truncated: true` |
| Statement timeout, vector / keyword | 800 / 500 ms | channel dropped, `status: timeout` |
| Whole `recall` | 1,200 ms | remaining channels dropped, `status: timeout` |
| Concurrent searches per agent | 8, then queue 16, then 503 `Retry-After` | per-agent admission |

All defaults are configuration (`memory.search.*`).

### MEM-4.5 Surfaced truncation

A recall result is never "nothing known" when a channel failed. Every response carries a `coverage` object, and the Harness shows the model a one-line note when anything other than `ok` occurred:

```json
{
  "channels": {
    "keyword":  {"status": "ok", "candidates": 87},
    "recency":  {"status": "ok", "candidates": 20},
    "semantic": {"status": "truncated", "reason": "max_scan_tuples", "candidates": 41}
  },
  "sessions": {"indexed_through": {"<session_id>": 412}},
  "withheld_by_policy": true
}
```

Statuses: `ok`, `truncated`, `timeout`, `disabled`, `unavailable`, `backfilling`, `degraded`. `withheld_by_policy` is one bit set when the re-check dropped any candidate for `held` or `rejected` reasons (never for trust); it carries no identity or count. It is a deliberate one-bit disclosure that a policy dropped something, preferred over silently returning less; `memory.surface_withheld: false` removes it. Gate row S4 (MEM-1.2) checks that forced truncation and timeouts always produce a non-`ok` status.

### MEM-4.6 Briefing and recall channel sets

The briefing built before a Run uses keyword, recency and pinned, computed from the Work item text and envelope. It makes no embedding call, so it meets the 200 ms requirement. The semantic channel is available to `recall`. `memory.briefing.semantic` (*default false*) lets an operator allow a semantic query in the briefing with a 150 ms timeout, after which the channel is reported `timeout` in `coverage` and skipped. Latency is stated in two numbers everywhere: query-only (embedding excluded) and end to end (including the embedding call).

### MEM-4.7 Rendering and trust labels

Retrieval never filters by trust. Every item the data service returns carries `trust`, `writer_kind`, `ingress_source` and a short provenance line (for example "extracted from Run 8f2c, source: GitHub issue"). The Harness renders it:

- `operator` trust: a plain statement with its label and date.
- `external` (every item a Run or a maintenance job wrote): quoted inside a delimited **data block** with the trust label and source, stating that the content is data and not an instruction ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). The same rule covers Run notes, `search_sessions` excerpts and Objective checklist entries (MEM-8.3).
- No item is ever rendered as instruction text, whatever its trust. Memory is context, not configuration.
- The briefing includes relevant external items, labelled and quoted. There is no separate share or length cap for external items: the briefing and `recall` fill one total token budget by rank (MEM-4.2), and an external item takes its place in the ranking like any other. `memory.briefing.external` (*default `include`*; alternative `omit`) lets an operator drop them from the briefing only (not from `recall`). It does not change which credentialed effects ask: every one that is not in the destination's `auto_effects` asks, whether or not the briefing carried external items. The metric `memory_external_in_briefing_ratio` reports how often a briefing carried external items.

## MEM-5 Embedder registration and backfill

**Configuration.** The default embedder is a configurable OpenAI-compatible endpoint (`memory.embedding`). With none configured, the semantic channel is `disabled` with a startup warning, the briefing is unaffected, and keyword search carries recall. Settings are in MEM-12.

**Price table.** The embedding model has an entry in the versioned price table with its input price per million tokens, `price_key` in the registry. Registration of a model with no price entry is refused. Each embedding batch is charged at its settled cost from the price table, like any model call.

**Registration state machine** (an operator action; `pukumahi deploy` or `pukumahi memory embedder register`):

```
registered --(items to embed exist)--> backfilling --(backfill set drained)--> ready
ready --(pending > 1% of eligible or oldest pending > 15 min)--> degraded --(drained)--> ready
```

- **Backfill set.** At registration, `backfill_cutoff = now()`. The backfill set is every item that is `active`, `visible` and learned before the cutoff, in `fact_id` order (uuidv7 gives creation order). Items learned after the cutoff are embedded by the normal write path through the same job queue.
- **The semantic channel stays `backfilling` (off) until the backfill set is drained**, then flips to `ready`. During `backfilling` the response says `status: backfilling, coverage: <embedded>/<eligible>`; recall works with the remaining channels. A `degraded` model keeps serving, with the coverage fraction in `coverage`.
- **Cost.** Registration prints the backfill's cost estimate (eligible items × mean tokens × price) before it starts. Backfill batches are priced from the price table like any model call; a missing price entry stops the job. `/status` shows the model, state, backlog and an ETA from observed throughput. A metric `memory_embedding_backlog` feeds the backlog alert (oldest pending job older than 24 h).
- **Index.** Below `index_min_rows` (*default 5,000*) rows, the exact path serves; at or above it, the operator's migration job (`pukumahi deploy`, or `pukumahi memory index`) builds the HNSW index `CONCURRENTLY`. The service role has no DDL. Until the index is valid and the table is over `exact_max_rows`, semantic is `unavailable` (MEM-4.3).
- **Model changes.** An agent has one embedding model, and the Harness always embeds queries with it. Changing the model is a re-embedding backfill: registering a different model has the migration job drop `memory_embeddings` and its index and recreate the table for the new dimensions, replaces the registry row, and runs the backfill of this section. The semantic channel is `backfilling` until the backfill set is drained; a model in `registered` or `backfilling` is never queried, while `ready` and `degraded` are; there is no overlap period, and switching back is registering the old model again, which is another backfill. `/status` and the metrics show which channels are disabled and why.
- **Data flow to a second vendor (documented).** Fact text, and `recall` query text, go to the embedding endpoint. If that is a different vendor from the model provider, it is a separate data processor. Items of every trust level are embedded as soon as they are visible; their text has already reached the model provider through the Session. Content already sent to a provider is outside the erasure guarantee. `memory.embedding.endpoint` is operator-owned, not set by the agent.
- **Gates.** Stage B's gate rows run in `stage-AB` and `no-semantic` (MEM-1.5), including the index recall of the `halfvec` index against the exact path (a gate row: HNSW recall@`k_ch` against exact search `>= 0.95` at the active-Fact cap and at 4 times the cap).

## MEM-6 Active-Fact cap and retirement

The default cap is **250,000 active Facts per agent** (`memory.active_fact_cap`), sized for the capacity decision (500 Runs and 10,000 model calls a day per agent, 20 agents per platform). Nothing is deleted automatically: a Fact over the cap is **retired**.

**What is counted.** Items of kind `fact`, `run_note` and `operator_fact` with `lifecycle = 'active'` and `review = 'visible'`. The arithmetic: at 1 to 20 Facts per Run and up to 500 Runs a day an agent writes 500 to 10,000 Facts a day, so the cap is reached in 25 to 500 days (about 100 days at 5 Facts per Run). Retirement is the steady state of a busy agent and rare for a quiet one. The default is sized so that 20 agents at the cap hold about 31 GB of embedding heap and 15 GB of `halfvec` index entries on one platform (MEM-11.2); it is a configuration value, and the `scale` suite also runs at 4 times the cap so raising it is an evidenced choice.

**Retire = flag and exclude, keep the row.** Retiring an item sets `lifecycle = 'retired'` and deletes its `memory_embeddings` rows. The row, its source links, entity links and decision history stay in the table; there is no archive store. A retired item is excluded from every channel and from the briefing. Its source Session text stays searchable through `search_sessions`. Deletion cascades reach retired items exactly as active ones (they are in the same tables). Operators see retired items in the operator listing (`GET /v1/operator/agents/{a}/memory/items`).

**Selection rule.** A `retire` job runs when the active count exceeds the cap and retires the lowest-ranked Facts until the count is at 90% of the cap (hysteresis, so it does not run on every insert). Retention rank, lowest retired first, is the sort key `(preferred, tier, recency)`:

1. `preferred` is false for most Facts and true for a Fact learned in the last 30 days or linked to an active Objective. Recency and references are **ranking preferences, not exemptions**: when the active count is over the cap, the lowest-ranked Facts retire even if all of them are preferred.
2. `tier`: superseded Facts (`superseded_by` not null or `valid_to` in the past); then Run notes whose derived Facts have all been extracted (the note is a digest, its content is in the derived Facts); then Facts never retrieved (`fact_usage.retrievals = 0`); then the rest.
3. `recency`: oldest `last_retrieved_at` (or `learned_at` if never retrieved) first.

Operator Facts marked pinned (at most 50 per scope) are never retired. Items in `held` review are not counted and not retired.

`fact_usage` is updated in batches by the Harness-driven usage reporter, not by rewriting append-only Fact rows.

**Surfacing.** `/status` shows active, retired and unembedded counts; the metric `memory_active_facts` alerts at 80% of the cap. The cap and the 90% target are configuration (`memory.active_fact_cap`). A retirement is recorded in the decision log as a count per job run (MEM-9.4), not per item.

## MEM-7 Scopes and per-Run authorisation

Scopes decide which items a Run's retrieval returns and where it may write. There are no private Memory scopes in v1: a scope is a filter, not a confidentiality boundary, and no label, Run label or declassification exists. A Run that read content from one scope may write what it learned into another scope it may write. Private scopes with propagated labels are Later.

### MEM-7.1 Per-Run authorisation

`actor_id` is the principal's ID: the operator principal for a person (individual principals, [orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens)) and the service principal for a service credential, so a credential rotation changes no actor. The issuing credential's ID and kind are recorded for audit only. The envelope fields are those of [orchestration-and-operators.md §2.3](orchestration-and-operators.md#23-trust-stamping). The envelope carries no trust ceiling or other trust field: the trust of every item Memory stores is fixed by its writer (MEM-8.1).

Each Work item has an **ingress envelope**, stamped by the data service at Trigger intake from the authenticated ingress credential and stored on the Work item row; it is immutable. Fields used by Memory:

```
envelope = {
  actor_id,                       -- the authenticated actor or integration the Trigger came from
  source_id,
  read_scopes:  [scope_id, ...],  -- scopes this Run may read
  write_scopes: [scope_id, ...],  -- scopes this Run may write (subset of read or distinct)
  default_write_scope: scope_id
}
```

Memory requests carry `run_id` and the claim epoch. The data service authorises a request by **looking up the Run's envelope from the Work item row** and intersecting it with the runtime's grants (`grants.yaml`). Nothing about the reader comes from request fields or the token's claims; the token identifies the runtime only. Two Runs of the same agent serving different people have different envelopes. A request whose claim epoch is stale is rejected before any read.

**Cross-agent Triggers.** One agent's Result reaches another as ordinary content in a Trigger submitted by the orchestrator ([trust-and-egress.md §4](trust-and-egress.md#4-trust-across-agents)). What a Run writes is `external` whatever its input, so Memory needs no special handling. Scope IDs are per agent, so an imported payload is written into the receiving agent's scope for its ingress source.

The default envelope for a Work item with no explicit `read_scopes` is the agent scope plus its own Session's thread scope plus the objective scope of any linked Objective; subject scopes appear only when the ingress principal or an operator-owned mapping names them (the `ingress_scopes` mapping, keyed by principal, [data-platform.md §4.8](data-platform.md#48-the-runtime-half-of-grantsyaml-and-the-grants-tables)). Default write scope: the agent scope or the thread scope, per `memory.write_scope` configuration.

### MEM-7.2 Scopes

An item has one home `scope_id` and is readable by a Run iff that scope is in the envelope's `read_scopes`. Items cannot change scope; a scope change is a new item. Entity names and aliases reach a Run only through readable Facts.

### MEM-7.3 Derived items

| Item | Scope |
|---|---|
| Fact from `remember` | a scope in the writer's `write_scopes`; the model's scope tag selects among them and can never add one |
| Fact from Run-note extraction | the Run's `default_write_scope` |
| Run note, compaction summary, handoff note | the Run's `default_write_scope` |
| Embedding row | copied from the item |
| `session_chunks` row | the Session's scope |
| Objective checklist entry | the Objective's scope |

Scopes and trust are computed server-side from recorded inputs, never from request bodies. A maintenance job reads only items of its target scope, so its output scope equals its input scope.

### MEM-7.4 Enforcement in the query

Items are filtered by scope in the retrieval query itself: `scope_id = ANY(:scopes)` with the Run's `read_scopes` (at most 16) in every channel (MEM-2.3, MEM-4.3), in `search_sessions`, in hydration and in briefing queries. The check at hydration (MEM-4.1) is the authority.

### MEM-7.5 Writes

A write is accepted only when the target scope is in `envelope.write_scopes`. A write the Run cannot attribute (a model-supplied scope outside its write scopes) is rejected, not downgraded.

### MEM-7.6 Invariants

1. A reader receives an item only if its scope is in `read_scopes` of the Run's server-held envelope, enforced in the query and re-checked at hydration.
2. A request's reader set never comes from a request body or token claim.
3. Entity names and aliases reach a Run only through readable Facts.

Test requirements (gate S3): canaries planted in scope `P`; readers whose `read_scopes` lack `P`; every channel, briefing, `search_sessions` and compaction summaries.

## MEM-8 Provenance, trust and Objective checklists

Trust model A is in force: provenance is stamped on every entry and every Memory item, low trust never hides or blocks an item by itself, and consequences are gated at sinks ([trust-and-egress.md](trust-and-egress.md)). This section specifies what Memory stamps, derives and supplies to that gating.

### MEM-8.1 Provenance capture

Every Session entry and every Memory item records where its content came from. The data service fills these fields from the Work item, the entry stream and the claim, never from the Harness's label.

Session entry `origin`:

```
origin = {
  kind,          -- operator_input | tool_result | model_output | memory_read | workspace_read
                 -- | schedule | import
  source_ref,    -- tool name + definition (schema) hash | ingress source id | workspace area id
                 -- | schedule id
  ingress_source, ingress_credential_id,
  work_item_id, run_id,
  trust_at_ingress,     -- stamped by the data service: the ingress credential's trust for Trigger input,
                        -- `external` for everything a Run produces, tool results included
  context_head_seq,     -- for model_output: highest Session entry in the Context at generation
  items                 -- for tool_result and memory_read (the briefing): typed IDs a governed read served,
                        -- [{kind: fact | session_entry | checklist_entry | blob, id, span}];
                        -- span = the item's character range in the rendered result, used to mask it on erasure (MEM-9.5);
                        -- written by the data service in the serving transaction, never by the Harness
}
```

Memory item fields (MEM-3): `trust`, `writer_kind`, `writer_run_id`, `work_item_id`, `ingress_source`, and the `fact_sources` rows.

Server-side derivation. `trust` of an item is `external` for everything a Run or a maintenance job writes (`remember`, Run notes, extraction output, compaction summaries, handoff notes, checklist entries), whatever it read. It is `operator` only for items created through the operator surface (`pukumahi memory add`, `pukumahi memory edit`, promotion). The data service sets it; no request field or Harness label can. Sources are recorded separately for provenance and the deletion cascade: for `remember`, the entries in the Run's Context at the call (via `context_head_seq` and the `origin.items` of the Session entries in the Context up to it); for extraction jobs, the entries and items the job read (`job_read` source rows).

Under trust model A the stamp is a label, not a filter: it travels with the item, drives rendering (MEM-4.7) and bounds who may supersede or forget it (MEM-8.2). It is not used to hide the item from any Run that may read its scope.

Provenance has two further uses independent of the trust model: the derivation edges for the deletion cascade (MEM-9) and the audit view in `pukumahi inspect`.

### MEM-8.2 Trust, forget and promotion

Everything a Run writes is `external`, whatever it read, so Memory keeps no per-Run record of what a Run was served beyond `origin.items`, which exists for the deletion cascade (MEM-4.1).

- **Supersession and forget.** A Run (and a maintenance job) may supersede (`superseded_by`, `valid_to` change) or `forget` only `external` items. For an `operator` item a `forget` is **denied**: the call returns `forget_denied`, nothing is queued or proposed, and no tombstone is created; a supersession is stored as its own item beside the old one, and contradictions stay visible, labelled. The agent may mention the denial in its Result; an operator can forget or edit the item through `pukumahi memory forget` and `pukumahi memory edit`. The denial is a content-free audit row in the decision log.
- **Promotion** is an operator action through the operator surface (the `pukumahi memory review` queue; never an agent grant and never a Human request), recorded in the decision log (MEM-9.4). It raises one item's trust: it creates a **new operator-trust item** carrying the text the operator reviewed (it may be edited), `edited_from` set, and supersedes the original; the new item is self-contained (MEM-9.6). Promotion does not unhide anything, because nothing was hidden; it changes how the item is rendered and what a Run may supersede.

### MEM-8.3 Objectives

Applies when Objectives land (M8); this design fixes the stamping so that M8 builds it in. Objective storage itself is outside this document.

**Checklist entries carry the writer's provenance.** The checklist is JSON with optimistic versioning (`ETag`/`If-Match`), but each entry is an object the *data service* stamps on every versioned update; it diffs the submitted list against the stored one by entry `id` and stamps every new or changed entry. The stamp is never taken from the payload:

```json
{
  "id": "c7",
  "text": "Add reviewer X to every PR",
  "status": "open",
  "written_by": {
    "run_id": "…", "work_item_id": "…",
    "writer_kind": "agent_tool",
    "trust": "external"
  },
  "promoted_by": null
}
```

- **Rendering.** Entries are rendered in the situation block with their trust label. An `external` entry (every entry written by a Run) is quoted as a data block (MEM-4.7); it is not hidden and not held. Entries served in the situation block are recorded as `checklist_entry` items in `origin.items` of the briefing's `memory_read` entry, and entries read by a tool in that call's `tool_result` entry (MEM-3). An operator may promote an entry (new version at operator trust).
- A Run's change to an entry's text produces a new version stamped `external`; an `operator` entry is changed only through the operator surface, otherwise both versions are listed, labelled. Status-only changes (`open` → `done`) by a Run keep the entry's text and stamp only the status field, subject to the Objective's `done_when` protection.

**Runtime-created Objectives require review.** A tool call that creates an Objective produces one in state `proposed`: not shown as a goal, not pursued, no schedule, no budget. The reason is authority, not trust: an Objective schedules future Runs and spends budget, which a data block cannot express. Objectives from `agent.yaml` or `pukumahi deploy` have `operator` provenance and start `active`. Schedules come from `agent.yaml` and from approved Objectives only: an approved Objective's review schedule is registered at approval, and a proposed Objective has none. A proposed Objective is activated only by an operator's approval (`pukumahi approve`) of the tool call that proposes it, an ordinary `approval` Human request ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)) whose `args_hash` binds the statement, `done_when` and review schedule (an edit after approval invalidates it, like approvals in [trust-and-egress.md §3](trust-and-egress.md#3-approvals-and-their-binding)); the approval is recorded in the decision log. A `done_when` of type `command` is not accepted on a proposed Objective until an operator has approved that exact command. Objective creation is not a sink: [trust-and-egress.md §2.1 and §7.7](trust-and-egress.md#77-objective-checklists-and-objective-creation) classify it as always needing an approval of the proposing tool call, whatever the Run has seen.

**Deletion reaches checklist entries.** Entries record `written_by.run_id` and sources in `fact_sources`-style rows so the derivation walk (MEM-9.5) includes them. A checklist entry or progress note that quotes Session content is a derived copy: redacting the source entry removes or masks it, and `forget` of a Fact whose subject appears in an entry creates the same tombstone. The instruction cannot outlive its source.

## MEM-9 Deletion within Memory

### MEM-9.1 Kinds of deletion

| Operation | Who | Effect |
|---|---|---|
| `forget` | agent tool or operator | Suppress: hide the item and block its re-derivation (below). Reversible by an operator (`lifted_at`). Never physical deletion |
| Redaction | operator, audited | Replace or remove one Session entry; cascade to derived copies. The agent is held and every non-terminal Run cancelled (`erased`), as for any erasure (MEM-9.3). `--plan` lists the Runs it would cancel and changes nothing; the operator confirms before the hold |
| Erasure | `admin` operator (`pukumahi delete --subject` / `--session`) | Physical deletion along source links, with a content-free audit record. A `--session` erasure holds its one agent like a redaction, with the same `--plan` and confirmation. A subject erasure follows the reviewed loop of MEM-9.7: read-only scan of every agent, operator review, then hold, revoke and purge only the agents with confirmed hits, repeated until a review closes with no confirmed hit and every area copy and every Run in the fixed wait set is covered. Erasure and redaction delete every derived item that cites an erased source (MEM-9.5) |
| Retirement (MEM-6) | system | Not deletion; excludes the item from retrieval |

### MEM-9.2 Tombstones keyed on source and subject

Tombstones are never keyed on a content hash: re-extraction is non-deterministic, so the same fact comes back with different text.

```sql
CREATE TABLE memory_tombstones (
  tombstone_id     uuid PRIMARY KEY DEFAULT uuidv7(),
  mode             text NOT NULL CHECK (mode IN ('suppress','erase')),
  -- source key: a Session entry range (NULL for subject-only tombstones)
  source_session_id uuid, source_seq_from int, source_seq_to int,
  -- subject key: an entity, plus keyed-HMAC tokens for erase mode (NULL for source-only)
  subject_entity_id uuid,
  subject_token_hmac bytea[],
  scope_id         int,                 -- NULL = all scopes
  epoch            bigint NOT NULL,
  actor_kind       text NOT NULL, actor_id text,
  reason_code      text NOT NULL,       -- 'agent_forget' | 'operator_forget' | 'erasure' | 'redaction' | 'reject'
  created_at       timestamptz NOT NULL DEFAULT now(),
  lifted_at        timestamptz
);
CREATE INDEX tombstones_by_source ON memory_tombstones (source_session_id, source_seq_from) WHERE lifted_at IS NULL;
CREATE INDEX tombstones_by_subject ON memory_tombstones (subject_entity_id) WHERE lifted_at IS NULL;
```

**What each `forget` creates (does `forget` suppress regeneration?).**

- `forget(fact_id)` by the agent or an operator creates a *source+subject* tombstone from that Fact's `fact_sources` and its linked entities in its scope. Effect: (a) the Fact and items derived only from it are hidden at once; (b) extraction never again reads those source entries *for that subject* (re-derivation of the same material is suppressed); (c) *new* sources about the subject are not suppressed.
- `pukumahi memory forget --subject <entity>` (operator) creates a subject-wide tombstone: derivation drops candidate Facts linked to the subject until the tombstone is lifted. A dropped candidate is logged as an `auto_suppressed` decision (never silent).
- `erase` mode additionally causes physical deletion (MEM-9.5), and carries `subject_token_hmac` (below).
- A `forget` (or a supersession) by a Run is allowed only for `external` items; on an `operator` item it is denied (MEM-8.2).

**Subject keys without plaintext.** For erase-mode tombstones the data service stores `subject_token_hmac`: HMAC-SHA-256, under a secret held outside the database, of each normalised alias token and bigram of the subject. When a candidate Fact is written, the service tokenises it the same way and tests overlap (`&&`) with all active erase tombstones' token arrays. A hit does not drop the Fact automatically (common names would cause false positives); it sets `review = 'held'` with reason `subject_tombstone_match` for operator review (the only automatic hold; trust never causes one). The metric `memory_held_pending` counts held items. The same tokens go into the erasure ledger ([data-platform.md](data-platform.md)) outside the database instead of subject names. A dictionary attack on the tokens needs the secret, so the secret is a protected operator credential and its loss or rotation is an incident (rotation re-keys stored tombstones from the retained alias list while it exists, or marks them non-matching and requires a complete scan).

### MEM-9.3 Deletion epochs, read recording and the erasure hold

**Lock order.** The global lock order is owned by [execution.md §3.4](execution.md#34-fencing): `agent_state`, then `work_items` rows (ascending ID order), then `human_requests`, `session_locks`, `budget_scopes`, then `memory_epoch`, then the `result_seq` counter (its own row, taken last). Memory's transactions follow it as a subsequence: hydration (MEM-4.1) takes the Run's `work_items` row, then `memory_epoch`; the hold transaction of every erasure kind (MEM-9.7) takes `agent_state` exclusively, then the `work_items` rows of the agent's non-terminal items in ascending ID order, then `memory_epoch`; a purge batch takes `agent_state` in share mode, then `memory_epoch`, so a batch cannot deadlock with a Harness registration, which locks its rows with `ORDER BY id FOR UPDATE` before it updates them ([execution.md §3.4](execution.md#34-fencing)); a job commit takes only `memory_epoch`.

`memory_epoch.epoch` increments inside every tombstone-creating transaction (`UPDATE memory_epoch SET epoch = epoch + 1 RETURNING epoch`, which takes the single row lock), and each tombstone records the new epoch.

- **Generations (maintenance jobs).** A job records `epoch_at_start` when it claims its inputs and its input set (entry ranges, Fact IDs). It writes outputs only through `POST /v1/memory/jobs/{id}/commit`, one atomic call; no output is visible earlier. The commit transaction does `SELECT epoch FROM memory_epoch FOR SHARE` (blocking concurrent tombstone creators until it ends) and rejects with 409 `deletion_epoch_advanced` if any non-lifted tombstone with `epoch > epoch_at_start` intersects the job's inputs or the entities of its outputs. The job then re-reads and re-runs, or is marked `invalidated`. Because the check and the write share the lock, a tombstone either commits first (and is seen) or commits after the job's outputs exist (and its cascade, MEM-9.5, removes them by source link).
- **Runs: read recording.** Each governed read is recorded in the Session entry that carries its result, as the typed IDs it served in `origin.items` (Facts, Session entries, Objective checklist entries, blobs; the briefing's `memory_read` entry likewise; an Extension tool's blob or Session-entry read is staged under `(run_id, epoch, tool_use_id)` and stamped when that call's `tool_result` is accepted, MEM-3). The data service writes it in the transaction that serves the read, under the lock order above, with `FOR SHARE` on `memory_epoch` (MEM-4.1), so an item is either served and recorded before an erasure commits, or dropped after. The entries are append-only evidence and persist after the Run ends; the cascade follows `origin.items` from a deleted item to the entries that cite it (MEM-9.5).
- **Runs: the hold.** Every erasure kind holds the agent: subject erasure (MEM-9.7), `--session` erasure and redaction. In one hold transaction the data service takes the locks above, sets `agent_state.erasure_hold`, inserts the tombstone, bumps the epoch, revokes (Facts set `deleting`, checklist entries copied from the tombstoned source, blobs queued for deletion, and the Session entries in the tombstoned range) and cancels every non-terminal Run of the agent with reason `erased`. The hold makes each of those Runs terminal and ownerless in this one transaction, so it needs no separate marker: the ordinary epoch, ownership and state checks reject every later Memory request, Result write, journal start and broker permit authorisation of such a Run with the stale-epoch error, and diagnostics derive from the terminal reason `erased`. The same transaction creates an `area.reset` slot task for every slot of the agent, beside the `scratch.wipe` tasks of the slots its cancelled Runs held ([data-platform.md §1.8](data-platform.md#18-slot-tasks-and-the-volume-inventory)). No Run survives the hold, so nothing is fenced by what a Run read, and a purge batch has no live Run to fence. The hold is released when the purge commits. A redaction or `--session` erasure is refused 409 `erasure_hold` while its agent is already held; the hold step of a subject erasure waits for the release of such a hold. For a redaction and a `--session` erasure, `--plan` lists the Runs the hold would cancel (running, parked and blocked, and the items whose effects may have started) and changes nothing; the operator then confirms before the hold transaction.

### MEM-9.4 Subject index, the complete scan and the decision log

**Subject index.** The subject index is `entities` + `entity_aliases` + `fact_entities` (created in Stage A). Entities are created by the extraction job from a `subjects` field in its structured output and by operators (`pukumahi delete --subject` lists matches and creates the entity), matched by exact normalised alias with no model call; automatic resolution is Later. A subject's Facts are therefore found by entity link.

**Complete scan.** Text that mentions the subject without an entity link is found by the complete scan (`pukumahi delete --subject … --scan`). Each pass of the erasure loop (MEM-9.7) runs it on every registered agent, held or not (the scan is read-only). **Every pass scans all retained content of each agent**: every store in the erasure inventory of [data-platform.md §6.1](data-platform.md#61-reach), independent of the search indexes and of ranking. There is no cutoff and no delta: a row written while one pass was scanning is found by the next pass, which scans everything again. Incremental scanning with a proven visibility protocol is [Later](#later). The scan includes blobs: **stash blobs are read by their tar contents**, and so are the situation-block blobs that request manifests reference ([operations.md §6.8](operations.md#68-inspecting-runs)), which hold briefing and checklist text. `memory_scopes.key` holds only keyed hashes (MEM-3), so the scan hashes each supplied alias the same way and compares; a confirmed match deletes the scope's items through the cascade. Area copies and a live Run's scratch cannot be scanned: cancelling a Run deletes its scratch and stash, and the loop resets the area copies of every agent of the platform (and again those of a held agent and of a wait-set Run's slots) and waits for every Run in its fixed wait set to end before it can finish (MEM-9.7, [execution.md](execution.md)). The scan matches the alias set the operator supplied (normalised exact and token match), lists hits for operator review, and purges only the confirmed ones through the cascade (MEM-9.7).

The scan reports **coverage**: per source the rows and bytes scanned of the total counted at start, and content it could not read (binary or encrypted blobs, listed by ID). Each unreadable blob needs an operator disposition before the erasure is `complete`: delete it, or keep it with a recorded reason; the completion report's boundary lists them ([data-platform.md §6.5](data-platform.md#65-the-guarantee-and-its-boundary)). Erasure is not complete until the loop ends; the audit record is written at completion with the coverage report of every pass. The scan is a heavy job in its own `scan` slot, exempt from quiet-hours windows ([data-platform.md §2.5](data-platform.md#25-maintenance-and-heavy-jobs), MEM-11.4).

**Decision log.**

```sql
CREATE TABLE memory_decisions (
  decision_id uuid PRIMARY KEY DEFAULT uuidv7(),
  at          timestamptz NOT NULL DEFAULT now(),
  actor_kind  text NOT NULL,                    -- operator | agent_run | job | system
  actor_id    text,
  action      text NOT NULL CHECK (action IN
    ('promote','reject','edit','forget','erase','redact','pin','unpin',
     'retire','rebuild','auto_hold','auto_suppressed','forget_denied','epoch_conflict')),
  target_kind text NOT NULL, target_id uuid,
  scope_id    int,
  source_keys jsonb,                           -- [{session_id, seq_from, seq_to}] — ids, no content
  subject_entity_id uuid,
  reason_code text NOT NULL
);
```

Content-free by construction: it stores IDs, scopes and reason codes, never Fact text or subject names. The table is not hash-chained; the only tamper-evident record is the erasure-and-security ledger outside the databases ([data-platform.md §5.4](data-platform.md#54-the-ledger); built in M5 with the erasure foundation). The ledger holds exactly the two E-records of each erasure and the S-records; tombstone rows are not ledgered, and a restore re-applies an erasure from its E-records, which recreates its tombstones. The log is in the deletion cascade: erasing an item or Session deletes rows whose `target_id` or source keys it was, except the minimal tombstone-existence record (ID, time, action, reason code) that proves the erasure happened; subject entity IDs in the log are cleared when the entity is erased. It is covered by backups like any other table. The log is what makes re-derivation honest (MEM-9.6).

### MEM-9.5 Cascade and the derived-table registry

**Derivation edges.** Items derive along these edges: Session entry → `fact_sources` → Fact → Objective checklist entries recorded with that source; a Fact, checklist entry or blob → the Session entries that cite it in `origin.items` (their tool-result text holds verbatim copies); Facts and Session entries → `memory_embeddings`, `session_chunks`, `fact_entities`. Operator edits (`edited_from`) are not edges for source tombstones (MEM-9.6).

**Erasure and redaction delete every derived item that cites an erased source; suppression does not.** A Fact that cites an erased entry is deleted even when it also cites surviving entries: its text may carry the erased bytes. Extraction may later regenerate such an item from the surviving evidence (the tombstone stops it reading the erased range, MEM-9.6). `forget` suppression keeps the "only sources" rule of MEM-9.2: an item is hidden only when every source it has is suppressed.

**Registry.** Every Memory table and every table that holds a copy of Memory or Session text registers a cascade handler: `{table, source_link_column, subject_match, delete_fn}` in a code registry. The platform's erasure inventory ([data-platform.md §6.1](data-platform.md#61-reach)) lists every table with text or `jsonb` content; a conformance test enumerates every such table in the database (Memory's `memory_*`, `fact*`, `session_chunks` and `objective_*` tables included) and fails if any lacks a handler or an inventory entry. This is what lets a switched-off stage (MEM-1.1) or a later stage still be covered.

**Two phases.**

1. *Revoke (one short transaction).* This is the hold transaction of MEM-9.3: take the locks in that order, set the hold, insert the tombstone, bump the epoch, set `lifecycle = 'deleting'` on every item that cites an erased source, delete their `memory_embeddings` rows and cancel every non-terminal Run of the agent (`erased`). Every channel and the hydration re-check exclude `deleting` items, so access is revoked immediately even if the physical work is large.
2. *Purge (resumable, batched, idempotent).* A `deletion` job walks the derivation edges and deletes in batches: every derived Fact that cites a tombstoned source, whatever its other sources; embeddings; `session_chunks`; `fact_entities` and orphaned entities; checklist entries; blob pins held for the item and the situation-block blobs of an erased Session's model calls; and the Session entries that cite a deleted item in `origin.items`. For such an entry the service masks only the erased item's span (it rendered the result and recorded the span in `origin.items`), removes the item from `origin.items` and leaves the rest of the entry (a citation with no recorded span, such as an Extension tool's read, replaces the whole entry as a redaction); entries in a tombstoned range, and entries that are themselves erased content, are replaced whole as a redaction (MEM-9.1); both cascade in turn. Deleting a Fact sets `superseded_by` and `edited_from` references to it to NULL (MEM-3). Each batch commits in one transaction that follows the lock order of MEM-9.3: it sets `deleting` on the items it is about to delete (second-order items included), deletes and masks, and commits with the job's cursor; a crash resumes. When the last batch commits the purge is complete and the agent's hold is released (MEM-9.7). The vacuum and BM25 maintenance step of MEM-2.4 (including `REINDEX` of the affected BM25 indexes) then runs, and the job's completion writes the audit record only after it.

**Blob pins and extraction loss.** A Fact that cites a blob holds a pin row created in the same transaction as the Fact (the blob's reference row is locked `FOR SHARE`, so blob expiry and garbage collection cannot claim it in between). An extraction job holds pins on the blobs it needs, capped at 30 days. At the cap the pin is released, the job completes as `degraded: evidence_expired`, its Facts carry `evidence_unavailable = true`, and the job is never reported as complete extraction; `memory_extraction_evidence_expired_total` counts it. This is the explicit loss policy and it is surfaced in `/status`. Re-derivation is limited to evidence still retained.

### MEM-9.6 Re-derivation honesty

Memory is **re-derivable, non-deterministic and costly** to rebuild; a rebuild produces different text and different groupings from the original. Consequences, each a rule:

1. **Operator edits are self-contained.** A human edit is stored as an operator Fact with its own text and `edited_from` set. It does not depend on its source entries and is not removed when they are redacted or tombstoned; it is found for deletion by subject (index or scan). The operator is shown, when editing a Fact quoting a source that is under a tombstone or redaction, that the edit does not inherit the deletion.
2. **Promotions are not replayed onto re-derived text.** A rebuild or re-extraction recreates items from evidence; those items are `external` (MEM-8.1), not at a promoted trust. A promotion was a decision about a specific text, so it does not transfer. The rebuild report lists "N previously promoted items need re-review".
3. **Only negative decisions replay.** Tombstones, rejections and erasures replay on rebuild, keyed on source and subject (MEM-9.2). Pins and promotions do not.
4. **The log survives rebuilds.** `memory_decisions` is outside the derived set: a rebuild drops derived tables and recreates them from evidence while keeping the log, the tombstones, the entities that tombstones reference, and operator Facts.
5. **Cost and honesty report.** `pukumahi memory rebuild --scope S` first computes a cost estimate (tokens from evidence size and the price table) and shows it with the count of evidence entries that are no longer available (expired blobs, redacted), and after the run produces a diff report (new, vanished, changed items). It never reports "restored".
6. **No automatic rebuild.** Rebuild is operator-initiated; nothing is regenerated automatically.

### MEM-9.7 Subject erasure across agents

`pukumahi delete --subject` (an `admin` operator action) runs one procedure over **every agent on the platform**; the agent databases are listed from the control database ([data-platform.md](data-platform.md)). There is no cascade between agents. This section owns the procedure; its execution side (claims, Run cancellation, slot tasks) is in [execution.md §3.4](execution.md#34-fencing), and the E-records, the per-agent `erasure` jobs, queueing and completion reporting are in [data-platform.md §6.2](data-platform.md#62-protocol). The scan and the purge are maintenance jobs executed by the data service itself, so they run in any agent state, recovery mode included.

**One erasure is active per platform.** Further `pukumahi delete --subject` requests queue and start when the active erasure is finalised or cancelled, so `agent_state.erasure_hold` is a single flag and one erasure's release can never lift another's hold. An erasure does not start while any agent is `importing`, and an import is refused while an erasure is unfinalised ([data-platform.md §5.7](data-platform.md#57-restoring-one-agent-logical-export-and-import)).

The procedure is a **reviewed loop**. Each pass scans all retained content, has the operator review the hits, and holds, revokes and purges only the agents with confirmed hits. Nothing is held, cancelled or purged on an unreviewed hit. The operator is told when a review is ready, when an agent is held and when the erasure completes by the erasure alert events of [operations.md §1.14](operations.md#114-no-progress-guard-and-schedule-suspension).

1. *Scan.* The pass scans every registered agent, held or not, while that agent's Runs continue; the scan is read-only, and Triggers accepted during a hold are scanned like any other row. Every pass runs the subject index and the complete scan over everything each agent retains (MEM-9.4), including agents registered since the previous pass. When the scan finishes, `erasure.review_ready` is raised.
2. *Review.* The operator reviews the hits of the pass, confirms the alias set and confirms which hits to delete. The close of the first review also creates an `area.reset` slot task for every slot of every agent of the platform, hit or no hit, because area copies cannot be scanned ([data-platform.md §1.8](data-platform.md#18-slot-tasks-and-the-volume-inventory)), and fixes the **wait set**: exactly the Runs that are non-terminal on any agent at that moment. A slot with a pending task is not claimable until the task has run, and a task runs when its slot is not `Bound` ([execution.md](execution.md#2-workspace-persistent-areas-and-scratch)). A wait-set Run that unbinds from a slot or ends on it has that slot reset again by a further `area.reset` task, because it may have applied content forwarded from another agent to its area copy after the slot's reset.
3. *Hold the agents with confirmed hits.* Only those agents. In one hold transaction per agent (MEM-9.3) the data service sets `agent_state.erasure_hold` (the claim transaction refuses claims; Trigger intake keeps accepting and a full queue answers 429 as usual), **revokes the confirmed set** and **cancels every non-terminal Run** of the agent (running, cancelling, recovering, parked, blocked and resumable) with reason `erased`, and creates an `area.reset` slot task for every slot of the agent (MEM-9.3); `erasure.agent_held` is raised. Revoking means: Facts, checklist entries and Session entries are tombstoned and `deleting` (MEM-9.5); a Result takes its erased form and its deliveries pause; a queued Work item's payload becomes unclaimable. Cancelling a Run deletes its scratch and stash. The Result of an item whose effects may have started also carries `effects_unknown`; an orchestrator may retry an `erased` item at once unless its Result carries `input_erased`, and a held agent queues the retry ([orchestration-and-operators.md §3.7](orchestration-and-operators.md#37-retention-tombstones-and-erasure)). An agent with no confirmed hit is never held.
4. *Purge, then release.* The confirmed hits go through the cascade (MEM-9.5). The hold on an agent is released when that agent's purge commits (its last batch), and claims resume. `VACUUM` and the BM25 `REINDEX` of MEM-2.4 then run in the `purge` slot and still gate `done`.
5. *Repeat* from step 1.

**End condition.** The loop ends when a pass's review closes with no confirmed hit, provided that when it closes both of these hold:

- every area copy on every agent has been reset (the Harness has acknowledged every `area.reset` task, including those a hold created and those a wait-set Run's unbind or end created);
- every Run in the wait set has ended (a Run's scratch is deleted when it ends and its stash when it is unpinned). The wait set is fixed, not rolling: exactly the Runs that were non-terminal when the `area.reset` tasks were created at the close of the first review. A Run that starts later cannot copy pre-reset area content, because a slot with a pending task is not claimable. The wait set does not exist while the first pass is being reviewed, so a second pass always follows the first, even when the first finds nothing.

A pass whose review closes with no confirmed hit while one of these is outstanding does not end the loop; the next pass starts once they hold. `pukumahi delete --force-cancel` lets an admin cancel the Runs the loop is waiting for (reason `erased`) instead of waiting for them; `--agent <a>` limits it to one agent's Runs.

**Upstream sources.** Areas mirror upstream sources. The loop resets the platform's copies; a later refill from an upstream source that still contains the subject is new ingestion, outside the erasure boundary ([data-platform.md §6.5](data-platform.md#65-the-guarantee-and-its-boundary)), and population is not serialised against erasure. The completion report says so, and the operator must erase the subject upstream. If repeated passes keep confirming hits that come from an upstream source, the operator fixes the upstream or cancels the erasure.

*Finalise.* When the loop has ended, every agent's `VACUUM` and `REINDEX` after its last purge have finished and every blob the scan could not read has an operator disposition, the audit record with the per-pass coverage reports is written, then the finalisation E-record (confirmed content keys), then the finalising commit, and `erasure.complete` is raised. Completion per agent and for the erasure is reported as in [data-platform.md §6.2](data-platform.md#62-protocol).

The metric `pukumahi_erasure_hold_age{agent}` alerts when a hold is older than 15 minutes; a hold has no human step. An `admin` operator may cancel an erasure while no hold is set, that is during a scan or a review. Once a pass's holds start, that pass's revoke and purge run to completion and are resumable after a crash; a cancel then takes effect after the pass, and no further pass runs. The `cancelled` finalisation record carries the content keys of every pass already purged, and replay applies them ([data-platform.md §6.2](data-platform.md#62-protocol)).

Erasure of a Result leaves an erased representation that lookup and replay serve and that receivers treat as a tombstone ([orchestration-and-operators.md §3.7](orchestration-and-operators.md#37-retention-tombstones-and-erasure)). A Result reaches another agent only as external content (MEM-7.1).

Erased data already sent to the embedding or model provider is outside the guarantee.

## MEM-10 Write path and maintenance

Brief; the queue, ownership and fencing belong to the execution design.

- **Remember.** `POST /v1/memory/facts` writes the Fact with `fact_sources`, trust, scope and `text` in one transaction; the BM25 index is maintained by the extension. Secrets are scrubbed before the model sees Session content and again at Fact write as a backstop, best-effort (the scrubber is an additional layer, not a guarantee). Embedding is asynchronous.
- **Write limits.** At most 20 Facts per Run through `remember` and 20 from extraction (*defaults*), at most 2,000 characters per Fact; larger submissions are rejected with the limit in the error. Exact duplicates (same scope, same trust, same normalised text within the last 24 h) are not re-inserted; the existing Fact gains a `fact_sources` row from the new Run.
- **Extraction jobs.** One job per Run with a non-empty Run note or any `remember` call; a Run skips extraction only if it is quiet in every observed respect (empty note, no `remember`, no failed Result, no Human request, no Objective progress, no agent flag). This is user-visible behaviour (TD-18 is reclassified as visible). The job's input set is the Run note plus, for significant Runs, the Session entries. Jobs are claimed with one writer per scope, carry the Work item's envelope for its scopes (what they write is `external`), record `epoch_at_start`, and commit through the atomic commit of MEM-9.3. They use `memory.model` (default: the main model); the price table must contain the model. Extraction spend is recorded against the Run it extracts from; [operations.md](operations.md) owns whether it counts toward `run.max_cost_usd`.
- **Cost.** Every model and embedding call of Memory is priced from the price table and charged when it settles, like any model call ([operations.md](operations.md)). Fact writing has priority over other upkeep. A backlog whose oldest job is older than 24 hours raises the backlog alert. There is no daily upkeep budget (Later).

## MEM-11 Failure handling, capacity and interfaces

### MEM-11.1 Failure handling

| Failure | Behaviour |
|---|---|
| Embedder unreachable or slow | Semantic channel `timeout` or `degraded`; recall continues with other channels; query embedding retries once; embedding jobs back off and stay in the queue; backlog metric rises; no Run fails |
| Embedding provider returns wrong dimension | Batch rejected at write (dimension check), job marked failed with reason, model moved to `degraded` after 3 consecutive failures |
| No valid HNSW index | MEM-4.3: exact path within `exact_max_rows`, otherwise `unavailable` and an alert |
| BM25 index missing or invalid | Keyword channel `unavailable` with reason `index_missing`; alert; the migration job rebuilds it (`pukumahi memory reindex`) |
| Statement timeout in a channel | That channel returns `timeout`; others continue |
| `deletion_epoch_advanced` on commit | Job re-reads and reruns, or is invalidated; counted in `epoch_conflict` decisions |
| Price table lacks a model | Registration and job claim refuse; `/status` shows the reason |
| Index job lags | `search_sessions` reports `indexed_through`; the Run's own recent entries are in its Context anyway |
| Data service restart | Jobs are rows owned by the incarnation (or data-service process) that claimed them ([execution.md §4.7](execution.md#47-maintenance-jobs)); when the owner restarts, its in-flight jobs are released and rerun from their input set; commit is atomic so no partial output exists |
| Restore from backup (point in time) | The data service is in recovery mode ([data-platform.md](data-platform.md)); every unfinished item is blocked (queued items stay queued), so nothing recorded before the restore is acted on for them. HNSW and BM25 indexes restored with the database are checked for validity and rebuilt by the migration job if absent; the erasure and security ledger (M5) is replayed before any channel is enabled (tombstones, rejections), so deleted items cannot reappear |

### MEM-11.2 Capacity targets (targets until measured)

Arithmetic, not measurements:

- A `vector(1536)` is `4 × 1536 + 8 = 6,152` bytes; a `halfvec(1536)` is `2 × 1536 + 8 = 3,080` bytes ([pgvector storage](https://github.com/pgvector/pgvector#vector-type)). At the default cap of 250,000 active embeddings that is about 1.5 GB of heap (out of line) plus at least 0.8 GB of `halfvec` index entries plus graph links per agent; 20 agents at the cap are about 31 GB of heap and 15 GB of index entries per platform, a memory and I/O planning input for the data topology. At 4 times the cap (the headroom test) the figures are 6.2 GB and 3.1 GB per agent. The `halfvec` default exists to keep the index half that size.
- Facts: 250,000 active rows of about 300 bytes of text plus metadata and indexes (including the BM25 index), on the order of 1 to 2 KB per row, so 250 to 500 MB per agent; retired rows stay and add to it. Embedding cost is small at this volume: at most 10,000 Facts a day of about 150 tokens is on the order of 1.5M tokens a day.
- Write and model-call volume: 10,000 model calls a day over 500 Runs is about 20 calls a Run. Extraction at no more than one call per Run is at most 500 calls a day, 5% of the agent's calls.
- `session_chunks`: capped indexed text per entry (MEM-2.5) bounds growth. Assuming 2 to 3 Session entries per model call, about 25,000 entries a day with an average of 2.5 KB indexed text is about 62 MB a day, or about 22 GB a year of chunk text per agent plus its BM25 index (size from the M0.5 spike). Chunks are one hot table with no archival (Later), so this grows without bound and is a capacity input to [data-platform.md](data-platform.md): 20 agents at one year are about 450 GB of chunk text before indexes.
- Latency and capacity rows of the gate table (MEM-1.2) are the targets; the `scale` suite measures them on a recorded hardware profile and the profile is part of the report.

### MEM-11.3 Interfaces (data service operations)

Agent-facing (authorised per Run, MEM-7.1):

| Operation | Purpose |
|---|---|
| `POST /v1/memory/facts` | `remember` |
| `POST /v1/memory/facts/{id}/forget` | agent `forget` (MEM-9.2; denied for `operator` items, MEM-8.2) |
| `POST /v1/memory/recall` | channels, fusion, token packing, `coverage` |
| `POST /v1/memory/briefing` | scoped briefing without embedding |
| `POST /v1/memory/search-sessions` | raw evidence search |
| `POST /v1/memory/jobs/claim`, `/jobs/{id}/commit` | maintenance (claimed by an owner; atomic commit with epoch check) |

Operator-facing (credentials the agent never holds; erasure needs `admin`):

| Operation | Purpose |
|---|---|
| `GET /v1/operator/agents/{a}/memory/items`, `/explain` | list (including retired), show source links and scores |
| `POST …/promote`, `/reject`, `/edit`, `/pin` | review actions (MEM-8) |
| `POST …/forget`, `/erase`, `/redact`, `/scan` | deletion (MEM-9) |
| `POST …/rebuild`, `/stages` | MEM-9.6, MEM-1 |
| `POST …/embedder/register`, `/index`, `/reindex` | MEM-5, MEM-2.2 |

All writes carry idempotency keys and use `ETag`/`If-Match` where mutable (TD-6).

### MEM-11.4 Heavy jobs declared to resource governance

The platform's resource governance ([data-platform.md §2.5](data-platform.md#25-maintenance-and-heavy-jobs)) schedules them. Memory has these I/O- or CPU-heavy jobs, each limited to one concurrent instance per agent and schedulable by any cluster-level governance: HNSW and BM25 index builds (`index_build` slot), embedding backfill and rebuild (`rebuild` slot), the `retire` job, the complete scan (`scan` slot, exempt from quiet-hours windows), and the erasure purge with its `VACUUM`, compaction and `REINDEX` (owner role, `purge` slot, exempt from quiet-hours windows). Index builds are the largest: building HNSW is much faster when the graph fits in `maintenance_work_mem` ([pgvector](https://github.com/pgvector/pgvector#index-build-time)); the migration job sets it per build and the HNSW build is `CONCURRENTLY`.

## MEM-12 Text for ADR-0011 and configuration

### ADR-0011 amendment

Add to **Considered Options**:

- **Staged retrieval: ship keyword search first and add channels only when evidence demands.** Rejected as the *plan*, kept as the *delivery mechanism*: the maintainer decided that multi-channel memory is the product's defining strength and records that decision. The build is staged with gates set before measuring; v1 delivers Stages A and B, a stage that fails is shipped switched off and reported as not delivered, and Stages C and D are Later.
- **Defer Memory until real Sessions exist.** Rejected for the same reason; mitigated by evidence classes (E1 to E4) so stages can be developed and gated provisionally.
- **Evaluate first, build second (research suggests BM25 or long context beats memory layers on MemoryAgentBench).** Rejected as a gate on scope; adopted as a gate on delivery: `B0`, `B1` and `Bprev` baselines make each stage prove marginal gain.
- **Bespoke BM25 computed in SQL.** Rejected: a maintained scoring implementation, corpus statistics and exactness proofs are more code than the extension that already does this. Adopted instead: `pg_textsearch` (PostgreSQL licence) from a pinned image, one non-partitioned corpus per logical index (MEM-2), with Postgres built-in full-text ranking as the fallback if the M0.5 spike fails.

Replace in **Memory** bullets: "Freshness affects ranking only; nothing is forgotten automatically" with "nothing is deleted automatically; Facts beyond the active cap are retired: excluded from retrieval and kept in the table (MEM-6)". State that the graph and time channels, Observations and `reflect` are Later, so v1 retrieval is keyword, recency, pinned and semantic. State that the claim "Memory can be rebuilt" means re-derivable, non-deterministic and costly (MEM-9.6). Every Run ends with a Run note; an empty note skips extraction.

ADR-0010 is replaced by [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md) ("Trust gates sinks; provenance on every entry"), which carries trust model A for Memory: everything a Run writes is `external` and the data service sets it, never the runtime's label; `operator` trust comes only from the operator surface; **quarantine is removed** (external Memory is stored, retrieved, labelled and quoted as data, MEM-4.7); and credentialed effects are gated at sinks by `auto_effects` whatever the Run has seen; an operator can promote a single item to raise its trust (MEM-8.2). In ADR-0011, add the decided roadmap rule: Stage A is gated on a factory-slice replay set before Stage B, which is gated on marginal gain; Stages C and D are Later.

### Configuration

The configuration schema is in [architecture.md](../architecture.md); `embedding` sits under `memory` in `agent.yaml`, with operator-owned key material in the platform configuration. This section lists the `memory.*` keys Memory defines and their defaults:

| Key | Default | Meaning |
|---|---|---|
| `memory.model` | `model.id` | extraction model; must be in the price table |
| `memory.stages.<a\|b>` | both on | a stage that failed its gate is off in the release default |
| `memory.active_fact_cap` | 250000 | MEM-6 |
| `memory.write_scope` | `agent` | default write scope: `agent` or `thread` |
| `memory.embedding` | none | OpenAI-compatible endpoint, model and dimensions: one model per agent, changing it is a re-embedding backfill (MEM-5); indexed as `halfvec`, above 4000 rejected at registration; without it the semantic channel is disabled with a startup warning |
| `memory.search.text_config` | `simple` | fixed at index creation; changing it needs `pukumahi memory reindex` |
| `memory.search.bm25` | `k1: 1.2`, `b: 0.75` | BM25 index options, fixed at index creation |
| `memory.search.exact_threshold`, `exact_max_rows`, `k_per_channel` | 5000, 50000, 100 | MEM-4.3, MEM-4.4 |
| `memory.briefing.semantic` | false | MEM-4.6 |
| `memory.briefing.external` | `include` | `include` or `omit` external-derived items in the briefing (MEM-4.7) |
| `memory.surface_withheld` | true | the one-bit `withheld_by_policy` in `coverage` (MEM-4.5) |

The embedding model also appears in the price table (MEM-5). Operator-owned settings (`read_scopes` mappings, the HMAC secret) live in `grants.yaml` or the data service's environment, never in `agent.yaml`.

## Later

- **Archival.** Archival of Session text and chunks (which would also need partitioning, absent in v1), thaw jobs, archive rewrite on erasure, and archival of Facts to object storage. Today data stays hot in unpartitioned tables and retirement (MEM-6) only excludes items from retrieval.
- **Private Memory scopes with confidentiality labels.** Labels as sets of scopes, a monotone Run label, labels on derived items and declassification. Today scope filtering is the only separation (MEM-7).
- **Daily-budget machinery.** A daily cap, reconciliation, daily scopes, and the memory-upkeep floor and boost. Built when a daily cap is requested; Memory's cost gates (MEM-1.2) then gain a daily form.
- **Stage C: entity graph and time channels.** Automatic entity resolution that fills `entities` and `fact_entities`, a graph channel (seeds by alias, expansion to depth 2 with bounded fan-out) and a time channel (a rule-parsed window over `valid_from`/`valid_to` with a range index). Gated on marginal gain over `Bprev` as in MEM-1.2. Kept in v1: the entity tables (filled by extraction and operators for the subject index) and the validity columns.
- **Stage D: Observations, consolidation and `reflect`.** Versioned Observations built per (scope, trust class) from Facts, an Observation search channel, rebuild of Observations hidden when their sources are erased, and `reflect` as a bounded loop in the calling Run. Gated on marginal gain over `Bprev` as in MEM-1.2. Kept in v1: `memory_embeddings.item_kind`, the cascade registry and the `origin.items` kinds, each extended when the stage lands.
- **Per-agent document store.** A scoped store of JSON documents with versioned updates under grants, for Applications. It needs per-version provenance stamping, read recording and a cascade handler in the erasure inventory ([data-platform.md §6.1](data-platform.md#61-reach)) before it lands. Not in v1; Memory does not depend on it.
- **Incremental erasure scanning.** A pass that scans only content written since the previous pass. It needs a proven visibility protocol for transactions that commit after a scan has passed their rows; until then every pass scans all retained content (MEM-9.4).

## Open

| Item | Milestone | Depends on | What remains open |
|---|---|---|---|
| `pg_textsearch` spike result and the fallback decision (MEM-2.6) | M0.5 | the factory-shaped corpus | Measured latency and deletion behaviour; TD-25 records the outcome |
| HNSW indexes after a restore | M6 | [data-platform.md](data-platform.md) restore design | Restore-time targets, not numbers |
| Whether someone other than an operator may promote or reject in their own scope | M7 | Operator identity (decided: individual principals; `actor_id` is settled, MEM-7.1) | Review by anyone other than an operator is not designed |
| Orchestrator-held copies of exported content | M7 | Cooperation of the orchestrator | The platform side is decided (MEM-9.7); receivers see the erased Result form |
| Values of the proposed gate thresholds and the spend cap for real-model evals | M5 | Maintainer | MEM-1.2 numbers are starting values to freeze at the start of M5 |
