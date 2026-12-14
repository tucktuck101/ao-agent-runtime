# Memory architecture: evidence plus a derived, rebuildable memory layer

Memory is meant to be the Harness's defining strength. It is built in two layers, using [Hindsight](https://github.com/hindsightai/hindsight) as a reference architecture, not a dependency (see `docs/research/hindsight-reference.md` and `docs/research/agent-memory.md`).

- **Evidence.** Session text is kept indefinitely and is the source of truth. Large blobs expire after 90 days unless Memory cites them.
- **Memory.** A derived layer that can be re-derived from the evidence (non-deterministic and costly).
  - **Facts:** append-only statements with scope, Trust level, source links, and two time axes (when true, when learned).
  - **Observations (Later, stage D):** consolidated from Facts by a background maintenance job. They are superseded, never overwritten, so contradictions stay visible.
  - **Entities:** link Facts together.
  - Freshness affects ranking only; nothing is deleted automatically, and Facts beyond the active cap (250,000 per agent) are retired: flagged, excluded from retrieval and kept in the table. Recency and references are ranking preferences, not exemptions from the cap.
- **Write path.** The agent's `remember`/`forget` tools, plus a structured Run note at the end of every Run. Every Run ends with a Run note; an empty note skips extraction. Background extraction works from the notes and goes back to the full Session only for significant Runs.
- **Staged delivery.** Stages A (Run notes, Facts, keyword channel, Session search) and B (semantic channel) are delivered in v1; stages C (graph and time channels) and D (Observations, `reflect`) are Later, with their schema seams kept. Each stage has gates set before measuring and is evaluated against baselines. A stage that misses its gate ships switched off and is reported as not delivered. Stage A is gated on a replay set from the factory slice (M5); stage B on its marginal gain (M6).
- **Read path.** Up to four channels (keyword and semantic in v1; graph and time-based Later) merged by reciprocal rank fusion within a token budget. The keyword channel is BM25 from the `pg_textsearch` extension over one derived search corpus per logical index. The embedder is pluggable and defaults to a provider API; each vector records its model. Memory reaches the model as a scoped briefing in the situation block, plus `recall` and `reflect` tools (`reflect` is a bounded loop inside the calling Run until Sub-runs exist).
- **Scope, trust and deletion.** Scope tags (agent, subject, objective, thread) filter what each Run sees; Memory is separate per agent unless sharing is opted into; there are no private Memory scopes in v1. Trust is inherited from the source entries, derived by the data service, and external-derived Memory is labelled and quoted as data, not hidden (ADR-0016). Whether a Run may supersede or forget an item is decided from the Run's overall Exposure; Memory keeps no separate exposure flags. When Observations are built (Later), consolidation never mixes trust classes: each trust class gets its own Observations. Deletion cascades along source links, rebuilds affected Observations and purges their old versions, and leaves a content-free audit record. Erasure finds content through the subject index and a complete streaming scan of every agent's retained content, independent of the search index. It runs under an **erasure hold**: new claims stop for each affected agent, in-flight Runs whose read set (typed IDs of every governed read, written by the data service in the transaction that serves it) intersects the erased items are fenced and cancelled, the other in-flight Runs are awaited, and only then is a stable inventory scanned and finalised. Every area copy of each affected agent is reset and its retained scratch deleted.
- **Cost and quality.** Memory work is gated per Run (dollars per Run or a share of Run spend); Fact writing has priority. Quality is evidenced by deterministic tests and an `ao memory-bench` harness (LongMemEval, MemoryAgentBench, and a replay set built from real Sessions).

## Considered Options

- **Distil, then prune raw Sessions.** Rejected because summarising loses detail (LongMemEval, Anthropic), and Memory could then never be rebuilt with better extraction.
- **Plain files plus keyword search only** (as Claude Code and Codex do). Rejected as the ceiling, not the floor, for a memory-first Harness. The keyword channel keeps its strength (BM25 led on MemoryAgentBench).
- **Full background extraction from every Session.** Rejected on cost: roughly as many model calls as the agent's own work.
- **Using Hindsight as a dependency.** Rejected in favour of owning the design: it has no trust model, no erasure guarantee and a different non-goal set (ADR-0011, ADR-0016).
- **Staged retrieval: ship keyword search first and add channels only when evidence demands.** Rejected as the plan, kept as the delivery mechanism: the maintainer decided full four-channel memory is the defining strength.
- **Graph and time channels, Observations and `reflect` inside v1** (the earlier plan for stages C and D). Moved to Later: v1 delivers keyword and semantic retrieval first, and the schema seams keep the later stages cheap to add.
- **Defer Memory until real Sessions exist.** Rejected for the same reason; evidence classes let stages be developed and gated provisionally.
- **Evaluate first, build second** (BM25 or long context may beat memory layers on MemoryAgentBench). Rejected as a gate on scope, adopted as a gate on delivery: baselines make each stage prove marginal gain.
- **BM25 computed in SQL by our own code** (the earlier plan). Replaced by the `pg_textsearch` extension (ADR-0012): bespoke scoring, corpus statistics and exactness proofs were machinery to maintain for a ranking function an extension provides.
- **Confidentiality labels and private Memory scopes.** Dropped from v1: the label machinery (run labels, declassification) costs more than the scenarios it serves. Scope filtering in queries stays; private scopes with labels are Later.
- **A daily Budget shared with Memory work, with a protected floor.** Deferred to Later: built when a daily cap is requested. v1 gates Memory cost per Run.
- **Memory-specific exposure flags and a trust floor, separately thresholded.** Dropped: the Run's Exposure is the one authoritative record, and a second derived value could disagree with it.
- **Archiving old Facts and Session partitions to cold storage.** Deferred to Later: data stays hot, and Facts beyond the cap are retired in place.

## Consequences

- The store needs keyword search, a vector index, graph traversal and time-range queries over memory, as well as transactions linking Memory to its Sessions. The store choice is in ADR-0012.
- An embedding provider call is now part of normal operation.
- Copying Hindsight prompts or code requires its MIT notice (copyright Vectorize AI, with the source commit) in `THIRD_PARTY_NOTICES.md`. Our subsystem must not be named "Hindsight" (trademark).
