# Memory architecture: evidence plus a derived, rebuildable memory layer

Memory is meant to be the Harness's defining strength. It is built in two layers, using [Hindsight](https://github.com/hindsightai/hindsight) as a reference architecture, not a dependency (see `docs/research/hindsight-reference.md` and `docs/research/agent-memory.md`).

- **Evidence.** Session text is kept indefinitely and is the source of truth. Large blobs expire after 90 days unless Memory cites them.
- **Memory.** A derived layer that can be rebuilt from the evidence.
  - **Facts:** append-only statements with scope, Trust level, source links, and two time axes (when true, when learned).
  - **Observations:** consolidated from Facts by a background maintenance job. They are superseded, never overwritten, so contradictions stay visible.
  - **Entities:** link Facts together.
  - Freshness affects ranking only; nothing is forgotten automatically.
- **Write path.** The agent's `remember`/`forget` tools, plus a structured Run note at the end of every Run. Background extraction works from those and goes back to the full Session only for significant Runs.
- **Read path.** Four channels (keyword, semantic, graph, time-based) merged by reciprocal rank fusion within a token budget. The embedder is pluggable and defaults to a provider API; each vector records its model. Memory reaches the model as a scoped briefing in the situation block, plus `recall` and `reflect` tools (reflect runs as a Sub-run).
- **Scope, trust and deletion.** Scope tags (agent, subject, objective, thread) filter what each Run sees; Memory is separate per agent unless sharing is opted into. Trust is inherited and external Memory is quarantined (ADR-0010). Deletion cascades along source links, rebuilds affected Observations and purges their old versions, and leaves a content-free audit record.
- **Cost and quality.** Memory work draws on the agent's daily Budget; Fact writing has priority and the rest falls behind when money runs out. Quality is evidenced by deterministic tests and an `ao memory-bench` harness (LongMemEval, MemoryAgentBench, and a replay set built from real Sessions).

## Considered Options

- **Distil, then prune raw Sessions.** Rejected because summarising loses detail (LongMemEval, Anthropic), and Memory could then never be rebuilt with better extraction.
- **Plain files plus keyword search only** (as Claude Code and Codex do). Rejected as the ceiling, not the floor, for a memory-first Harness. The keyword channel keeps its strength (BM25 led on MemoryAgentBench).
- **Full background extraction from every Session.** Rejected on cost: roughly as many model calls as the agent's own work.
- **Using Hindsight as a dependency.** Rejected in favour of owning the design; its Postgres-specific storage and lack of a trust model do not fit.

## Consequences

- The store needs keyword search, a vector index, graph traversal and time-range queries over memory, as well as transactions linking Memory to its Sessions. This feeds into re-evaluating the store choice (Q7, ADR-0015 (replacing ADR-0009)).
- An embedding provider call is now part of normal operation.
- Copying Hindsight prompts or code requires its MIT notice (copyright Vectorize AI, with the source commit) in `THIRD_PARTY_NOTICES.md`. Our subsystem must not be named "Hindsight" (trademark).
