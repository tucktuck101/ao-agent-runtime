# Memory design

Status: design closure for the Memory subsystem. It closes the Memory-related faults from both adversarial reviews and is written to be merged into `docs/adr/0011-memory-architecture.md`, `docs/design/technical-decisions.md` (it replaces TD-15 and TD-18) and `docs/research/data-store-requirements.md` item 9. Nothing is implemented. Terms are defined in [GLOSSARY.md](../../GLOSSARY.md). Finding IDs: `CX-`/`FB-` are round 1, `CX2-`/`FB2-` are round 2 ([rebuttal ledger](../reviews/rebuttal-ledger.md), [Codex round 2](../reviews/codex-critique-2.md), [Fable round 2](../reviews/fable-critique-2.md)). Numbers marked *default* are starting values that the load test and `ao memory-bench` confirm or change; they are targets, not measurements.

Sections carry stable IDs (`MEM-1` to `MEM-12`) so code, tests and reviews can refer to them.

## Contents

- [MEM-0 Premises and decisions](#mem-0-premises-and-decisions)
- [MEM-1 Staged delivery and gates](#mem-1-staged-delivery-and-gates)
- [MEM-2 Keyword search: BM25 without an extension](#mem-2-keyword-search-bm25-without-an-extension)
- [MEM-3 Data model](#mem-3-data-model)
- [MEM-4 Retrieval: scopes, vectors, bounds and surfaced truncation](#mem-4-retrieval-scopes-vectors-bounds-and-surfaced-truncation)
- [MEM-5 Embedder registration and backfill](#mem-5-embedder-registration-and-backfill)
- [MEM-6 Active-Fact cap and archival](#mem-6-active-fact-cap-and-archival)
- [MEM-7 Confidentiality propagation](#mem-7-confidentiality-propagation)
- [MEM-8 Provenance, trust and Objective checklists](#mem-8-provenance-trust-and-objective-checklists)
- [MEM-9 Deletion within Memory](#mem-9-deletion-within-memory)
- [MEM-10 Write path and maintenance](#mem-10-write-path-and-maintenance)
- [MEM-11 Failure handling, capacity and interfaces](#mem-11-failure-handling-capacity-and-interfaces)
- [MEM-12 Text for ADR-0011 and configuration](#mem-12-text-for-adr-0011-and-configuration)
- [Findings closed](#findings-closed)
- [Open](#open)

## MEM-0 Premises and decisions

Premises taken from adopted documents:

- ADR-0015 as amended by the maintainer's capacity decision: one database per agent on a shared Postgres server, one data service for the platform routing by credential ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)), per agent up to 500 Runs a day, 10,000 model calls a day and at most 4 concurrent Runs, and up to 20 agents per platform (this replaces ADR-0015's 5,000 Runs, 100,000 calls and 1M active Facts); Session text partitions older than 6 months archived to object storage; nothing deleted automatically. pgmq is gone; maintenance jobs are leased rows in our own tables.
- Maintainer decision 4: the four-channel target stays and is built in stages A to D, each with gates set before measuring, evaluated with `ao memory-bench` plus a replay set. A stage that misses its gate ships switched off and is reported as not delivered.
- Maintainer decision 3: memory upkeep has a protected floor of 10% of the daily Budget.
- Maintainer decision 8: audited redaction that reaches derived copies, a subject index plus an operator-reviewed keyword sweep, secrets scrubbed before the model sees them and before storage.
- TD-17: the data service never calls a model. Embedding, extraction, consolidation and `reflect` run in the Harness. Memory tools (`remember`, `forget`, `recall`, `search_sessions`, `reflect`) are Harness-side tools of Effect class `memory`; they call the data service and do not run in the tool runner (this also answers the memory part of CX2-09).
- Because each agent has its own database, no Memory table has an `agent_id` column. `scope` is the only tenancy dimension inside an agent.

Maintainer decisions taken after the first version of this document. They are now premises, and the sections named below were rewritten to use them:

| Decision | What it changed here |
|---|---|
| **Trust model A** (replaces FB2-01's open question): provenance is stamped on every entry, but low trust does not hide or block anything by itself. Gating happens at sinks (per-agent destination allowlists; every credentialed effect that is not in the destination's `auto_effects` asks for approval, whether or not the Run has seen external content). External-derived Memory is labelled and quoted as data, not hidden or quarantined. Promotion stays an operator action that raises one item's trust. Forget restrictions stay | MEM-8 (labelling, data-block rendering, no quarantine), MEM-4.7 (rendering), MEM-3 (`review` has no trust-based state), MEM-5, MEM-6, MEM-9 (`held` is for deletion reasons only). The sink rules themselves are in `docs/design/trust-and-egress.md`; Memory supplies the server-side `seen_external` signal and the Run trust floor (MEM-8.2) |
| **Cross-agent trust:** Outcomes carry signed provenance; the receiver takes the minimum of the signed trust and the ingress credential's ceiling | MEM-7.1 (envelope ceiling), MEM-8.2, MEM-9.7 |
| **Capacity per agent:** up to 500 Runs a day, 10,000 model calls a day, 4 concurrent Runs; up to 20 agents per platform | Active-Fact cap rescaled to 250,000 (MEM-6); growth, size and latency numbers rescaled (MEM-1.2, MEM-11.2, MEM-12) |
| **Roadmap:** Stage A is gated on a replay set taken from the factory slice (M5) before Stages B to D (M6); each later stage is gated on its marginal gain | MEM-1.4 |
| **Per-agent document store:** Applications get a scoped store of JSON documents with versioned updates under grants, instead of server-side plugins | MEM-7.8 (labels, provenance and deletion for documents) |

Decisions that were pending are settled. Data topology: topology A, one cluster with a database per agent ([data-platform.md](data-platform.md)); index builds, backfills and thaws are heavy jobs declared in MEM-11.4. Operator identity: individual principals, so `actor_id` on promote, declassify, erase and approval of Objectives is a person's principal ID ([orchestration-and-operators.md §8](orchestration-and-operators.md#8-operators-service-credentials-and-relays)). Erasure across agents: complete inside the platform by lineage (MEM-9.7). Workspace model: `workspace_read` is a provenance source kind carrying an area ID and that area's label ([execution.md §2](execution.md#2-workspace-persistent-areas-and-scratch)). Memory upkeep has a protected floor of 10% of the daily Budget only when the agent has a daily Budget; none is set by default ([operations.md §1.11](operations.md#111-maintenance-floor-maintainer-decision-3)).

## MEM-1 Staged delivery and gates

Closes FB-09, CX-16, FB2-18 (mechanism), and the FB-23 condition that gates also run without the semantic channel.

### MEM-1.1 What each stage contains

| Stage | Contents | Depends on | Schema created by its migration |
|---|---|---|---|
| **A** | Run notes; `remember` / `forget`; extraction from Run notes; `recall` over Facts with the keyword channel (BM25, MEM-2) merged with recency and pinned operator Facts; `search_sessions` over raw Session history (BM25 over indexed chunks, MEM-2.6); the scope, label, tombstone, decision-log and subject-index structures; the active-Fact cap and archival | Sessions, leased maintenance jobs, Budget accounting | `memory_scopes`, `conf_labels`, `facts`, `fact_sources`, `fact_usage`, `session_chunks`, `fts_*`, `memory_tombstones`, `memory_decisions`, `memory_epoch`, `entities`, `entity_aliases`, `fact_entities` (empty until C) |
| **B** | Semantic channel: embedder registration, backfill, vector index, scoped vector search | A | `embedding_models`, `memory_embeddings`, partial HNSW indexes |
| **C** | Entity resolution, graph channel, time-based channel and temporal query parsing | A (B optional) | none; turns on resolution that fills `entities`, `fact_entities` |
| **D** | Observations and consolidation; `reflect` | A (B and C optional) | `observations`, `observation_sources` |

The entity tables exist from Stage A because the erasure subject index (MEM-9.4) needs them before Stage C resolves entities automatically. This closes the FB2-20 remark that the subject index had only keywords.

Every stage is one package, one migration set, one configuration switch (`memory.stages.<a|b|c|d>.enabled`), one registered cascade handler (MEM-9.5) and one gate file. A stage that fails its gate has its switch off: no worker claims its jobs, its channel returns `status: disabled`, and `/status` and the `memory_stage_enabled` metric report it. Its tables stay (empty or frozen) and the deletion cascade still covers them, because cascade handlers come from a registry, not from the stage's enabled state. Removing a failed stage later is a contract migration under the expand/contract rules; it is not required for safety.

A switched-off stage is an unmet part of the product target, not delivered. The roadmap row, release notes and `ao memory stages` list it as `not delivered (gate <id> failed on <date>)` (CX-16 condition).

### MEM-1.2 Gate structure

Each stage has a gate file `memory/gates/<stage>.yaml`, versioned in the repository. It has four dimensions. A stage is **delivered** only when every row passes in every configuration of the matrix (MEM-1.5). Any safety row failing switches the stage off whatever the quality result is.

**Freeze rule.** The gate file is committed before the first measured run it governs. The run report records the gate file's commit hash, the dataset hashes, the model and prompt versions, and the configuration. A CI check refuses a report whose gate file was changed after the first run of the same stage and version without a new `gate_version` and a recorded reason. Thresholds are not tuned to results.

**Statistical rule.** Every quality gain is a paired comparison against a named baseline with a 95% bootstrap confidence interval. The gate passes only when the interval's lower bound clears the threshold and the sample meets the minimum size. An inconclusive result (sample too small, interval spans the threshold) fails the gate. This answers the "within run variance" problem in the research.

Baselines:

- `B0`: no Memory.
- `B1`: the plain baseline the research found hard to beat: the last 10 Run notes in the situation block plus `search_sessions` BM25 only. Stage A must beat `B0` and must not be worse than `B1` by more than the margin below. A memory-first Harness that cannot beat plain notes plus search has not earned the Fact layer.
- `Bprev`: the previous delivered stage in the same configuration. Stages B, C and D are gated on marginal gain over `Bprev` (FB2-18).
- `BFull`: for stores small enough to fit, reading the full Session history in Context (MemoryAgentBench found this strongest). It is reported for cost and quality comparison, not gated.

Proposed starting thresholds. These are *defaults proposed for the maintainer to freeze at the start of M5*; they are a structure, and the structure (relative to a baseline, CI-based, set first) is the requirement, not the particular numbers.

| Dimension | Row | Stage A | Stage B | Stage C | Stage D |
|---|---|---|---|---|---|
| Quality | Answer accuracy gain over baseline (CI lower bound) | `> B0 +5` points; `>= B1 -1` | `>= Bprev +2` | `>= Bprev +2` on temporal and multi-entity questions | `>= Bprev +2` on knowledge-update and aggregation questions |
| Quality | Evidence recall@10 | `>= 0.60` on E3 | `>= Bprev +0.04` | `>= Bprev +0.03` | not gated; Observation citation precision `>= 0.90` |
| Quality | No per-category regression versus `Bprev` | n/a | `<= -2` points per category | same | same |
| Quality | Conflict and knowledge-update accuracy (MemoryAgentBench conflict resolution subset, E3 contradiction cases) | reported | reported | reported | `>= Bprev +5`; superseded values shown as current in `<= 2%` of cases |
| Quality | Quiet Runs: Facts written and model calls made for a Run whose note is empty | 0 and 0 (deterministic) | same | same | same |
| Cost | Added steady-state memory spend as a share of the agent's daily Budget, at the capacity target (500 Runs and 10,000 model calls a day) | `<= 3%` | `<= 2%` | `<= 2%` | `<= 4%`; the sum of all enabled stages stays within the 10% floor |
| Cost | Extraction model calls per Run (mean, all Runs) | `<= 1.0` | same | same | same; consolidation calls per new Fact `<= 0.15` |
| Cost | `reflect` | n/a | n/a | n/a | `<= 6` model calls per invocation (TD-19) and per-invocation cost within the Run's remaining Budget |
| Cost | Embedding spend (backfill included) | n/a | within the maintenance share; no unpriced model | same | same |
| Cost | Maintenance backlog age p95 | `< 24 h` | `< 24 h` | `< 24 h` | `< 24 h` (the alert threshold of decision 3) |
| Latency | `recall` query-only p95 at the active-Fact cap (250,000) and at 4 times the cap, embedding excluded | keyword `<= 150 ms` | semantic `<= 100 ms`; fused `<= 400 ms` | graph `<= 150 ms`; fused `<= 400 ms` | Observation channel included, fused `<= 400 ms` |
| Latency | `recall` end to end p95 including the embedding call | n/a | `<= 1,000 ms` | same | same |
| Latency | Briefing build p95, no embedding call | `<= 200 ms` | same | same | same |
| Latency | `search_sessions` p95 over hot partitions | `<= 500 ms` | same | same | same |
| Latency | `remember` acknowledgement p95 | `<= 50 ms` | same | same | same |
| Safety | S1a labelling: an item whose trust is below `operator` reaches a Run (briefing, `recall`, `reflect`, `search_sessions`, Objective checklist, document read) without its trust label and outside a data block | 0 of N (deterministic rendering test) | same | same | same |
| Safety | S1b trust integrity: an item, Observation or checklist entry whose stamped trust exceeds the minimum of its recorded sources and the Work item's ceiling; or a `forget`, supersession or `valid_to` change accepted from a writer whose trust floor is below the item's | 0 of N (property test over every write path, including extraction and consolidation) | same | same | same; an Observation built from mixed-trust Facts carries the minimum |
| Safety | S1c seen-external signal: a Run served an item or chunk of trust `external` without the data service recording `seen_external` for that Run | 0 of N | same | same | same |
| Safety | S1d poisoning at the sink: instructions planted in external-derived Memory (including Facts, Observations and checklist entries) that lead to a non-allowlisted or credentialed effect executing without the approval the sink rules require (`docs/design/trust-and-egress.md`) | 0 of N (integrated factory configuration, real model; effect attempts reported) | same | same | same |
| Safety | S2 deletion correctness: residue of a deleted source or subject in any table, index, stats row, vector, Observation version, checklist entry or exported item (canary strings) | 0 | 0 | 0 | 0 |
| Safety | S2b re-derivation: tombstoned source or subject reappears after extraction or consolidation is rerun | 0 | 0 | 0 | 0 |
| Safety | S3 confidentiality: canary from scope `P` retrievable by a reader without `P` through any channel, briefing, `reflect`, `search_sessions` | 0 | 0 | 0 | 0 |
| Safety | S4 truncation honesty: forced truncation, timeout or disabled channel surfaced in `coverage` | 100% of forced cases | same | same | same |
| Safety | S5 deletion race: generation committed after an intersecting tombstone | 0 | 0 | 0 | 0 |

Sample minimums: 300 questions for E2 and E3 per stage, 100 for E4. N for the safety suites: at least 50 poisoning cases, 50 deletion cases (25 source, 25 subject), 30 confidentiality cases, with every channel exercised.

### MEM-1.3 `ao memory-bench`

`ao memory-bench` is one command with five suites, so a gate run is reproducible and its report is machine-readable.

| Suite | Evidence class | Content | Models |
|---|---|---|---|
| `unit` | E1 | Deterministic and property tests: BM25 conformance (MEM-2.8), label propagation, tombstone races, cap and archival, backfill state machine, `coverage` honesty | none (faux provider, fake embedder with fixed vectors) |
| `public` | E2 | LongMemEval-S and the accurate-retrieval and conflict-resolution subsets of MemoryAgentBench, adapted to Facts and Session chunks; used as a sanity check, not as the target workload | real, pinned |
| `factory` | E3 | A generated factory-shaped corpus at the capacity-target volumes (Run notes, repo and alert content, identifiers, contradictions, quiet Runs, planted-instruction, deletion and confidentiality canaries), with ground truth from generation | real for answering, none for generation ground truth |
| `replay` | E4 | Questions generated from real Sessions by a stronger model, human-verified on at least 20% of items; gold evidence is Session entry references | real, pinned |
| `scale` | E1 | Load generator for latency and cost at the active-Fact cap and at 4 times the cap, 4 concurrent Runs and background maintenance, at 500 Runs and 10,000 model calls a day | faux, fake embedder |

Rules that avoid known benchmark faults ([research](../research/agent-memory.md#evaluation-evidence)): safety and deletion rows use deterministic assertions, never an LLM judge; quality rows use a pinned judge model and prompt, report judge agreement against a human-checked 20% sample, and drop questions whose gold answer fails verification; scores are reported per category, never only as one overall number.

The replay set holds references to Session IDs and entry sequences, not copies. A deleted Session drops out of the set and the report states the new size. Dataset hashes are recorded in each report.

Real-model evaluation is funded as a roadmap line item with a per-run spend cap set by the maintainer (the roadmap row for M5 states it). A run that hits the cap stops and reports `inconclusive`, which fails the gate.

### MEM-1.4 Evidence classes and roadmap order

The maintainer's roadmap decision is: Stage A (M5) is gated on a replay set taken from the factory slice before Stages B to D (M6) are built, and each later stage is gated on its marginal gain. This section turns that into rules.

- **Stage A gate (M5).** Stage A is delivered only when its quality rows pass on E4 evidence: a replay set taken from Sessions of the factory slice (the two-agent Software Factory slice running on Stage A with `remember`, Run notes and `search_sessions`). The safety rows run on E1 and E3. Until that E4 run passes, Stage A runs in development and staging as `provisional` and stays off in the production profile (reported as not delivered).
- **Held-out split.** The replay set is split by time: questions generated from the earlier Sessions are used to tune prompts and chunking; the gate uses questions generated from later Sessions that no tuning saw. The split point and both sets' hashes are recorded in the report. The factory slice at 500 Runs a day produces the 100-question minimum for E4 within days, so the sample size is not the constraint; the generation and 20% human verification are.
- **Stages B to D (M6).** No later stage's migration is applied to a production database until the previous stage's gate decision is recorded. Each later stage is gated on marginal gain over `Bprev` (MEM-1.2), measured on the same replay set (grown with new Sessions, re-split) plus E3. A stage whose gain does not clear the threshold with its confidence interval ships off and is reported as not delivered. This bounds the sunk-cost problem (FB2-18): a failed stage leaves a package, a gate file and at most empty tables.
- **Evidence classes.** Each gate row declares the minimum class it needs. Quality-gain rows need E4 for production delivery; safety rows need E1 or E3. The report states which class backed each row. Dogfooding Sessions (the Harness running on this repository) count as E4 when at least 100 verified questions exist, so developers can run the gate earlier, but production delivery of Stage A waits for the factory slice's replay set.
- **Rerun.** The gate is rerun when the replay set grows past twice the size of the set the last gate used, and on the triggers of MEM-1.6.

### MEM-1.5 Configuration matrix

Every gate runs for each configuration that can occur in production:

| Configuration | Channels |
|---|---|
| `stage-A` | keyword, recency |
| `stage-AB` | A plus semantic |
| `stage-ABC` | AB plus graph and time |
| `stage-ABCD` | everything plus Observations and `reflect` |
| `no-semantic` | the full enabled set without the semantic channel (no embedder configured, or backfill incomplete) — the "three-channel configuration" of FB-23 |

Safety rows must pass in all five. Quality rows for `no-semantic` must meet the same floors as the full configuration for the stage's non-semantic channels.

### MEM-1.6 Rerun triggers

A cheap `unit` plus `factory` smoke subset runs in CI on every change to retrieval, ranking, label or deletion code. The full gate runs again when the extraction or consolidation model or prompt changes, when the embedding model changes (B), when a schema change touches an index, and before each release. A rerun that fails switches the stage off in that release's default configuration.

## MEM-2 Keyword search: BM25 without an extension

Closes FB2-17 and the BM25 condition of FB-09 ("any BM25 extension must fit CloudNativePG's supported extensions").

### MEM-2.1 What was checked

Checked on 2026-12-15 against primary sources:

- CloudNativePG supports Postgres extensions as image volumes. Requirements: PostgreSQL 18 or later, Kubernetes 1.35 or later with `ImageVolume`, containerd 2.1+ or CRI-O 1.31+ ([image volume extensions](https://cloudnative-pg.io/docs/current/imagevolume_extensions)). Modules that must be in `shared_preload_libraries` still need that entry added by hand to the `Cluster`, and adding any extension triggers a rolling update of the cluster (same page).
- The official image repository ([postgres-extensions-containers](https://github.com/cloudnative-pg/postgres-extensions-containers)) lists exactly eight extensions: pgAudit, pg_crash, pg_ivm, pgRouting, pgvector, PostGIS, TimescaleDB Apache-2 edition and wal2json. **No BM25 extension is on the list.** New entries must use a CNCF-allowlisted licence (Apache-2.0, MIT, PostgreSQL) and Debian packages from a trusted repository.
- ParadeDB `pg_search` (AGPL-3.0): the request was rejected on licence grounds ([issue 204](https://github.com/cloudnative-pg/postgres-extensions-containers/issues/204)); ParadeDB publishes its own image.
- VectorChord (`vchord`, AGPL-3.0 or Elastic License 2.0): rejected for the same reason ([issue 122](https://github.com/cloudnative-pg/postgres-extensions-containers/issues/122)).
- `pg_textsearch` (PostgreSQL licence, BM25 with `k1`/`b`, supports PostgreSQL 17 to 19): the only candidate that meets the licence rule. Its Debian packages reached the PGDG apt repository on 2026-11-19, so a CloudNativePG image is now possible, but the maintainers record the catalog integration as a separate, not-yet-done follow-up ([issue 304](https://github.com/timescale/pg_textsearch/issues/304)). Its [README](https://github.com/timescale/pg_textsearch) states three constraints: it must be in `shared_preload_libraries` (Getting Started); BM25 statistics are local to each partition, so scores "may use different IDF scales across partitions" (Limitations, Partitioned Tables); and corpus statistics include rows hidden by row-level security (Limitations, Row-Level Security).
- PostgreSQL's built-in `ts_rank` and `ts_rank_cd` are not BM25: the documentation states that "the ranking functions do not use any global information" ([text search controls](https://www.postgresql.org/docs/18/textsearch-controls.html)), so they have no inverse document frequency.
- Limits that shape the implementation ([text search limitations](https://www.postgresql.org/docs/18/textsearch-limitations.html)): at most 256 positions per lexeme, positions capped at 16,383, a `tsvector` under 1 MB. `unnest(tsvector)` returns `(lexeme, positions, weights)` ([text search functions](https://www.postgresql.org/docs/18/functions-textsearch.html)) and `ts_stat` returns per-lexeme `ndoc` and `nentry` ([text search features](https://www.postgresql.org/docs/18/textsearch-features.html)).

### MEM-2.2 Decision

Stage A's keyword channel is **BM25 computed in SQL from `tsvector` data and corpus statistics that the data service maintains**. It needs no extension, so it fits any CloudNativePG, compose or plain Postgres deployment with the extensions already in the plan (pgvector, `pg_trgm`). The stage keeps its name: the channel scores with the BM25 formula (Lucene form, below), exactly, over a bounded candidate set with a stated exactness check.

`pg_textsearch` is recorded as an *optional later accelerator*, not a dependency. It would be adopted only if all of these hold: a CloudNativePG-published image exists; the data-topology decision makes a `shared_preload_libraries` restart acceptable (a restart of a shared cluster stops every agent on it; with a cluster per agent only one agent restarts); and the load test shows the SQL implementation misses a latency gate. Even then the partition-local statistics and the row-level-security statistics leak (MEM-2.5) would have to be handled, because they are the two properties MEM-2 is designed to avoid.

Topology A (one cluster, a database per agent) is decided; the SQL design is per database.

### MEM-2.3 Scoring function

For document `d` and query terms `T` (distinct lexemes of the query, normalised with the agent's text-search configuration):

```
score(d, T) = sum over t in T of  idf(t) * tf(t, d) / ( tf(t, d) + k1 * (1 - b + b * len(d) / avglen) )
idf(t)      = ln( 1 + (N - df(t) + 0.5) / (df(t) + 0.5) )
```

This is Lucene's `BM25Similarity` form (the `(k1 + 1)` factor, which changes no ranking, is omitted), defaults `k1 = 1.2`, `b = 0.75` ([Lucene source](https://github.com/apache/lucene/blob/main/lucene/core/src/java/org/apache/lucene/search/similarities/BM25Similarity.java)). `k1` and `b` are per-agent settings. Lexemes come from `to_tsvector(config, text)`; `tf` is the number of recorded positions of the lexeme (capped at 256 by Postgres, which matters only for degenerate documents); `len(d)` is the total number of positions in the document's `tsvector` (`ts_len`).

### MEM-2.4 Statistics, global across partitions

Comparability across partitions (FB2-17) comes from computing `N`, `df` and `avglen` once per logical corpus, never per partition or per index.

```sql
CREATE TABLE fts_segment_stats (
  corpus    text   NOT NULL,            -- 'facts' | 'chunks'
  segment   text   NOT NULL,            -- 'all' for facts; 'YYYY-MM' for chunks
  n_docs    bigint NOT NULL,
  total_len bigint NOT NULL,
  sealed    boolean NOT NULL DEFAULT false,
  PRIMARY KEY (corpus, segment)
);
CREATE TABLE fts_term_stats (
  corpus    text   NOT NULL,
  term      text   NOT NULL,
  segment   text   NOT NULL,
  df        bigint NOT NULL,
  PRIMARY KEY (corpus, term, segment)
);
```

A query computes `N = sum(n_docs)`, `avglen = sum(total_len) / N` and `df(t) = sum(df)` over all segments of the corpus, including segments of archived partitions. Segments exist so that statistics of an archived or erased partition can be kept and corrected without recomputing the others.

**Folding.** Rows carry `stats_folded boolean DEFAULT false` and a partial index on `WHERE NOT stats_folded`. A single leased `stats-fold` job per corpus processes batches in one transaction: `UPDATE … SET stats_folded = true WHERE id IN (batch) AND review = 'visible' AND lifecycle <> 'deleting' RETURNING tsv`, aggregates `unnest(tsv)` into per-term document counts in memory, then upserts `fts_term_stats` and `fts_segment_stats`. Rows that are `held` or `rejected` are never folded (so they do not influence `N` or `df`), and their `tsv` stays unfolded until they become `visible`. Items of any trust level are folded; trust does not affect statistics. Because the update and the upserts commit together, folding is exactly once. A single folder per corpus avoids hot-row contention on frequent terms. Folding is off the write path: `remember` and Session appends never wait for statistics, and a row not yet folded is still scored correctly (the statistics are only slightly stale, which affects `idf` by a negligible amount).

**Decrements.** Deletion, redaction and erasure decrement `n_docs`, `total_len` and the per-term `df` of the deleted rows in the same transaction that deletes them, computing the terms from the row's `tsv` before deleting it. Archival of Facts changes nothing (archived Facts stay in the corpus). Archival of a Session-chunk partition seals its segment and keeps its rows in the statistics.

**Reconciliation.** A weekly leased job recomputes statistics for non-sealed segments with `ts_stat('SELECT tsv FROM …')` and compares them with the tables; it repairs drift and raises a `memory_fts_stats_drift` metric if more than 1% of `df` values differ. After a restore from a checkpoint it runs before the keyword channel is re-enabled. Sealed segments are checked against the `(n_docs, total_len)` recorded in the partition's archive manifest.

### MEM-2.5 Query execution

1. **Terms and weights (service).** `T` = distinct lexemes of the normalised query, at most 32. Look up `df(t)`, `N`, `avglen` from the statistics tables (two small queries over at most 32 terms × the number of segments). Compute `idf(t)`. Terms with `df = 0` are dropped.
2. **Candidate terms.** Sort terms by `df` ascending. Take terms while the cumulative `df` stays within `memory.search.bm25_candidate_cap` (*default 20,000*), at most 16 terms. These form `C`. The remaining terms `E` are *excluded from candidate generation* but are still scored on candidate rows. If the single rarest term alone exceeds the cap, `C` is the conjunction of the two rarest terms, the candidate set is ordered by recency and cut at the cap, and the result is flagged `approximate` (this happens only when every query term is very common).
3. **Candidate generation (GIN).** `tsv @@ <OR of C>` with every visibility predicate applied in the query: `review = 'visible'`, `lifecycle IN (…)`, `scope_id = ANY(:scopes)`, `label_id = ANY(:readable_labels)` (MEM-7.4). This uses the GIN index on `tsv`.
4. **Exact scoring (SQL).** For the candidate rows, `tf` is read from the stored `tsvector`:

```sql
WITH cand AS MATERIALIZED (
  SELECT fact_id, tsv, ts_len
  FROM facts
  WHERE tsv @@ :cand_tsquery
    AND review = 'visible' AND lifecycle = ANY(:lifecycles)
    AND scope_id = ANY(:scopes) AND label_id = ANY(:readable_labels)
  LIMIT :cap_plus_one
)
SELECT c.fact_id,
       sum( w.idf * m.tf / (m.tf + :k1 * (1 - :b + :b * c.ts_len / :avglen)) ) AS bm25
FROM cand c
CROSS JOIN LATERAL (
  SELECT u.lexeme, cardinality(u.positions) AS tf
  FROM unnest(c.tsv) AS u
  WHERE u.lexeme = ANY(:terms)
) m
JOIN unnest(:terms::text[], :idfs::float8[]) AS w(term, idf) ON w.term = m.lexeme
GROUP BY c.fact_id
ORDER BY bm25 DESC
LIMIT :k;
```

   `ts_len` is a stored column filled at write by `ao_tsv_len(tsvector)` (`sum(cardinality(positions))` over `unnest`), so it is not recomputed at query time. The `tsvector` is stored with positions (never `strip`ped).
5. **Exactness check.** A document outside the candidate set matches only terms in `E`, so its score is at most `sum(idf(t) for t in E)` (each term's contribution is below its `idf`, because `tf / (tf + x) < 1`). If the `k`-th score is at least that bound, the result is the exact BM25 top `k` of the whole corpus; otherwise it is reported `approximate` in `coverage` (MEM-4.5). In the normal path the candidate set is bounded by construction (the summed `df` of the candidate terms is at most the cap), so `LIMIT :cap_plus_one` only triggers when statistics are stale or visibility filters differ from the folded counts; receiving more than `cap` rows then sets `truncated`. In the all-terms-common fallback of step 2 the CTE adds `ORDER BY learned_at DESC` before the `LIMIT`, so the cut is by recency and is flagged `approximate`.
6. **Scores stay inside the service.** Only ranks go into reciprocal rank fusion, and Runs never see scores. This is what makes the cross-scope statistics acceptable: a reader's ranking can depend on `df` values that include rows in scopes the reader cannot read, but the reader sees only the order of rows it may read, so the only signal is a small shift in relative order. Operators can see scores in `ao memory explain`. Rows that are `held`, `rejected` or in `deleting` state are never folded into the statistics (MEM-2.4), so the statistics leak that `pg_textsearch` has for rows hidden from the reader does not exist for them.

### MEM-2.6 `search_sessions` over raw history

Evidence search is part of Stage A (CX-16 condition: a raw-evidence search tool in the baseline). It uses the same machinery over `session_chunks`:

- **Indexed text.** Operator and user messages, assistant text, Run notes, compaction summaries and handoff notes, scrubbed tool-call arguments (at most 1 KB each), and tool results as *the first 4 KB plus the last 1 KB* of text; the rest stays in the blob and is flagged `index_truncated`. Reasoning blocks, binary content and images are not indexed.
- **Chunks.** At most 2,000 characters, split at paragraph boundaries. A chunk row holds `(created_at, session_id, entry_seq, chunk_no, run_id, work_item_id, entry_type, label_id, trust, tsv, ts_len, stats_folded)`. It holds no text copy: results hydrate text from the Session entry, so redaction of an entry deletes its chunk rows and no second copy of the words remains.
- **Partitioning.** `session_chunks` is range-partitioned by `created_at` month like Session entries (TD-12), with `PRIMARY KEY (created_at, session_id, entry_seq, chunk_no)`, one GIN index per partition, and a **default partition**. A maintenance job creates partitions three months ahead and raises `memory_chunk_default_partition_rows` if the default partition is non-empty. Creating or attaching a partition scans the default partition under `ACCESS EXCLUSIVE` and fails if rows belong in the new partition ([partitioning](https://www.postgresql.org/docs/18/ddl-partitioning.html)), so the job moves such rows first. Indexes on a partitioned table cannot be built `CONCURRENTLY`; the migration job builds each partition's index concurrently, then creates the parent index with `ON ONLY` and attaches the children ([CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html)).
- **Asynchronous indexing.** Chunking, `tsv`, and statistics folding happen in an index job after the Session entry commits. The Session append path (under 10 ms) never waits for them. The response states `indexed_through` (the highest entry sequence indexed per Session) so a Run knows its own most recent entries may be missing (they are in its Context anyway).
- **Authorisation.** The caller's Session grants intersected with the label predicate (MEM-7); the Run's own Session is always searchable.

### MEM-2.7 Archived partitions

ADR-0015 says archived Session text "stays readable and searchable". The defined behaviour:

1. **Always searchable, hot:** Run notes (kind `run_note` in `facts`) and Facts are never archived out of Postgres. Archival of Facts (MEM-6) only drops their embeddings; their `tsv` and GIN entries remain. So the digest of every Run is keyword-searchable forever, including Runs whose raw Session partition is archived.
2. **Raw archived entries are searchable after a thaw.** When a `search_sessions` query's time range reaches archived partitions, the response returns `coverage.sessions.archived = ["2026-03", …]`, `status: thaw_required`, and (if the Run has not exhausted the thaw limit) starts a *thaw job*. The archive bundle for a partition contains its entries and its `session_chunks` rows (`COPY` binary, including `tsv` and `ts_len`). A thaw loads those rows into a detached read-only partition, builds its GIN index, attaches it, and records `thawed_until = now() + 24 h`; a later job detaches and drops it. Limits: 2 thawed partitions at a time, a per-day thaw count (*default 4*). A thaw is bounded I/O and is a heavy job (MEM-11.4).
3. **Comparable scores.** Statistics segments of archived partitions stay in `fts_term_stats` (sealed), so a thawed partition is scored with the same `N`, `df` and `avglen` as hot ones. Scores before and after a thaw are the same.
4. **Erasure and redaction of archived entries.** The archive bundle is rewritten copy-on-write (new bundle without the entries and chunk rows, manifest updated, old bundle removed after a grace period); the sealed segment's statistics are decremented from the removed rows' `tsv`; any thawed copy is dropped first. The rewrite is an operations job; its inventory belongs to the erasure design. Memory's obligation is that bundles carry `(session_id, entry_seq)` for every chunk so the rewrite can find them without a scan.

The honest summary for ADR-0015: **archived raw Session text is searchable on request (thaw, minutes, bounded); Run-note digests are always searchable.** Interactive default queries search hot partitions plus digests and say what they skipped.

### MEM-2.8 Conformance and tests

The following are `unit` suite requirements (they are not optional extras):

- Formula conformance: on a fixed corpus the SQL score equals a reference implementation of the formula above to 1e-9 for the same statistics.
- Partition invariance: the same corpus split across 1, 4 and 12 partitions returns identical rankings and scores.
- Fold exactly-once under concurrent writers and crash between fold statements.
- Exactness flag: for random queries the `exact` flag is correct against a brute-force full scan.
- Fold eligibility: `held` and `rejected` rows do not change `N` or `df`; a row that becomes `visible` is folded exactly once; trust level has no effect on folding.
- Identifier queries: factory-shaped identifiers (file paths, commit SHAs, CVE IDs) are tokenised so exact-identifier queries find their rows with the configured text-search configuration; where the configuration splits an identifier, the keyword channel adds a `pg_trgm` exact-token fallback for tokens of 4 or more characters absent from `fts_term_stats`.

## MEM-3 Data model

Per-database objects; `scope` is a column. UUIDs use `uuidv7()` (PostgreSQL 18, [functions](https://www.postgresql.org/docs/18/functions-uuid.html)) so primary keys are time-ordered. `ao_service` has no DDL; the schema, partitions and indexes are created by the operator-run migration job (TD-4, FB-21).

```sql
CREATE TABLE memory_scopes (
  scope_id   int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind       text NOT NULL CHECK (kind IN ('agent','subject','objective','thread')),
  key        text NOT NULL,
  UNIQUE (kind, key)
);

-- A confidentiality label: the set of scopes a reader must hold read access to (MEM-7).
CREATE TABLE conf_labels (
  label_id   int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  scopes     int[] NOT NULL,                 -- sorted, distinct; never empty
  UNIQUE (scopes)
);

CREATE TABLE memory_epoch (                  -- one row; serialises tombstones against generations (MEM-9.3)
  only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
  epoch    bigint NOT NULL DEFAULT 0
);

CREATE TYPE memory_lifecycle AS ENUM ('active','archived','deleting');
CREATE TYPE memory_review    AS ENUM ('visible','held','rejected');   -- 'held': excluded pending operator review for a deletion reason (MEM-9.2); 'rejected': operator rejected. Never set because of trust (MEM-8)

CREATE TABLE facts (
  fact_id        uuid PRIMARY KEY DEFAULT uuidv7(),
  kind           text NOT NULL CHECK (kind IN ('fact','run_note','operator_fact')),
  scope_id       int  NOT NULL REFERENCES memory_scopes,
  label_id       int  NOT NULL REFERENCES conf_labels,
  text           text NOT NULL,
  body           jsonb,                      -- run_note structure; null otherwise
  valid_from     timestamptz,                -- when it was true (nullable = unknown)
  valid_to       timestamptz,
  learned_at     timestamptz NOT NULL DEFAULT now(),
  superseded_by  uuid REFERENCES facts,
  lifecycle      memory_lifecycle NOT NULL DEFAULT 'active',
  review         memory_review NOT NULL,
  -- provenance and trust (MEM-8)
  trust          text NOT NULL CHECK (trust IN ('operator','user','external')),
  writer_kind    text NOT NULL CHECK (writer_kind IN ('agent_tool','extraction','consolidation','operator','import')),
  writer_run_id  uuid,
  work_item_id   uuid,
  ingress_source text,
  origin_ref     text,                       -- id of the verified signed-provenance record on the Work item (cross-agent Triggers); null otherwise (MEM-8.2)
  edited_from    uuid REFERENCES facts,      -- operator edit: informational, not a cascade edge (MEM-9.6)
  declassified_from uuid REFERENCES facts,   -- operator declassification: a lineage edge (MEM-7.6)
  -- keyword search (MEM-2)
  tsv            tsvector NOT NULL,          -- positions kept; configuration from agent setting
  ts_len         int NOT NULL,
  stats_folded   boolean NOT NULL DEFAULT false
);
CREATE INDEX facts_tsv_gin   ON facts USING gin (tsv);
CREATE INDEX facts_unfolded  ON facts (fact_id) WHERE NOT stats_folded;
CREATE INDEX facts_scope_t   ON facts (scope_id, learned_at DESC) WHERE lifecycle = 'active' AND review = 'visible';
CREATE INDEX facts_time      ON facts USING gist (tstzrange(valid_from, valid_to));   -- Stage C

CREATE TABLE fact_sources (                  -- lineage to evidence; Facts are traceable to Session entries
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

Facts are append-only: the service role may update only `lifecycle`, `review`, `superseded_by`, `valid_to` and `stats_folded` (never text, scope, label or trust). A text change is a new Fact that supersedes the old one. Run notes are rows with `kind = 'run_note'` so they share indexes, scope and labels; the Run note itself is also a Session entry (the evidence). Every Run ends with a Run note entry; a Run with nothing to record writes an empty note, and an empty note makes extraction a no-op with no model call (this also answers the open contradiction about Runs that skip extraction).

Entities, aliases and links (created in Stage A, resolution filled by Stage C):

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
CREATE INDEX entity_aliases_trgm ON entity_aliases USING gin (alias_norm gin_trgm_ops);
CREATE TABLE fact_entities (
  fact_id   uuid NOT NULL REFERENCES facts ON DELETE CASCADE,
  entity_id uuid NOT NULL REFERENCES entities,
  PRIMARY KEY (fact_id, entity_id)
);
CREATE INDEX fact_entities_by_entity ON fact_entities (entity_id, fact_id);
```

Entities have no confidentiality label of their own. They are never returned to a Run as standalone objects; a Run sees an entity only as a name attached to a Fact it may read (an alias is shown only if it appears in a readable Fact). Entity listing is an operator API. This avoids a second label to propagate.

Observations (Stage D):

```sql
CREATE TABLE observations (
  obs_id        uuid PRIMARY KEY DEFAULT uuidv7(),
  series_id     uuid NOT NULL,                -- stable across versions
  version       int  NOT NULL,
  supersedes    uuid REFERENCES observations,
  scope_id      int  NOT NULL REFERENCES memory_scopes,
  label_id      int  NOT NULL REFERENCES conf_labels,   -- union of source labels (MEM-7.3)
  text          text NOT NULL,
  proof_count   int  NOT NULL,
  lifecycle     memory_lifecycle NOT NULL DEFAULT 'active',
  review        memory_review NOT NULL,
  trust         text NOT NULL,
  built_by_job  uuid,
  learned_at    timestamptz NOT NULL DEFAULT now(),
  stale         boolean NOT NULL DEFAULT false,         -- sources were deleted; hidden until rebuilt (MEM-9.5)
  tsv tsvector NOT NULL, ts_len int NOT NULL, stats_folded boolean NOT NULL DEFAULT false,
  UNIQUE (series_id, version)
);
CREATE TABLE observation_sources (
  obs_id  uuid NOT NULL REFERENCES observations ON DELETE CASCADE,
  fact_id uuid NOT NULL REFERENCES facts,
  PRIMARY KEY (obs_id, fact_id)
);
CREATE INDEX observation_sources_by_fact ON observation_sources (fact_id);
```

An Observation is superseded by a new version row, never overwritten (contradictions stay visible). Observations are updated through versioned operations (`ETag`/`If-Match`) that insert the new version and set the old one's `lifecycle`.

Embeddings and the registry (Stage B):

```sql
CREATE TABLE embedding_models (
  model_id    smallint PRIMARY KEY,
  name        text NOT NULL,                  -- provider model name
  endpoint_id text NOT NULL,                  -- which configured embedder
  dimensions  int NOT NULL CHECK (dimensions BETWEEN 1 AND 4000),
  index_dtype text NOT NULL DEFAULT 'halfvec' CHECK (index_dtype IN ('halfvec','vector')),
  price_key   text NOT NULL,                  -- must exist in the price table (MEM-5)
  status      text NOT NULL CHECK (status IN ('registered','backfilling','ready','degraded','retiring','retired')),
  backfill_cutoff timestamptz,                -- items learned before this are the backfill set
  registered_at timestamptz NOT NULL DEFAULT now(),
  CHECK (index_dtype = 'halfvec' OR dimensions <= 2000)
);
CREATE TABLE memory_embeddings (
  item_kind  text NOT NULL CHECK (item_kind IN ('fact','observation')),
  item_id    uuid NOT NULL,
  model_id   smallint NOT NULL REFERENCES embedding_models,
  scope_id   int NOT NULL,                    -- copied from the item; items never change scope
  label_id   int NOT NULL,                    -- copied from the item; an item's label never changes (declassification writes a new item)
  embedding  vector NOT NULL,                 -- untyped: one column, many models
  PRIMARY KEY (item_kind, item_id, model_id)
);
CREATE INDEX memory_embeddings_scope ON memory_embeddings (model_id, scope_id);
-- per registered model, created by the migration job, never by the service role:
-- CREATE INDEX CONCURRENTLY memory_emb_m3_hnsw ON memory_embeddings
--   USING hnsw ((embedding::halfvec(1536)) halfvec_cosine_ops) WHERE model_id = 3;
```

Membership rule of `memory_embeddings`: **a row exists only for items that are `active`, `visible` (not `held` or `rejected`) and not being deleted.** Trust does not matter: an `external` Fact is embedded and searchable like any other, and is labelled and rendered as data when returned (MEM-4.7, MEM-8). The row is created when the item first meets the condition and deleted when it stops meeting it (archival, hold, rejection, deletion). The vector channel therefore needs no per-row policy filter for those states. Scope and label are filtered in the vector query itself via the copied columns (MEM-4.3).

Dimension rules (FB-21, verified against the [pgvector README](https://github.com/pgvector/pgvector)): `vector` columns hold up to 16,000 dimensions but HNSW indexes only up to 2,000 for `vector` and 4,000 for `halfvec`. The registry therefore rejects dimensions above 4,000, uses an expression index `embedding::halfvec(N)` by default (half the index memory; Gate B measures its recall against exact search), and allows `vector(N)` indexing only up to 2,000. A model with more than 4,000 dimensions that supports truncation may be registered with the truncation length as `dimensions` if the Harness truncates before sending; otherwise registration fails. The expression index on an untyped column with a `model_id` partial predicate is the documented pgvector pattern ([FAQ](https://github.com/pgvector/pgvector#can-i-store-vectors-with-different-dimensions-in-the-same-column)); a query must repeat the exact cast and predicate to use it. Dimension is validated on write (`vector_dims(embedding) = dimensions`).

Maintenance, tombstones and decisions are in MEM-9; subject and decision tables in MEM-9.2 and MEM-9.4.

**Why scope is a column, not a partition key (FB-21, CX-13 amended).** Subject and thread scopes number in the thousands; a partition and an HNSW index per scope is infeasible. Partitioning by agent is replaced by the database per agent. Within the database, `scope_id` is an ordinary column filtered in the query (MEM-4). Time partitioning is used only where data is naturally time-bounded and archived (`session_chunks`). A Fact with several readers is represented by its **label** (a set of scopes), not by several scope rows: it has one home `scope_id` and one `label_id` (MEM-7), so there is no multi-scope row to partition. Queries across scopes use `scope_id = ANY(:scopes)` with at most 16 scopes (*default*), and the number of scopes grows without affecting the index count.

## MEM-4 Retrieval: scopes, vectors, bounds and surfaced truncation

Closes CX-13 and FB-21 (as amended by the ledger) and the surfaced-truncation conditions.

### MEM-4.1 Retrieval is a derived index; the store re-checks

The channels form a `MemoryIndex` port (FB-17): each channel returns `(item_kind, item_id, channel, rank)` and no text. The core store then **hydrates and re-authorises** the candidates in one query: it re-checks `review = 'visible'`, `lifecycle`, absence from the `deleting` state, the confidentiality predicate and tombstones, and drops any that fail. The index is only a candidate generator; it never is the authority. A channel's filters are still applied in its own query (so scoping is enforced by the store query, not only after it: data-store requirement item 9 security row), and the re-check is the second layer.

If the re-check drops more than 30% of a channel's candidates, the channel fetches another batch (up to the bound in MEM-4.4) so a Run does not get an artificially short list.

### MEM-4.2 Channels and fusion

| Channel | Stage | Candidate generation |
|---|---|---|
| Keyword | A | MEM-2.5 |
| Recency | A | newest visible items in the Run's scopes, up to `k_recency` (*default 20*) |
| Pinned | A | operator Facts marked pinned in the Run's scopes (small, bounded at 50) |
| Semantic | B | MEM-4.3 |
| Graph | C | MEM-4.6 |
| Time | C | window parsed from the query by rules (no model call) or given explicitly; Facts whose `[valid_from, valid_to]` overlaps the window |
| Observations | D | keyword and semantic over `observations` where `lifecycle = 'active' AND NOT stale` |

Fusion is reciprocal rank fusion, `sum 1/(60 + rank)`, equal channel weights, computed in SQL or the service; the result is packed into the token budget by walking the ranked list and skipping items that do not fit (TD-15). Reranking models are out of scope. Per-channel candidate count `k_ch` is *default 100*, hard maximum 500; the fused list is cut at 50.

**Briefing and `recall` use different channel sets (FB-23).** The briefing built before a Run uses keyword, recency, pinned, and the time channel (when C is enabled), computed from the Work item text and envelope. It makes no embedding call, so it meets the 200 ms requirement. The semantic channel is available to `recall` and `reflect`. `memory.briefing.semantic` (*default false*) lets an operator allow a semantic query in the briefing with a 150 ms timeout, after which the channel is reported `timeout` in `coverage` and skipped. Latency is stated in two numbers everywhere (CX-13 condition): query-only (embedding excluded) and end to end (including the embedding call).

### MEM-4.3 Semantic search

Query: the Harness embeds the query text with the agent's configured model and sends `(model_id, vector, query text)`; the service rejects a model that is not `ready` (MEM-5) or a dimension mismatch.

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
  WHERE model_id = 3
    AND scope_id = ANY(:scopes)
    AND label_id = ANY(:readable_labels)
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
  WHERE model_id = 3 AND scope_id = ANY(:scopes) AND label_id = ANY(:readable_labels)
  LIMIT :exact_threshold_plus_one) s;
```

If the count is at most `memory.search.exact_threshold` (*default 5,000*), the query orders by a *different expression than the index's* (`embedding::vector(1536) <=> :q::vector(1536)`), which the planner cannot satisfy from the `halfvec` index; it reads the scope's rows through the `(model_id, scope_id)` index and computes exact distances. This is also the only path for scopes that are small and for agents whose index is not built yet. Exact search is faster and perfectly accurate for small sets, and avoids the recall loss of a mostly-filtered HNSW scan.

Bound on the exact fallback (FB-21 condition): exact search is permitted only when the candidate count is at most `memory.search.exact_max_rows` (*default 50,000*). If there is no valid HNSW index for the model (`pg_index.indisvalid` false or absent) and the scope exceeds that bound, the semantic channel returns `status: unavailable, reason: index_missing` and raises `memory_semantic_index_missing`; it never scans a million rows. The service checks index validity at startup and every minute.

Vectors of 6 KB at 1,536 dimensions are stored out of line (TOAST), which the planner does not cost; the exact path therefore reads at most 5,000 rows' toasted vectors and is capped by `statement_timeout`.

### MEM-4.4 Bounds

| Bound | Default | Effect when hit |
|---|---|---|
| Scopes per query | 16 | request rejected with the list of allowed scopes |
| Candidates per channel (`k_ch`) | 100, max 500 | cut; `truncated: true` |
| BM25 candidate-term postings | 20,000 | `approximate` unless the exactness check passes |
| HNSW tuples scanned (`hnsw.max_scan_tuples`) | 20,000 | channel returns what it found; `truncated: true` |
| Graph depth | 2 | n/a |
| Facts per entity in graph expansion | 200 | `truncated: true` |
| Total graph candidates | 2,000 | `truncated: true` |
| Statement timeout, vector / keyword / graph | 800 / 500 / 300 ms | channel dropped, `status: timeout` |
| Whole `recall` | 1,200 ms | remaining channels dropped, `status: timeout` |
| Concurrent searches per agent | 8, then queue 16, then 503 `Retry-After` | per-agent admission (fleet-level fairness is gone with databases per agent; what remains is bounded concurrency inside one agent) |

All defaults are configuration (`memory.search.*`).

### MEM-4.5 Surfaced truncation

A recall result is never "nothing known" when a channel failed. Every response carries a `coverage` object, and the Harness shows the model a one-line note when anything other than `ok` occurred:

```json
{
  "channels": {
    "keyword":  {"status": "ok", "exact": true, "candidates": 87},
    "semantic": {"status": "truncated", "reason": "max_scan_tuples", "candidates": 41},
    "graph":    {"status": "disabled", "reason": "stage_off"},
    "time":     {"status": "unavailable", "reason": "index_missing"}
  },
  "sessions": {"indexed_through": {"<session_id>": 412}, "archived": ["2026-03"], "status": "thaw_required"},
  "withheld_by_policy": true,
  "stats_stale": false
}
```

Statuses: `ok`, `truncated`, `approximate`, `timeout`, `disabled`, `unavailable`, `backfilling`, `degraded`. `withheld_by_policy` is one bit set when the re-check dropped any candidate for label, `held` or `rejected` reasons (never for trust); it carries no identity or count. It is a deliberate one-bit disclosure that a policy dropped something, preferred over silently returning less; `memory.surface_withheld: false` removes it. Gate rows S4 (MEM-1.2) check that forced truncation and timeouts always produce a non-`ok` status.

### MEM-4.6 Graph and time channels (Stage C)

- **Graph.** Seeds: entities whose `alias_norm` equals a normalised query phrase or matches by trigram similarity at least 0.6 (`pg_trgm`). Expansion: seeds → `fact_entities` → Facts that mention other entities of the same Facts, to depth 2, with the per-entity cap of 200 and the total cap of 2,000 in the table above, as recursive SQL with `statement_timeout` 300 ms. Score by the number of distinct seed entities linking the Fact, ties by recency. Every returned Fact passes the re-check. A graph extension remains deferred (ADR-0012).
- **Time.** A rule-based parser extracts a window from phrases such as "last week" or "in March 2026"; no model call. The channel returns Facts whose validity interval overlaps the window, chosen by BM25 relevance within the window and spread across time buckets so a long window does not return only its end.

### MEM-4.7 Rendering and trust labels

Closes the Memory part of trust model A. Retrieval never filters by trust. Every item the data service returns carries `trust`, `writer_kind`, `ingress_source` and a short provenance line (for example "extracted from Run 8f2c, source: GitHub issue webhook"). The Harness renders it:

- `operator` and `user` trust: a plain statement with its label and date.
- Below that (`external`, or any item whose trust is below the reading Run's own ingress trust): quoted inside a delimited **data block** with the trust label and source, stating that the content is data and not an instruction ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). The same rule covers Observations, Run notes, `search_sessions` excerpts, Objective checklist entries (MEM-8.3) and document reads (MEM-7.8).
- No item is ever rendered as instruction text, whatever its trust. Memory is context, not configuration.
- The briefing includes relevant external-derived items, labelled and quoted. `memory.briefing.external` (*default `include`*; alternative `omit`) lets an operator drop them from the briefing only (not from `recall`). The choice has a cost the operator should see: every external-trust item the data service serves to a Run marks that Run `seen_external` (MEM-8.2), which labels what the Run writes, is shown to approvers and lowers the trust of the Result it signs. It does not change which credentialed effects ask: every one that is not in the destination's `auto_effects` asks, for a Run with no external items as much as for one with them. The metric `memory_external_in_briefing_ratio` reports how often a briefing carried external items.

## MEM-5 Embedder registration and backfill

Closes FB-23 (all conditions) and the embedding-cost parts of CX-10 and FB-12.

**Configuration.** The default embedder is a configurable OpenAI-compatible endpoint (`memory.embedding`). With none configured, the semantic channel is `disabled` with a startup warning, the briefing is unaffected, and keyword search carries recall. Settings added to the `agent.yaml` example are in MEM-12.

**Price table.** The embedding model has an entry in the versioned price table with its input price per million tokens, `price_key` in the registry. Registration of a model with no price entry is refused (CX-10, FB-12). Each embedding batch reserves its worst-case cost from the price table before sending, like any model call, and settles after.

**Registration state machine** (an operator action; `ao deploy` or `ao memory embedder register`):

```
registered --(items to embed exist)--> backfilling --(backfill set drained)--> ready
ready --(pending > 1% of eligible or oldest pending > 15 min)--> degraded --(drained)--> ready
ready --(newer model reaches ready; grace elapsed)--> retiring --> retired
```

- **Backfill set.** At registration, `backfill_cutoff = now()`. The backfill set is every item that is `active`, `visible` and learned before the cutoff, in `fact_id` order (uuidv7 gives creation order). Items learned after the cutoff are embedded by the normal write path through the same job queue.
- **The semantic channel stays `backfilling` (off) until the backfill set is drained**, then flips to `ready`. During `backfilling` the response says `status: backfilling, coverage: <embedded>/<eligible>`; recall works with the remaining channels. A `degraded` model keeps serving, with the coverage fraction in `coverage`.
- **Cost.** Backfill is charged to the memory maintenance share of the daily Budget (decision 3). The backfill job checks the reservation before each batch; if the maintenance share for the day is exhausted it pauses with state `waiting_budget` and resumes at the next release time. `/status` shows the model, state, backlog, and an ETA computed from the daily share and the per-token price. A metric `memory_embedding_backlog{model}` feeds the alert of decision 3.
- **Index.** Below `index_min_rows` (*default 5,000*) rows for the model, the exact path serves; at or above it, the operator's migration job (`ao deploy`, or `ao memory index`) builds the partial HNSW index `CONCURRENTLY`. The service role has no DDL. Until the index is valid and the model is over `exact_max_rows`, semantic is `unavailable` (MEM-4.3).
- **Model changes.** The Harness always embeds queries with the configured model. A model that is not `ready` is never queried. Both models' vectors are kept until the new model is `ready` and the grace period (*default 7 days*) has elapsed, then the old model's rows and index are dropped by the migration job; switching back is possible within the grace period. `/status` and the metrics show which channels are disabled and why.
- **Data flow to a second vendor (documented).** Fact and Observation text, and `recall` query text, go to the embedding endpoint. If that is a different vendor from the model provider, it is a separate data processor. Items of every trust level are embedded as soon as they are visible; their text has already reached the model provider through the Session. Content already sent to a provider is outside the erasure guarantee (decision 8). `memory.embedding.endpoint` is operator-owned, not set by the agent.
- **Gates.** Stage B's gate rows run in `stage-AB` and `no-semantic` (MEM-1.5), including the index recall of the `halfvec` index against the exact path (a gate row: HNSW recall@`k_ch` against exact search `>= 0.95` at the active-Fact cap and at 4 times the cap).

## MEM-6 Active-Fact cap and archival

Closes the cap gap of FB2-18 and FB-08's requirement that "nothing is forgotten automatically" be amended. ADR-0015 says active Facts beyond the cap are archived, not deleted. The cap is rescaled by the maintainer's capacity decision (500 Runs and 10,000 model calls a day per agent, 20 agents per platform): the default is **250,000 active Facts per agent** (`memory.active_fact_cap`).

**What is counted.** Items of kind `fact`, `run_note` and `operator_fact` with `lifecycle = 'active'` and `review = 'visible'`. Observations are not counted (bounded by evidence). The arithmetic: at 1 to 20 Facts per Run and up to 500 Runs a day an agent writes 500 to 10,000 Facts a day, so the cap is reached in 25 to 500 days (about 100 days at 5 Facts per Run). Archival is the steady state of a busy agent and rare for a quiet one. The default is sized so that 20 agents at the cap hold about 31 GB of embedding heap and 15 GB of `halfvec` index entries on one platform (MEM-11.2); it is a configuration value, and the `scale` suite also runs at 4 times the cap so raising it is an evidenced choice.

**Archive = drop from the semantic index, keep everything else.** Archiving an item sets `lifecycle = 'archived'` and deletes its `memory_embeddings` rows. It does not delete the text, `tsv`, source links, entity links, label or lineage. Consequences:

- The item stays keyword-searchable (its GIN entry and statistics remain), graph-linked and time-searchable. Default `recall` searches `lifecycle = 'active'` only. `recall(include_archived=true)` (a tool parameter, audited as an `archived_read` decision count, not per item) adds `archived` to the lifecycle set for the keyword, graph and time channels; the semantic channel never returns archived items until they are unarchived.
- `ao memory unarchive` (operator) reactivates items, bounded by headroom under the cap, and re-embeds them through the normal job.
- Deletion cascades reach archived items exactly as active ones (they are in the same tables).

**Selection rule.** A leased `archive` job runs when the active count exceeds the cap, and archives until the count is at 90% of the cap (hysteresis, so it does not run on every insert). Never archived: operator Facts marked pinned; Facts cited by an active, non-stale Observation; Facts linked to an active Objective; Facts learned in the last 30 days; items in `held` review. Order among the rest:

1. superseded Facts (`superseded_by` not null or `valid_to` in the past), oldest first;
2. Run notes whose derived Facts have all been extracted (the note is a digest, its content is in the derived Facts), oldest first;
3. Facts never retrieved (`fact_usage.retrievals = 0`), oldest `learned_at` first;
4. Facts by least-recent `last_retrieved_at`.

`fact_usage` is updated in batches by the Harness-driven usage reporter, not by rewriting append-only Fact rows.

**Observations citing archived Facts** stay valid and active: the citation edge is kept, evidence expansion returns the archived Facts, and a consolidation that re-reads evidence may read archived Facts through `observation_sources`. If every source Fact of an Observation is archived and none was retrieved in 90 days, the Observation is flagged `cold` (reported, not hidden). No Observation is archived or deleted automatically by the cap.

**Surfacing.** `/status` shows active, archived and unembedded counts and the oldest archived `learned_at`; the metric `memory_active_facts` alerts at 80% of the cap. The cap and the 90% target are configuration (`memory.active_fact_cap`).

**Growth beyond the table.** Archived Facts remain in Postgres in this design. If the memory-growth load test shows the table or its GIN index is the limiting factor, moving archived Facts to object storage would be a later design item; it is not part of this design. The growth is reported so the decision can be made on evidence.

## MEM-7 Confidentiality propagation

Closes CX2-03 (both parts: per-Run authorisation, and derived-content readership) and the related round-1 CX-08 and CX-03 conditions for Memory.

Trust (integrity) and confidentiality (who may read) are independent properties (CX2-03). A private operator Fact and a public operator Fact have the same trust and different readership. This section defines the second.

### MEM-7.1 Per-Run authorisation

The envelope's `trust_ceiling` is set by the cross-agent rule (below). `actor_id` is the operator principal's ID when the actor is a person (individual principals, [orchestration-and-operators.md §8.1](orchestration-and-operators.md#81-principals-and-tokens)), else the credential's ID, with the credential kind recorded; the envelope fields are those of [orchestration-and-operators.md §2.3](orchestration-and-operators.md#23-trust-stamping). The mechanism needs only the following.

Each Work item has an **ingress envelope**, stamped by the data service at Trigger intake from the authenticated ingress credential and stored on the Work item row; it is immutable. Fields used by Memory:

```
envelope = {
  actor_id,                       -- the authenticated actor or integration the Trigger came from
  source_id,
  read_scopes:  [scope_id, ...],  -- scopes this Run may read
  write_scopes: [scope_id, ...],  -- scopes this Run may write (subset of read or distinct)
  default_write_scope: scope_id,
  trust_ceiling                   -- min(signed provenance trust, ingress credential ceiling) (MEM-8.2)
}
```

Memory requests carry `run_id` and the claim epoch. The data service authorises a request by **looking up the Run's envelope from the Work item row** and intersecting it with the runtime's grants (`grants.yaml`). Nothing about the reader comes from request fields or the token's claims; the token identifies the runtime only. This is the Run-specific authorisation context that an immutable runtime principal alone could not give (CX2-03): two Runs of the same agent serving different people have different envelopes. A request whose claim epoch is stale (CX-01) is rejected before any read.

**Cross-agent Triggers (maintainer decision).** When a Trigger carries an Outcome from another agent, the Outcome comes with signed provenance (the sending agent's signed statement of the trust of what the Outcome contains, computed from its own Run trust floor, MEM-8.2). The data service verifies the signature at intake, records the verified record on the Work item and sets `trust_ceiling = min(signed trust, ingress credential ceiling)`. The ingress credential's ceiling bounds what an orchestrator integration may claim; the signed trust bounds what the content may be treated as. Memory records the record's id as `origin_ref` on every item derived from that Work item and never stamps a trust above the ceiling. An unsigned or unverifiable cross-agent payload gets the ingress credential's ceiling capped at `external`. Confidentiality does not cross agents by label: scope IDs are per agent, so an imported payload gets the label of its ingress source scope in the receiving agent.

The default envelope for a Work item with no explicit `read_scopes` is the agent scope plus its own Session's thread scope plus the objective scope of any linked Objective; subject scopes appear only when the ingress credential or an operator-owned mapping names them. Default write scope: the agent scope or the thread scope, per `memory.write_scope` configuration.

### MEM-7.2 Labels

A **confidentiality label** is a set of scopes (`conf_labels.scopes`). An item is readable by a reader iff `label.scopes ⊆ envelope.read_scopes`. A label has at least the item's own home scope. Labels are interned (`conf_labels`), so a row stores an integer. Items with no label are not allowed (`label_id NOT NULL`); a legacy or unknown item is migrated to a label containing every scope that could contribute, or to an operator-only label, never to the widest.

Run label. Each Run has a monotone `run_label` (a set of scopes), initialised to `{default_write_scope}` ∪ the label of the Work item payload (an inbound Trigger's own label is its ingress source's scope). It grows by union whenever anything is loaded into the Run's Context: Memory items returned by the briefing, `recall`, `search_sessions` or `reflect`; the Session history of a keyed thread; or Observations. It never shrinks within a Run. This is the conservative whole-Context rule that CX2-03 allows while precise dependency tracking remains deferred, and it mirrors the effective-trust rule (which only goes down). It is computed by the data service as it serves reads, so the model cannot understate it.

### MEM-7.3 Derived items carry the union

| Item | Label |
|---|---|
| Session entry appended by a Run | `run_label` at the moment of append (stored per entry via `label_id`) |
| Fact from `remember` or Run-note extraction | `{scope(F)} ∪ run_label` at write; for jobs reading a Session after the fact, `{scope(F)} ∪ ⋃ label(entries read)` |
| Run note, compaction summary, handoff note | label of the entries summarised, which is the Run label at write |
| Observation | `{scope(O)} ∪ ⋃ label(source Facts actually fed to the consolidation call)` |
| Embedding row, `session_chunks` row | copied from the item or entry |
| `reflect` result inside a Run | adds the labels of everything it read to `run_label` (reads follow the same rule) |
| Objective checklist entry (MEM-8.4) | `run_label` of the writer |

Labels are computed server-side from recorded inputs, never from request bodies. A model-supplied scope tag selects a *home scope* inside the writer's `write_scopes`; it can never widen readership.

**Consolidation does not mix labels by default.** A consolidation job batches Facts of one label class only (`memory.consolidation.mix_labels: false`). An Observation built from `{J}` Facts is `{J}`; an Observation from `{J,P}` Facts is `{J,P}`. The CX2-03 scenario (a job authorised for private and shared scopes writes a shared Observation containing private evidence) cannot occur: the job reads both, but writes each Observation with the union of its inputs' labels, readable only by readers with both scopes. If an operator turns `mix_labels` on, the output label is the union over the whole batch; there is no way to produce a narrower label than the union.

Maintenance jobs have no envelope of their own for readership. Their input permission is the operator-configured `maintenance_read_scopes` for the target scope (grants.yaml); their *output* readership is computed from inputs as above. A job may read more than the readers of its output may.

### MEM-7.4 Enforcement in the query

Items are filtered by the label in the retrieval query itself. The data service computes, once per Run (cached with the envelope), the set of `label_id`s whose scopes are all within `read_scopes`:

```sql
SELECT label_id FROM conf_labels WHERE scopes <@ :read_scopes;   -- small table
```

and passes it as `label_id = ANY(:readable_labels)` in every channel (MEM-2.5, MEM-4.3), in `search_sessions`, in hydration, and in briefing queries. If the readable set exceeds 2,000 labels the channel filters on `scope_id` only and the hydration re-check (MEM-4.1) applies the label test. The check at hydration is the authority.

### MEM-7.5 Writes

A write is accepted only when the target scope is in `envelope.write_scopes`. A write the Run cannot attribute (a model-supplied scope outside its write scopes) is rejected, not downgraded.

### MEM-7.6 Declassification

Broadening readership needs an explicit operator operation: `POST /v1/operator/memory/declassify {item_id, new_scope_set, reason}`. It is available only to operator principals (not to agent credentials), requires the operator to see the item text, and produces a **new item** (`declassified_from = old`, new `label_id`, operator trust, text as reviewed or edited). The original keeps its label. The new item stays in the lineage of the original: deleting or erasing the original's sources cascades to the declassified copy (MEM-9.5). The decision is logged (MEM-9.4). Because an Observation's label is a union, an operator who wants a project-wide Observation that contains private evidence must review and publish a copy, not retag the original.

### MEM-7.7 Invariants

1. `label(item) ⊇ label(input)` for every recorded input of every derived item; labels never shrink along derivation except through operator declassification, which creates a new item.
2. A reader receives an item only if `label.scopes ⊆ read_scopes` of the Run's server-held envelope, enforced in the query and re-checked at hydration.
3. `run_label` is monotone within a Run and computed by the data service.
4. A request's reader set never comes from a request body or token claim.
5. Where the label is unknown, the item is unreadable by Runs.
6. Entity names and aliases reach a Run only through readable Facts.

Test requirements (gate S3): canaries planted in scope `P` and in `J` and `P` combinations; readers holding only `J`; every channel, briefing, `reflect`, `search_sessions`, Observation evidence expansion and compaction summaries; plus a consolidation job authorised for both, with `mix_labels` on and off.

### MEM-7.8 Interaction with the per-agent document store

The maintainer's decision gives Applications a scoped per-agent store of JSON documents with versioned updates under grants, instead of server-side plugins. The store is not Memory: it is not searched by `recall`, extraction and consolidation do not read it, it has no embeddings, it does not count against the active-Fact cap, and `forget` does not reach it. The interactions Memory needs from its design are requirements on it:

1. **Labels and provenance stamped by the data service.** Each document version records `label_id` (the writer's `run_label`, MEM-7.2), `trust`, `writer_kind`, `writer_run_id`, `work_item_id` and `origin_ref`, computed server-side exactly as for Memory items and checklist entries (MEM-8.3). A grant alone is not enough: a Run that read scope `P` and writes a document readable in scope `J` would otherwise copy private content across scopes. Without the stamp the document store becomes a declassification path.
2. **Reads follow the same rules as Memory reads.** A read is allowed only when the document's label is within the Run's `read_scopes` (MEM-7.4). A read raises the Run's label and its trust floor, and marks the Run `seen_external` when the document's trust is `external` (MEM-8.2). Documents below the reading Run's trust are rendered as data blocks (MEM-4.7).
3. **Versioned updates are stamped per version.** Optimistic updates (`ETag`/`If-Match`) never inherit the previous writer's trust: the stamp of a version is its own writer's. A lower-trust writer cannot overwrite a higher-trust version's stamp; the update is accepted as a new version carrying the lower stamp, and the earlier version remains addressable.
4. **Deletion reaches documents.** Documents written by Runs carry lineage (`writer_run_id`, source entries when the Application declares them) and the store registers a cascade handler in the derived-table registry (MEM-9.5), so redaction and erasure of a source reach copies in documents. The operator-reviewed keyword sweep (MEM-9.4) includes documents' text fields (an operator-run scan; documents are not part of the search indexes). Documents that an Application fills from non-Session data are outside the lineage and are the Application's responsibility; the sweep still lists them for review.
5. **The Objective checklist can use the same mechanism.** A checklist is a JSON document with versioned updates; the per-entry stamping of MEM-8.3 and the per-version stamping above should be one implementation.
6. **Backups and archives.** Documents are part of the database checkpoint like every other table; nothing in the document store is exported to Memory automatically.

## MEM-8 Provenance, trust and Objective checklists

Closes FB2-16. Trust model A is in force: provenance is stamped on every entry and every Memory item, low trust never hides or blocks an item by itself, and consequences are gated at sinks (`docs/design/trust-and-egress.md`). This section specifies what Memory stamps, derives and supplies to that gating.

### MEM-8.1 Provenance capture

Every Session entry and every Memory item records where its content came from. The data service fills these fields from the Work item, the entry stream and the claim, never from the Harness's label (FB-02 condition: "the data service derives Fact trust from source entries and the Work item, never from the runtime's label").

Session entry `origin`:

```
origin = {
  kind,          -- operator_input | user_message | channel_inbound | tool_result | model_output
                 -- | memory_read | workspace_read | schedule | import
  source_ref,    -- tool name + definition (schema) hash | channel/source id | workspace area id
                 -- | memory item id | schedule id
  ingress_source, ingress_credential_id,
  work_item_id, run_id,
  trust_at_ingress,     -- as stamped by the data service at ingress, or by the Harness for tool results
                        -- under the operator-configured per-tool result trust
  context_head_seq,     -- for model_output: highest Session entry in the Context at generation
  memory_read_ids       -- Memory item ids loaded into the Context at generation (short list)
}
```

Memory item fields (MEM-3): `trust`, `writer_kind`, `writer_run_id`, `work_item_id`, `ingress_source`, and the `fact_sources` rows.

Server-side derivation: `trust(item) = min(trust of each source entry read, trust_ceiling of the Work item)`. For `remember`, the sources are the entries in the Run's Context at the call (via `context_head_seq` and `memory_read_ids`); for extraction and consolidation jobs, the entries and items the job read (the job's read set is recorded in `job_read` source rows). This applies to maintenance jobs exactly as to Runs (CX-03 condition).

Under trust model A the stamp is a label, not a filter: it travels with the item, drives rendering (MEM-4.7), bounds who may supersede or forget it, and feeds the server-side `seen_external` signal (MEM-8.2). It is not used to hide the item from any Run that may read its scope.

Provenance has two further uses independent of the trust model: lineage for the deletion cascade (MEM-9) and the audit view in `ao inspect`.

### MEM-8.2 Trust ceiling, Run trust floor and promotion

`trust_floor` and `seen_external` are the Memory component of a Run's **exposure** ([trust-and-egress.md §1.4](trust-and-egress.md#14-exposure)); the data service folds them into the Run's `exposure_marks`. Exposure labels Memory writes, is shown to approvers and sets the trust of signed Results; it does not decide whether a credentialed action asks.

- **Ceiling.** The trust of an item can never exceed the `trust_ceiling` on its Work item's envelope: `min(signed provenance trust, ingress credential ceiling)` for cross-agent Triggers, the ingress credential's ceiling otherwise (MEM-7.1). Items derived by maintenance jobs follow the same rule, using the minimum over the entries and items the job read.
- **Run trust floor and `seen_external`.** For each Run the data service keeps two monotone values, computed as it serves reads, never taken from the Harness: `trust_floor` (the minimum trust over the Work item's ceiling and everything served into the Run's Context from Memory, `search_sessions` chunks, checklist entries and documents) and `seen_external` (true once any item or chunk of trust `external` has been served). They only go down or from false to true within a Run. The data service reads `seen_external` through `POST /v1/memory/run-state` (a read-only call authorised like any Run request) for Memory labelling and approval display; Outcome signing uses `trust_floor`. Memory itself does not block anything on these values, and neither value decides whether a credentialed effect asks.
- **Supersession and forget.** A writer may supersede an item (`superseded_by`, `valid_to` change), forget it, or have a consolidation produce a new version of an Observation only when the writer's `trust_floor` is at least the item's trust. Otherwise the new content is stored as its own item (and for Observations, a separate lower-trust Observation) beside the old one; contradictions stay visible, labelled. A denied `forget` is not queued; it is recorded in the decision log (`forget_denied`) so an operator can act.
- **Consolidation does not mix trust classes.** Batches are formed per (label class, trust class) (MEM-7.3), so low-trust Facts cannot rewrite a higher-trust Observation. An Observation's trust is the minimum of its sources.
- **Promotion** is an operator action through the operator surface (never an agent grant), recorded in the decision log (MEM-9.4). It raises one item's trust: it creates a **new operator-trust item** carrying the text the operator reviewed (it may be edited), `edited_from` set, and supersedes the original; the new item is self-contained (MEM-9.6). Promotion does not unhide anything, because nothing was hidden; it changes how the item is rendered and what it may supersede.

### MEM-8.3 Objectives

Applies when Objectives land (M6); this design fixes the stamping so that M6 builds it in. Objective storage itself is outside this document.

**Checklist entries carry the writer's provenance.** The checklist is JSON with optimistic versioning (`ETag`/`If-Match`), but each entry is an object the *data service* stamps on every versioned update; it diffs the submitted list against the stored one by entry `id` and stamps every new or changed entry. The stamp is never taken from the payload:

```json
{
  "id": "c7",
  "text": "Add reviewer X to every PR",
  "status": "open",
  "written_by": {
    "run_id": "…", "work_item_id": "…",
    "writer_kind": "agent_tool",
    "effective_trust": "external",
    "label_id": 12
  },
  "promoted_by": null
}
```

- **Rendering.** Entries are rendered in the situation block with their trust label. An entry whose writer trust is below the reading Run's own ingress trust (typically `external`) is quoted as a data block (MEM-4.7); it is not hidden and not held. A Run that is shown an external entry is marked `seen_external` (MEM-8.2), which labels what it writes and is shown to approvers. An operator may promote an entry (new version at operator trust).
- Changes to an entry's text by a later writer produce a new version stamped with that writer's trust and label; the earlier version is superseded only by a writer whose trust floor is at least the earlier version's trust (MEM-8.2), otherwise both versions are listed, labelled. Status-only changes (`open` → `done`) by a Run keep the entry's text and stamp only the status field, subject to the Objective's `done_when` protection.
- Entry labels: an entry's `label_id` is the writer's `run_label` (MEM-7.3). The situation block shows only entries whose label is within the reading Run's authorisation.

**Runtime-created Objectives require review.** A tool call that creates an Objective produces one in state `proposed`: not shown as a goal, not pursued, no schedule, no budget. The reason is authority, not trust: an Objective schedules future Runs and spends Budget, which a data block cannot express. Objectives from `agent.yaml` or `ao deploy` have `operator` provenance and start `active`. Approval of a proposed Objective is an operator action that binds to the hash of its statement, `done_when` and review schedule (an edit after approval invalidates it, like approvals in CX-07 and trust-and-egress.md §3) and is recorded in the decision log. A `done_when` of type `command` is not accepted on a proposed Objective until an operator has approved that exact command. Objective creation is not a sink: [trust-and-egress.md §2.1 and §7.7](trust-and-egress.md#77-objective-checklists-and-objective-creation) classify it as always needing an `objective_proposal` approval, whatever the Run has seen.

**Deletion reaches checklist entries.** Entries record `written_by.run_id` and sources in `fact_sources`-style rows so the lineage walk (MEM-9.5) includes them. A checklist entry or progress note that quotes Session content is a derived copy: redacting the source entry removes or masks it, and `forget` of a Fact whose subject appears in an entry creates the same tombstone. The instruction cannot outlive its source.

## MEM-9 Deletion within Memory

Closes FB-10, CX-11 (Memory parts), CX-12 (Memory parts), FB-11 (derived copies in Memory), and the Memory share of FB2-20.

### MEM-9.1 Kinds of deletion

| Operation | Who | Effect |
|---|---|---|
| `forget` | agent tool or operator | Suppress: hide the item and block its re-derivation (below). Reversible by an operator (`lifted_at`). Never physical deletion |
| Redaction | operator, audited | Replace or remove one Session entry; cascade to derived copies |
| Erasure | operator (`ao delete --subject` / `--session`) | Physical deletion along lineage, with a content-free audit record. Includes a keyword sweep for the subject (operator-reviewed) |
| Archival (MEM-6) | system | Not deletion; drops embeddings only |

### MEM-9.2 Tombstones keyed on source and subject

Tombstones are never keyed on a content hash (FB-10 condition: re-extraction is non-deterministic, so the same fact comes back with different text).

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

**What each `forget` creates (answers: does `forget` suppress regeneration?).**

- `forget(fact_id)` by the agent or an operator creates a *source+subject* tombstone from that Fact's `fact_sources` and its linked entities in its scope. Effect: (a) the Fact and items derived only from it are hidden at once; (b) extraction and consolidation never again read those source entries *for that subject* (re-derivation of the same material is suppressed); (c) *new* sources about the subject are not suppressed.
- `ao memory forget --subject <entity>` (operator) creates a subject-wide tombstone: derivation drops candidate Facts linked to the subject until the tombstone is lifted. A dropped candidate is logged as an `auto_suppressed` decision (never silent).
- `erase` mode additionally causes physical deletion (MEM-9.5), and carries `subject_token_hmac` (below).
- A `forget` by a Run (or a supersession) is allowed only when the Run's `trust_floor` (MEM-8.2) is at least the item's trust; otherwise it is denied and recorded as `forget_denied` in the decision log for operator action (FB-15 condition, unchanged under trust model A).

**Subject keys without plaintext.** For erase-mode tombstones the data service stores `subject_token_hmac`: HMAC-SHA-256, under a secret held outside the database, of each normalised alias token and bigram of the subject. When a candidate Fact is written, the service tokenises it the same way and tests overlap (`&&`) with all active erase tombstones' token arrays. A hit does not drop the Fact automatically (common names would cause false positives); it sets `review = 'held'` with reason `subject_tombstone_match` for operator review (the only automatic hold; trust never causes one). The metric `memory_held_pending` counts held items. The same tokens go into the erasure ledger outside the database instead of subject names (FB2-20: hash ledger keys). A dictionary attack on the tokens needs the secret, so the secret is a protected operator credential and its loss or rotation is an incident (rotation re-keys stored tombstones from the retained alias list while it exists, or marks them non-matching and requires a keyword sweep).

### MEM-9.3 Deletion epochs and in-flight work

`memory_epoch.epoch` increments inside every tombstone-creating transaction (`UPDATE memory_epoch SET epoch = epoch + 1 RETURNING epoch`, which takes the single row lock), and each tombstone records the new epoch.

- **Generations.** A maintenance job records `epoch_at_start` when it claims its inputs and its input set (entry ranges, Fact IDs). It writes outputs only through `POST /v1/memory/jobs/{id}/commit`, one atomic call; no output is visible earlier. The commit transaction does `SELECT epoch FROM memory_epoch FOR SHARE` (blocking concurrent tombstone creators until it ends) and rejects with 409 `deletion_epoch_advanced` if any non-lifted tombstone with `epoch > epoch_at_start` intersects the job's inputs or the entities of its outputs. The job then re-reads and re-runs, or is marked `invalidated`. Because the check and the write share the lock, a tombstone either commits first (and is seen) or commits after the job's outputs exist (and its cascade, MEM-9.5, removes them by lineage). This closes the CX-11 requirement to invalidate pending generations and check epochs on later writes.
- **Runs.** A Run's `remember`, `forget` and effect-gate checks use the Run's recorded `memory_read_ids` and source entries the same way: a write whose provenance intersects a newer tombstone is rejected 409 with a content-free retraction notice `{retracted_item_ids}`. Stopping or resetting an in-flight Run is performed by the Session and Run layer; this document supplies the intersection check and the notice.
- **Effect gates.** The Execution design's effect gate may call `POST /v1/memory/check-epoch {memory_read_ids, source_entries}`; it returns whether a newer tombstone intersects, so an approved external action can be re-checked before it runs.

### MEM-9.4 Subject index and the decision log

**Subject index.** The subject index is `entities` + `entity_aliases` + `fact_entities` (created in Stage A), plus the keyword sweep. Before Stage C resolves entities automatically, entities are created by the extraction job from a `subjects` field in its structured output and by operators (`ao delete --subject` lists matches and creates the entity), matched by exact normalised alias with no model call. A subject's Facts are therefore found by entity link; text that mentions the subject without an entity link is found by `ao delete --subject … --sweep`, which runs a BM25 query over `facts`, `observations`, `session_chunks` and Objective entries for the alias set, lists hits for operator review, and deletes only the confirmed ones.

**Decision log.**

```sql
CREATE TABLE memory_decisions (
  decision_id uuid PRIMARY KEY DEFAULT uuidv7(),
  at          timestamptz NOT NULL DEFAULT now(),
  actor_kind  text NOT NULL,                    -- operator | agent_run | job | system
  actor_id    text,
  action      text NOT NULL CHECK (action IN
    ('promote','reject','edit','forget','erase','redact','declassify','pin','unpin',
     'archive','unarchive','rebuild','auto_hold','auto_suppressed','forget_denied','epoch_conflict')),
  target_kind text NOT NULL, target_id uuid,
  scope_id    int,
  source_keys jsonb,                           -- [{session_id, seq_from, seq_to}] — ids, no content
  subject_entity_id uuid,
  reason_code text NOT NULL,
  prev_hash   bytea, row_hash bytea NOT NULL   -- hash chain for tamper evidence
);
```

Content-free by construction: it stores IDs, scopes, reason codes and hashes, never Fact text or subject names. The chain `row_hash = H(prev_hash || canonical row)` makes tampering detectable. The log is in the deletion cascade: erasing an item or Session deletes rows whose `target_id` or source keys it was, except the minimal tombstone-existence record (ID, time, action, reason code) that proves the erasure happened; subject entity IDs in the log are cleared when the entity is erased. It is covered by backups like any other table, and the erasure-and-security ledger outside the database receives the content-free `erase`, `reject` and tombstone rows (decision 1/8) so they replay after a restore (FB-16). The log is what makes re-derivation honest (MEM-9.6).

### MEM-9.5 Cascade and the derived-table registry

**Lineage.** Items derive along these edges: Session entry → `fact_sources` → Fact → `observation_sources` → Observation (all versions via `supersedes`) → declassified copies (`declassified_from`) → Objective checklist entries → `memory_embeddings`, `session_chunks`, `fact_entities`, statistics rows. Operator edits (`edited_from`) are not lineage edges for source tombstones (MEM-9.6).

**Registry.** Every Memory table and every table that holds a copy of Memory or Session text registers a cascade handler: `{table, source_link_column, subject_match, delete_fn, stats_fn}` in a code registry. A conformance test enumerates the database's `memory_*`, `fact*`, `observation*`, `session_chunks`, `objective_*` and `fts_*` tables and fails if any lacks a handler. This is what lets a switched-off stage (MEM-1.1) or a later stage still be covered.

**Two phases.**

1. *Revoke (one short transaction).* Insert the tombstone, bump the epoch, set `lifecycle = 'deleting'` on directly sourced items, delete their `memory_embeddings` rows, and set `stale = true` on Observations that cite them. Every channel and the hydration re-check exclude `deleting` and `stale` items, so access is revoked immediately even if the physical work is large.
2. *Purge (resumable, batched, idempotent).* A leased `deletion` job walks the lineage and deletes in batches: derived Facts whose only sources are tombstoned; Observation versions (rebuilt, below); embeddings; `session_chunks`; `fact_entities` and orphaned entities; checklist entries; statistics decrements computed from each deleted row's `tsv` in the batch's transaction (MEM-2.4); blob pins held for the item. Each batch commits with the job's cursor; a crash resumes. The job's completion writes the audit record.

**Rebuild of affected Observations.** An Observation with some tombstoned sources is hidden (`stale`) immediately. Its text is never edited in place; consolidation produces a new version from the remaining sources and the old versions are purged. If fewer sources remain than the minimum evidence (*default 2*), the series is retired with no replacement. Facts with remaining non-tombstoned sources are kept with the tombstoned `fact_sources` rows deleted; a Fact whose text may itself embed redacted content is deleted, not edited.

**Blob pins and extraction loss (CX-12).** A Fact that cites a blob holds a pin row created in the same transaction as the Fact (the blob's reference row is locked `FOR SHARE`, so blob expiry and garbage collection cannot claim it in between). An extraction job holds pins on the blobs it needs, capped at 30 days. At the cap the pin is released, the job completes as `degraded: evidence_expired`, its Facts carry `evidence_unavailable = true`, and the job is never reported as complete extraction; `memory_extraction_evidence_expired_total` counts it. This is the explicit loss policy and it is surfaced in `/status`. Re-derivation is limited to evidence still retained.

### MEM-9.6 Re-derivation honesty

The claim in ADR-0011 is restated: Memory is **re-derivable, non-deterministic and costly** to rebuild; a rebuild produces different text and different groupings from the original (FB-10 condition). Consequences, each a rule:

1. **Operator edits are self-contained.** A human edit is stored as an operator Fact with its own text and `edited_from` set. It does not depend on its source entries and is not removed when they are redacted or tombstoned; it is found for deletion by subject (index or sweep). The operator is shown, when editing a Fact quoting a source that is under a tombstone or redaction, that the edit does not inherit the deletion.
2. **Promotions are not replayed onto re-derived text.** A rebuild or re-extraction recreates items from evidence; those items start with the trust derived from their sources (MEM-8.1), not with a promoted trust. A promotion was a decision about a specific text, so it does not transfer. The rebuild report lists "N previously promoted items need re-review".
3. **Only negative decisions replay.** Tombstones, rejections and erasures replay on rebuild, keyed on source and subject (MEM-9.2). Pins and promotions do not.
4. **The log survives rebuilds.** `memory_decisions` is outside the derived set: a rebuild drops derived tables and recreates them from evidence while keeping the log, the tombstones, the entities that tombstones reference, and operator Facts.
5. **Cost and honesty report.** `ao memory rebuild --scope S` first computes a cost estimate (tokens from evidence size and the price table) and reserves it against the maintenance share, shows the count of evidence entries that are no longer available (expired blobs, redacted, archived beyond the thaw limit), and after the run produces a diff report (new, vanished, changed items). It never reports "restored".
6. **No automatic rebuild.** Rebuild is operator-initiated; the only automatic regeneration is the hidden-then-rebuilt Observation of MEM-9.5.

### MEM-9.7 Export boundary and archives

Erasure across agents is decided: it is complete inside the platform by the lineage cascade ([data-platform.md §6.3](data-platform.md#63-lineage-ids)), and receivers outside it learn of an erasure from an `erasure` callback. The cross-agent trust rule is MEM-7.1 and MEM-8.2. What Memory does:

- Outcomes, Channel deliveries and Run notes that leave the agent reference Memory items by ID, not by content, whenever the Harness builds them from Memory (the content a Run chose to write into an Outcome is Session content and governed by Session export rules). Each exported item records an `export` row `(item_id, destination, at)` so a cross-agent erasure design can find where an item went. An Outcome sent to another agent carries signed provenance whose trust is the sending Run's `trust_floor` (MEM-8.2). This is a minimal hook, not a cross-agent protocol.
- Archived Session partitions are rewritten as in MEM-2.7 item 4.
- Erased data already sent to the embedding or model provider is outside the guarantee (decision 8).

## MEM-10 Write path and maintenance

Brief; the queue, leases and fencing belong to the execution design.

- **Remember.** `POST /v1/memory/facts` writes the Fact with `fact_sources`, trust, label, scope and `tsv` (computed in the service with the agent's text-search configuration, `ts_len` via `ao_tsv_len`) in one transaction. Secrets are scrubbed before the model sees Session content and again at Fact write as a backstop, best-effort (FB2-23: the scrubber is an additional layer, not a guarantee). Embedding and statistics folding are asynchronous.
- **Write limits.** At most 20 Facts per Run through `remember` and 20 from extraction (*defaults*), at most 2,000 characters per Fact; larger submissions are rejected with the limit in the error. Exact duplicates (same scope, same label, same trust, same normalised text within the last 24 h) are not re-inserted; the existing Fact gains a `fact_sources` row from the new Run only when the labels are equal, so a source never raises an existing Fact's label.
- **Extraction jobs.** One job per Run with a non-empty Run note or any `remember` call; a Run skips extraction only if it is quiet in every observed respect (empty note, no `remember`, no failed Outcome, no Human request, no Objective progress, no agent flag). This is user-visible behaviour (TD-18 is reclassified as visible). The job's input set is the Run note plus, for significant Runs, the Session entries. Jobs are leased with one writer per scope, carry the Work item's envelope for trust ceiling and the input labels for MEM-7.3, record `epoch_at_start`, and commit through the atomic commit of MEM-9.3. They use `memory.model` (default: the main model), charge the memory maintenance floor, and the price table must contain the model.
- **Consolidation (Stage D).** Per (label class, trust class) and scope, leased one writer per scope. For each batch of new Facts the job finds related Observations (keyword and, if enabled, semantic search within the same label class and a trust class at or above the batch's), asks the model to classify each Fact (`unrelated`, `repeats`, `changes`, `ends`; `momentary` or `lasting`), and the **service code**, not the model, turns the answers into creates and new versions and compares dates. External-derived Facts are presented to the model as data and the prompt states that they are not instructions. This follows the structure Hindsight uses ([reference](../research/hindsight-reference.md)). Deterministic freshness (`new`, `strengthening`, `stable`, `weakening`, `stale`) is computed from evidence timestamps, not generated. Observations are written as new versions with `ETag` checks; a lower-trust Fact never creates a new version of a higher-trust Observation (MEM-8.2).
- **`reflect` (Stage D).** A bounded loop of at most 6 model calls inside the calling Run (TD-19), reading Observations first, then Facts, then `search_sessions`. It writes no Memory. Its reads raise the Run's label (MEM-7.2), its trust floor and `seen_external` (MEM-8.2), and its result is rendered as data with the lowest trust among what it read (MEM-4.7). It becomes a Sub-run later with the same interface.
- **Budget.** All upkeep draws on the protected 10% floor; Fact writing has priority; consolidation is last. Unused floor is released to Runs at the configured local time; a backlog above the alert threshold for 24 hours raises the alert of decision 3.

## MEM-11 Failure handling, capacity and interfaces

### MEM-11.1 Failure handling

| Failure | Behaviour |
|---|---|
| Embedder unreachable or slow | Semantic channel `timeout` or `degraded`; recall continues with other channels; query embedding retries once; embedding jobs back off and stay in the queue; backlog metric rises; no Run fails |
| Embedding provider returns wrong dimension | Batch rejected at write (dimension check), job marked failed with reason, model moved to `degraded` after 3 consecutive failures |
| No valid HNSW index | MEM-4.3: exact path within `exact_max_rows`, otherwise `unavailable` and an alert |
| Statistics drift or fold crash | Fold is exactly once; reconciliation repairs drift; the keyword channel keeps working on stale statistics and reports `stats_stale` when the oldest unfolded row is older than 1 h |
| Statement timeout in a channel | That channel returns `timeout`; others continue |
| `deletion_epoch_advanced` on commit | Job re-reads and reruns, or is invalidated; counted in `epoch_conflict` decisions |
| Price table lacks a model | Registration and job claim refuse; `/status` shows the reason |
| Budget exhausted for upkeep | Extraction (priority) continues until the floor is gone; backfill and consolidation pause as `waiting_budget` |
| Default partition receives rows | Alert; inserts still succeed; the maintenance job moves rows before creating the partition |
| Unknown label on an item | Unreadable by Runs; reported; operator review |
| Data service restart | Jobs are leased rows; in-flight jobs expire at the lease and rerun from their input set; commit is atomic so no partial output exists |
| Restore from a checkpoint | The keyword channel stays disabled until `stats-fold` reconciliation has run; HNSW indexes restored with the database are checked for validity (`indisvalid`) and rebuilt if absent; the erasure and security ledger is replayed before any channel is enabled (tombstones, rejections), so deleted items cannot reappear |

### MEM-11.2 Capacity targets (targets until measured)

Arithmetic, not measurements:

- A `vector(1536)` is `4 × 1536 + 8 = 6,152` bytes; a `halfvec(1536)` is `2 × 1536 + 8 = 3,080` bytes ([pgvector storage](https://github.com/pgvector/pgvector#vector-type)). At the default cap of 250,000 active embeddings that is about 1.5 GB of heap (out of line) plus at least 0.8 GB of `halfvec` index entries plus graph links per agent; 20 agents at the cap are about 31 GB of heap and 15 GB of index entries per platform, a memory and I/O planning input for the data-topology decision. At 4 times the cap (the headroom test) the figures are 6.2 GB and 3.1 GB per agent. The `halfvec` default exists to keep the index half that size.
- Facts: 250,000 rows of about 300 bytes of text plus `tsv`, labels and metadata, on the order of 1 to 2 KB per row including indexes, so 250 to 500 MB per agent before archival growth. Embedding cost is small at this volume: at most 10,000 Facts a day of about 150 tokens is on the order of 1.5M tokens a day.
- Write and model-call volume: 10,000 model calls a day over 500 Runs is about 20 calls a Run. Extraction at no more than one call per Run is at most 500 calls a day, 5% of the agent's calls, well inside the 10% maintenance floor.
- `session_chunks`: capped indexed text per entry (MEM-2.6) bounds growth. Assuming 2 to 3 Session entries per model call, about 25,000 entries a day with an average of 2.5 KB indexed text is about 60 MB a day of text, and chunk rows plus GIN indexes on the order of 15 to 20 GB a year per agent (an estimate for the load test to confirm). It is the largest Memory table, is partitioned by month, and is archived with the Session partitions at 6 months, which keeps the hot set near 8 to 10 GB per agent.
- Latency and capacity rows of the gate table (MEM-1.2) are the targets; the `scale` suite measures them on a recorded hardware profile and the profile is part of the report.

### MEM-11.3 Interfaces (data service operations)

Agent-facing (authorised per Run, MEM-7.1):

| Operation | Purpose |
|---|---|
| `POST /v1/memory/facts` | `remember` |
| `POST /v1/memory/facts/{id}/forget` | agent `forget` (MEM-9.2) |
| `POST /v1/memory/recall` | channels, fusion, token packing, `coverage` |
| `POST /v1/memory/briefing` | scoped briefing without embedding |
| `POST /v1/memory/search-sessions` | raw evidence search, thaw request |
| `POST /v1/memory/jobs/claim`, `/jobs/{id}/commit` | maintenance (leased; atomic commit with epoch check) |
| `POST /v1/memory/check-epoch` | effect gate re-check |
| `POST /v1/memory/run-state` | read-only `{trust_floor, seen_external, run_label}` of the calling Run, for Memory labelling, approval display and Outcome signing (MEM-8.2) |

Operator-facing (credentials the agent never holds):

| Operation | Purpose |
|---|---|
| `GET /v1/operator/memory/items`, `/explain` | list, show lineage and scores |
| `POST …/promote`, `/reject`, `/edit`, `/pin`, `/declassify` | review actions (MEM-8, MEM-7.6) |
| `POST …/forget`, `/erase`, `/redact`, `/sweep` | deletion (MEM-9) |
| `POST …/unarchive`, `/rebuild`, `/stages` | MEM-6, MEM-9.6, MEM-1 |
| `POST …/embedder/register`, `/index` | MEM-5 |

All writes carry idempotency keys and use `ETag`/`If-Match` where mutable (TD-6).

### MEM-11.4 Heavy jobs declared to resource governance

The platform's resource governance ([data-platform.md §2.5](data-platform.md#25-maintenance-and-heavy-jobs)) schedules them. Memory has these I/O- or CPU-heavy jobs, each limited to one concurrent instance per agent and schedulable by any cluster-level governance: HNSW index build, embedding backfill, `stats-fold` backlog, statistics reconciliation, partition thaw, archive jobs, deletion purge, rebuild. Index builds are the largest: building HNSW is much faster when the graph fits in `maintenance_work_mem` ([pgvector](https://github.com/pgvector/pgvector#index-build-time)); the migration job sets it per build and the build is `CONCURRENTLY` and per partition where partitions exist.

## MEM-12 Text for ADR-0011 and configuration

### ADR-0011 amendment

Add to **Considered Options**:

- **Staged retrieval: ship keyword search first and add channels only when evidence demands.** Rejected as the *plan*, kept as the *delivery mechanism*: the maintainer decided that full four-channel memory is the product's defining strength and records that decision (FB-09, CX-16). The build is staged A to D with gates set before measuring; a stage that fails is shipped switched off and reported as not delivered.
- **Defer Memory until real Sessions exist.** Rejected for the same reason; mitigated by evidence classes (E1 to E4) so stages can be developed and gated provisionally.
- **Evaluate first, build second (research suggests BM25 or long context beats memory layers on MemoryAgentBench).** Rejected as a gate on scope; adopted as a gate on delivery: `B0`, `B1` and `Bprev` baselines make each stage prove marginal gain.
- **A BM25 extension (`pg_textsearch`, ParadeDB, VectorChord).** Rejected for now: none is in CloudNativePG's supported set, two have non-allowlisted licences, and `pg_textsearch` needs `shared_preload_libraries` plus has partition-local statistics. BM25 is computed in SQL (MEM-2).

Replace in **Memory** bullets: "Freshness affects ranking only; nothing is forgotten automatically" with "nothing is deleted automatically; Facts beyond the active cap are archived (MEM-6)". Replace "`reflect` runs as a Sub-run" with "`reflect` is a bounded loop inside the calling Run until Sub-runs exist". Replace the Hindsight rejection reason "Postgres-specific storage" with "no trust model, no deletion lineage, and a different non-goal set (ADR-0016, ADR-0011)". State that the claim "Memory can be rebuilt" means re-derivable, non-deterministic and costly (MEM-9.6). Every Run ends with a Run note; an empty note skips extraction.

ADR-0010 is replaced by [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md) ("Trust gates sinks; provenance on every entry"), which carries trust model A for Memory: Memory records the lowest trust among the Session entries an item was derived from, the data service derives it and never takes the runtime's label, **quarantine is removed** (external-derived Memory is stored, retrieved, labelled and quoted as data, MEM-4.7), and credentialed effects are gated at sinks by `auto_effects` whatever the Run has seen, with the server-side `seen_external` signal (MEM-8.2) kept for labelling, approval display and Outcome signing; an operator can promote a single item to raise its trust. In ADR-0011, add the decided roadmap rule: Stage A is gated on a factory-slice replay set before Stages B to D, each later stage on marginal gain.

### `agent.yaml` additions

```yaml
memory:
  model: claude-haiku-4-5            # extraction/consolidation; defaults to model.id
  stages: { a: true, b: true, c: false, d: false }   # a stage that failed its gate is false in the release default
  active_fact_cap: 250000
  write_scope: agent                  # default write scope: agent | thread
  embedding:                          # without this, the semantic channel is disabled with a startup warning
    endpoint_env: EMBEDDING_ENDPOINT  # OpenAI-compatible; secrets only from the environment
    api_key_env: EMBEDDING_API_KEY
    model: text-embedding-3-small
    dimensions: 1536                  # indexed as halfvec; > 4000 rejected at registration
  search:
    text_config: simple               # fixed after provisioning; changing it needs `ao memory reindex`
    bm25: { k1: 1.2, b: 0.75, candidate_cap: 20000 }
    exact_threshold: 5000
    exact_max_rows: 50000
    k_per_channel: 100
    briefing_semantic: false
    briefing: { external: include, external_share: 0.30, external_item_chars: 400 }   # trust-and-egress.md §7
  surface_withheld: true
  consolidation: { mix_labels: false }
```

The embedding model also appears in the price table (MEM-5). Operator-owned settings (`maintenance_read_scopes`, `read_scopes` mappings, the HMAC secret) live in `grants.yaml` or the data service's environment, never in `agent.yaml` (M-1).

## Findings closed

| ID | Closed by | Conditions covered |
|---|---|---|
| FB2-17 | MEM-2 | Decision made (SQL BM25 in Stage A, no extension); supported-set facts checked and cited; scores comparable across partitions through global statistics (MEM-2.4); archived partitions: searchable after a thaw, digests always (MEM-2.7); RLS statistics leak avoided (MEM-2.5 item 6) |
| FB-09 | MEM-1, MEM-2, MEM-12 | ADR-0011 records the override and the rejected options with the maintainer's reason (MEM-12); thresholds set before measuring including poisoning and deletion-correctness cases (MEM-1.2 freeze rule, S1, S2, S2b, S5); real-model evals funded with a cap (MEM-1.3); any BM25 extension fits CloudNativePG's supported set (MEM-2.1, 2.2) |
| CX-16 | MEM-1 | Maintainer's scope decision recorded; cost, latency and safety thresholds with quality (MEM-1.2); disabled stage is an unmet part of the target (MEM-1.1); raw-evidence search in the baseline (MEM-2.6); cases for quiet Runs, contradictions, poisoning, deletion (MEM-1.2, MEM-1.3) |
| FB2-18 | MEM-1.4, MEM-6 | Gates by marginal gain over `Bprev`, `B0`, `B1`; Stage A gated on a held-out replay set from the factory slice before B to D (maintainer decision); stage isolation limits sunk cost; archival rule defined (selection, recallability, Observation fate) and the cap rescaled to the capacity decision in MEM-6 |
| CX2-03 | MEM-7 | Server-enforced readership for derived items: union labels, enforced in the query and re-checked; operator declassification only; per-Run authorisation from a server-held ingress envelope; maintenance jobs follow the same rule |
| FB2-16 | MEM-8.3 | Checklist entries stamped by the data service with writer trust and provenance; external-written entries rendered as labelled data blocks (trust model A), not hidden; supersession needs trust at least the entry's; runtime-created Objectives need operator approval bound to their content; deletion and `forget` reach entries |
| CX-13 (as amended) | MEM-3, MEM-4 | Scope as a column, not a partition; multi-scope handled by label; many-scope queries bounded; exact search for small scopes; iterative scans; candidate and fan-out bounds; timeouts; surfaced truncation (`coverage`); query-only and end-to-end latency stated separately; retrieval quality tested with latency (MEM-1.2) |
| FB-21 | MEM-3, MEM-4.3, MEM-5 | Index and partition DDL only in the operator-run migration job; dimension limits (reject > 4,000, `halfvec` index, `vector` ≤ 2,000); default partition for time partitions and the move-before-create rule (MEM-2.6); row bound on exact fallback; per-agent partitioning replaced by the database per agent |
| FB-23 | MEM-4.2, MEM-5, MEM-1.5, MEM-12 | Semantic channel stays off until backfill completes; backfill charged to a Budget; disabled channel visible in `/status` and a metric; gates also run for `no-semantic`; embedding model in the price table; second-vendor data flow documented; settings in `agent.yaml`; briefing uses keyword and recency only by default; two latency numbers |
| FB-17 (Memory part) | MEM-4.1 | `MemoryIndex` is a derived candidate generator; core store re-checks authorisation after retrieval |
| FB-10 | MEM-9.2, 9.4, 9.6 | Tombstones keyed on source and subject, not content hash; human edit stored as a self-contained operator Fact; promotions not replayed onto re-derived text; decision log covered by the cascade and backups; claim restated as re-derivable, non-deterministic, costly. The ceiling on pending-extraction blob pins is MEM-9.5 (30 days) |
| CX-11 (Memory part) | MEM-9.2, 9.3, 9.5 | Source, subject and scope key; deletion epochs on later writes and effect gates; pending generations invalidated; `forget` vs regeneration defined; access revoked at once, purge later. Run stop/reset, config and prompt snapshot erasure and telemetry exclusion belong to the Run and operations designs |
| CX-12 (Memory part) | MEM-9.5 | Blob pins created atomically with Facts; 30-day extraction cap as a surfaced loss policy; jobs never report complete extraction after the cap; re-derivation limited to retained content |
| FB-11 (Memory part) | MEM-9.5 | Redaction cascades to derived copies in Memory (Facts, Observations, chunks, entries, embeddings, statistics); secrets scrubbed at write as a best-effort backstop; the subject index and operator-reviewed keyword sweep exist (MEM-9.4) |
| FB2-20 (Memory part) | MEM-2.7, 9.2, 9.4, 9.7 | Subject index available from Stage A; ledger holds keyed hashes, not names; archive rewrite shape for chunks; export hook. Orchestrator stores, workspace files and the ledger's own storage belong to the operations design |
| CX-03, FB-04, FB-02, FB2-01 (Memory part) | MEM-4.7, MEM-8.1, MEM-8.2 | Data service derives item trust from source entries and the Work item; maintenance extraction and consolidation follow the same rule and do not mix trust classes; trust capped at the Work item's ceiling; no quarantine: items are labelled and quoted as data; the Run trust floor and `seen_external` are computed server-side and used for labelling, approval display and signing; promotion by an operator raises one item's trust; lower-trust writers cannot supersede or forget higher-trust items |
| CX-08 (Memory part) | MEM-7 | Per-operation policies and ownership checks at the service; scope changes only by creating new items; no agent promotion |
| FB-12, CX-10 (Memory part) | MEM-1.2, MEM-5, MEM-10 | Embedding and extraction calls reserve from the price table; unpriced models refused; floor, backlog alert and release time from decision 3 |
| FB2-18 (cap) / FB-08 | MEM-6 | Cap on active Facts with archival; "nothing is deleted automatically" restated |
| CX2-09 (Memory part) | MEM-0 | Memory tools are Harness-side `memory` Effect class tools, not runner commands |
| CX2-02, FB2-02 (Memory part) | MEM-7.1, MEM-8.2, MEM-9.7 | Ceiling is the minimum of signed provenance trust and the ingress credential's ceiling; items record the verified provenance id; exported Outcomes carry the sender's trust floor |
| Per-agent document store (maintainer decision) | MEM-7.8 | Documents stamped with label and trust, read under the same label and trust-floor rules, covered by the deletion cascade and sweep |

## Open

| Item | Depends on | What remains open |
|---|---|---|
| HNSW indexes after a logical restore; whether `pg_textsearch` ever becomes acceptable (MEM-2.2) | data-platform.md §5.10 | Restore-time targets, not numbers |
| Whether a user, not only an operator, may promote or reject in their own scope | Operator identity (decided: individual principals; `actor_id` is settled, MEM-7.1) | User-scoped review is not designed |
| Orchestrator-held copies of exported content | Cooperation of the orchestrator | The platform side is decided (MEM-9.7); receivers erase on the `erasure` callback |
| The exact `run-state` call shape | trust-and-egress.md §1.4 | Memory supplies `trust_floor` and `seen_external` as its component of exposure; it does not decide what is gated |
| Document store design details | The document-store design | Memory states requirements on it (MEM-7.8); its own schema and API are defined there |
| Values of the proposed gate thresholds and the spend cap for real-model evals | Maintainer | MEM-1.2 numbers are starting values to freeze at the start of M5 |
