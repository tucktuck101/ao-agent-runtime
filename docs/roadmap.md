# Roadmap

Each milestone ends with something runnable and tested. Terms are defined in [GLOSSARY.md](../GLOSSARY.md). Targets come from [ADR-0015](adr/0015-load-target-team-tier-external-orchestration.md); the order and the decisions behind it come from the adversarial review ([rebuttal ledger](reviews/rebuttal-ledger.md)).

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, docs, glossary, ADRs, research, adversarial review |
| 0.5 | **Design closure** | Every agreed review fix written into the ADRs, architecture, technical decisions and requirements; a capacity model at the ADR-0015 targets; a sandbox spike proving the tool runner's isolation on Linux and in Docker Desktop on macOS; a short threat model |
| 1 | **Thin slice** | Faux and Anthropic providers; the agent loop with streamed events; the tool runner (separate container, no network, only the Run's workspace) with `read`/`write`/`bash`; the policy check by **Effect class**; a per-Run **Budget** with durable reservations; **Sessions** with trust stamped on every entry, through a minimal per-agent data service (per-agent secret plus TLS) and Postgres; `ao run`; basic OpenTelemetry spans (`metadata` profile). Compose from day one |
| 2a | **Durable work** | The `work_items` table with claim epochs and fencing; up to `max_concurrent_runs`; Session locks; crash and restart recovery on the same workspace; the side-effect journal; the outbox table |
| 2b | **Always-on** | Schedules fired by the data service (`SKIP LOCKED`, time zones); Trigger intake and trust stamping in the data service; the HTTP **Channel**; **Outcomes** and delivery; daily Budgets; deadline-based admission |
| 3 | **Human-in-the-loop** | **Human requests** and **Parked runs** (a full state machine); the operator API; `ao approve`; approvals bound to operator, tool, deployment and argument identities |
| 4 | **Extensions and MCP** | `setup(agent)` **Extensions**; MCP servers; per-tool Effect class and off-host (egress) declarations by the operator; skills |
| 4.5 | **Operations** | Deletion and redaction (subject index, sweep, erasure ledger); backup and restore (a bounded pause per agent, checkpoint restores); upgrade tests in both directions; `ao deploy`; metrics and alert rules; a load test at the ADR-0015 targets |
| 5 | **Memory** | Stages A–D ([ADR-0011](adr/0011-memory-architecture.md)): A, Run notes, `remember`/`forget`, BM25 keyword search, `search_sessions`; B, semantic; C, Entities, graph and time-based search; D, **Observations** and `reflect`. Each stage has gates set before measuring (`ao memory-bench` plus a replay set from real Sessions, with real-model evals funded). A stage that misses its gate ships switched off. A memory-growth load test follows |
| 6 | **Objectives and threads** | **Objectives** with JSON checklists, reviews and protected `done_when` checks; keyed-thread **Session strategy** |
| 7 | **Packaging and examples** | Docker packaging polish; a `config-only` example; a two-agent Software Factory slice orchestrated by n8n |
| Later | | Kubernetes deployment (CloudNativePG, NetworkPolicies, ServiceAccount identity); replicas of one agent; **Sub-runs**; web access ([ADR-0008](adr/0008-no-internet-until-web-capability.md)) |
