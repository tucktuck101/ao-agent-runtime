# Memory architecture: evidence plus a derived, rebuildable memory layer

Memory is meant to be the Harness's defining strength. It is built in two layers, using [Hindsight](https://github.com/hindsightai/hindsight) as a reference architecture, not a dependency (see `docs/research/hindsight-reference.md` and `docs/research/agent-memory.md`).

- **Evidence.** Session text is kept indefinitely and is the source of truth. Large blobs expire after 90 days unless Memory cites them.
- **Memory.** A derived layer that can be re-derived from the evidence (non-deterministic and costly).
  - **Facts:** append-only statements with scope, Trust level, source links, and two time axes (when true, when learned).
  - **Observations:** consolidated from Facts by a background maintenance job. They are superseded, never overwritten, so contradictions stay visible.
  - **Entities:** link Facts together.
  - Freshness affects ranking only; nothing is deleted automatically, and Facts beyond the active cap (250,000 per agent) are archived.
- **Write path.** The agent's `remember`/`forget` tools, plus a structured Run note at the end of every Run. Every Run ends with a Run note; an empty note skips extraction. Background extraction works from the notes and goes back to the full Session only for significant Runs.
- **Staged delivery.** Built in stages A (Run notes, Facts, keyword channel, Session search) to D (Observations, `reflect`), each with gates set before measuring and evaluated against baselines. A stage that misses its gate ships switched off and is reported as not delivered. Stage A is gated on a replay set from the factory slice (M5); later stages on their marginal gain.
- **Read path.** Four channels (keyword, semantic, graph, time-based) merged by reciprocal rank fusion within a token budget. The embedder is pluggable and defaults to a provider API; each vector records its model. Memory reaches the model as a scoped briefing in the situation block, plus `recall` and `reflect` tools (`reflect` is a bounded loop inside the calling Run until Sub-runs exist).
- **Scope, trust and deletion.** Scope tags (agent, subject, objective, thread) filter what each Run sees; Memory is separate per agent unless sharing is opted into. Trust is inherited from the source entries, derived by the data service, and external-derived Memory is labelled and quoted as data, not hidden (ADR-0016). Deletion cascades along source links, rebuilds affected Observations and purges their old versions, and leaves a content-free audit record.
- **Cost and quality.** Memory work draws on the agent's daily Budget when one is set, with a protected floor of 10% of it; Fact writing has priority and the rest falls behind when money runs out. Quality is evidenced by deterministic tests and an `ao memory-bench` harness (LongMemEval, MemoryAgentBench, and a replay set built from real Sessions).

## Considered Options

- **Distil, then prune raw Sessions.** Rejected because summarising loses detail (LongMemEval, Anthropic), and Memory could then never be rebuilt with better extraction.
- **Plain files plus keyword search only** (as Claude Code and Codex do). Rejected as the ceiling, not the floor, for a memory-first Harness. The keyword channel keeps its strength (BM25 led on MemoryAgentBench).
- **Full background extraction from every Session.** Rejected on cost: roughly as many model calls as the agent's own work.
- **Using Hindsight as a dependency.** Rejected in favour of owning the design: it has no trust model, no deletion lineage and a different non-goal set (ADR-0011, ADR-0016).
- **Staged retrieval: ship keyword search first and add channels only when evidence demands.** Rejected as the plan, kept as the delivery mechanism: the maintainer decided full four-channel memory is the defining strength.
- **Defer Memory until real Sessions exist.** Rejected for the same reason; evidence classes let stages be developed and gated provisionally.
- **Evaluate first, build second** (BM25 or long context may beat memory layers on MemoryAgentBench). Rejected as a gate on scope, adopted as a gate on delivery: baselines make each stage prove marginal gain.
- **A BM25 extension.** Rejected for now (ADR-0012); BM25 is computed in SQL.

## Consequences

- The store needs keyword search, a vector index, graph traversal and time-range queries over memory, as well as transactions linking Memory to its Sessions. The store choice is in ADR-0012.
- An embedding provider call is now part of normal operation.
- Copying Hindsight prompts or code requires its MIT notice (copyright Vectorize AI, with the source commit) in `THIRD_PARTY_NOTICES.md`. Our subsystem must not be named "Hindsight" (trademark).
