# Roadmap

Each milestone ends with something runnable and tested. Terms are defined in [GLOSSARY.md](../GLOSSARY.md).

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, docs, glossary and ADRs |
| 1 | **Vertical slice** | Provider message/event model, an Anthropic adapter and the faux provider; the agent loop running one **Run** through tool calls, with streamed events; `read`/`write`/`bash` confined to the workspace with no network, a policy check by **Effect class**, and per-Run **Budget**; the data layer's first slice: `postgres` and `data-service` containers, engine migrations, the `SessionStore` port with its Postgres adapter, per-runtime credentials, testcontainers-based conformance tests; **Sessions** stored through the data service (per-work-item strategy) with the default **Context policy**; a minimal `agent.yaml`; `ao run "prompt"`; OpenTelemetry spans following the GenAI conventions, with content capture and scrubbing settings; pytest throughout |
| 2 | Always-on core | Long-running process, **Work item** queue on pgmq (steer, follow up, priority queues, leases, FIFO per Session, up to `max_concurrent_runs`), intake controls (dedup, coalescing, rate limits, bounded queue), **Trust level** on Work items, scheduler, daily Budgets and the no-progress guard, HTTP **Channel** with authentication, **Outcomes** and delivery policies, graceful shutdown, resuming Runs at least once with the side-effect journal, config versioning, data-service grants, health/ready/status |
| 3 | Extensions and MCP | `setup(agent)` **Extensions**, Python tools, MCP servers, skills |
| 4 | Human-in-the-loop | **Human requests**, **Parked runs**, approval rules by Effect class, authenticated approvers, answers bound to the tool-call hash and used once, expiry defaults |
| 5 | Memory, Objectives and threads | **Memory** ([ADR-0011](adr/0011-memory-architecture.md)): **Run notes**, `remember`/`forget` (Effect class `memory`), extraction into **Facts** and **Entities**, **Observations** maintained by background jobs, four-channel recall with RRF, the briefing and `recall`/`reflect` tools, quarantine for external sources, deletion cascade, human editing through `ao memory`, agent-proposed skills approved by an operator, deterministic memory tests and `ao memory-bench`. **Objectives** with JSON progress checklists, reviews and `done_when` checks; keyed-thread **Session strategy** |
| 6 | Docker and examples | Image, compose file, `config-only` and `custom-logic` examples |
| 7 | Sub-runs | Parallel **Sub-runs** inside the active Run, inheriting Trust level and a share of the Budget, with isolated Sessions and nested traces |
| 8 | Web access | A purpose-built browser tool modelled on [vercel-labs/agent-browser](https://github.com/vercel-labs/agent-browser), with its own security design ([ADR-0008](adr/0008-no-internet-until-web-capability.md)) |

Deferred, not yet scheduled: scenario evals against real models (pass^k, cost, end-state checks).
