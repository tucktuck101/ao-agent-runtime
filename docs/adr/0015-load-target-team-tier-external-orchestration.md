# Load target: team-tier agents, orchestrated externally

The first real use of the template is a Software Factory: several agents, each owning one part or view of the DevSecOps cycle, coordinated by an external orchestration service (n8n, Kestra or similar). The design is sized for that, not for an unmeasured heavy-automation fleet.

- **Targets per agent:** up to 5,000 Runs a day, up to 4 concurrent Runs, up to 100,000 model calls a day, bursts of 50 incoming Triggers a second, and up to 1M active Facts. Up to 20 agents share one Postgres server. These are requirements set by the maintainer and are verified by a capacity model and a load test.
- **Concurrency:** a few Runs at once inside one agent process, set by the config option `max_concurrent_runs` (default 1).
- **No replicas:** each agent is one process. It recovers by restarting on the same workspace volume and resuming its own Runs from the Session log (ADR-0007). Replicas of one agent are a named later milestone.
- **Between agents:** the template provides no messaging between agents. An external orchestrator sends Triggers through each agent's HTTP Channel and receives its Outcomes as Channel deliveries.
- **Topology:** one Postgres server (one CloudNativePG cluster) holds a separate database per agent, and each agent has its own data service. Agents are isolated at the database level.
- **Growth:** large tool output goes to blobs that expire. Session text partitions older than 6 months (configurable) are archived to object storage and stay readable and searchable. Active Facts beyond 1M per agent are archived, not deleted: nothing is deleted automatically.

## Considered Options

- **Heavy automation: 10k+ Runs and 200k+ model calls a day, from single agents and fleets sharing one store** (formerly ADR-0009). Dropped because no use case supports it, and it is the root of most faults found in the adversarial review (`docs/reviews/rebuttal-ledger.md`). It required takeover between replicas, workspace transfer, fencing across processes, fairness across agents, row-level security between agents, and schema changes during fleet-wide rolling upgrades.
- **Agent-to-agent handoffs or a publish-subscribe bus inside the template.** Rejected: workflow orchestration is a non-goal in the vision, and external orchestrators already do it.
- **One shared database for all agents, kept apart by row-level security.** Rejected because getting multi-tenancy right adds machinery and puts every agent in one failure domain.
- **A fully separate data layer per agent.** Rejected because it means N Postgres servers to operate.

## Consequences

- pgmq is no longer needed: delivery uses a plain outbox table, and topics are unnecessary (amends ADR-0012).
- ADR-0011's "nothing is forgotten automatically" becomes "nothing is deleted automatically", with Facts archived beyond the active cap.
- The architecture, technical decisions, data store requirements and roadmap are rewritten to match, together with the fixes agreed in the adversarial review.
