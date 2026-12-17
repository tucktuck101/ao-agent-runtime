# Load target: team-tier agents, orchestrated externally

The first real use of the template is a Software Factory: several agents, each owning one part or view of the DevSecOps cycle, coordinated by an external orchestration service (n8n, Kestra or similar). The design is sized for that, not for an unmeasured heavy-automation fleet.

- **Targets per agent:** up to 500 Runs a day, about 20 model calls per Run, up to 10,000 model calls a day, up to 4 concurrent Runs and bursts of 10 incoming Triggers a second. Up to 20 agents per platform. Each agent uses its own provider workspace or project key, which gives attribution and per-workspace or per-project rate and spend limits (organization-level limits are shared, so operators keep the per-workspace limits summing below them and `pukumahi deploy` refuses two agents on one workspace or project where the provider API shows it), honours 429 and `retry-after` with bounded backoff, and is bounded by `max_concurrent_runs`. The v1 spend control is the per-Run cap, charged as each model call settles, so a Run can exceed it by at most one call; a daily cap is Later. These are maintainer requirements, verified by a capacity model and a load test.
- **Concurrency:** a few Runs at once inside one agent process, set by `max_concurrent_runs` (default 1).
- **No replicas:** each agent is one process. It recovers by restarting on its persistent workspace areas and resuming its own Runs from the Session log (ADR-0007). Replicas of one agent are a named later milestone.
- **Between agents:** the template provides no messaging between agents. An external orchestrator sends Triggers to the data service's intake listener and receives signed Results by webhook (ADR-0019).
- **Topology:** one data platform serves every agent (ADR-0018): one data service routing by credential, one Postgres server with a database per agent, with connection allocations and byte quotas per agent.
- **Growth:** large tool output goes to blobs that expire. Session text and everything else stays hot. Active Facts beyond the cap (250,000 per agent) are retired, not deleted: flagged, excluded from retrieval and kept in the table.

## Considered Options

- **Heavy automation: 10k+ Runs and 200k+ model calls a day, from single agents and fleets sharing one store** (formerly ADR-0009). Dropped because no use case supports it, and it is the root of most faults found in the adversarial review (`docs/reviews/rebuttal-ledger.md`). It required takeover between replicas, workspace transfer, cross-process fencing, fairness across agents and fleet-wide rolling schema changes.
- **The first team-tier targets: 5,000 Runs and 100,000 model calls a day, 50 Triggers a second, 1M active Facts, a data service per agent.** Superseded by the round-2 capacity and topology decisions above.
- **A shared provider rate limiter with per-agent buckets and fair queueing.** Dropped: per-agent provider keys with provider-side limits give attribution and per-workspace limits without limiter classes, buckets or a virtual clock to build and test.
- **Reserving a call's worst-case cost before it starts.** Dropped: each call is charged when it settles with its Session entry, a call interrupted by a crash is charged at its worst case during recovery, and the overshoot is bounded by one call. Reservation returns with a daily cap (Later).
- **Archiving Session data older than 6 months to object storage, with thaw.** Deferred to Later: at this load data stays hot.
- **Agent-to-agent handoffs or a publish-subscribe bus inside the template.** Rejected: workflow orchestration is a non-goal, and external orchestrators already do it.
- **One shared database for all agents, kept apart by row-level security.** Rejected: multi-tenancy machinery and one failure domain.
- **A fully separate data layer per agent.** Rejected: N Postgres servers to operate.

## Consequences

- ADR-0011's "nothing is forgotten automatically" becomes "nothing is deleted automatically", with Facts retired beyond the active cap.
