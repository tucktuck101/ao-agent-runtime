# Roadmap

Each milestone ends with something runnable and tested. Terms are defined in [GLOSSARY.md](../GLOSSARY.md).

| # | Milestone | Outcome |
|---|---|---|
| 0 | **Repository foundations** ✅ | Layout, tooling, docs, glossary and ADRs |
| 1 | **Vertical slice** | Provider message/event model, an Anthropic adapter and the faux provider; the agent loop running one **Run** through tool calls, with streamed events; `read`/`write`/`bash` confined to the workspace, with a policy check; **Sessions** in SQLite (per-work-item strategy); a minimal `agent.yaml`; `ao run "prompt"`; OpenTelemetry spans around Runs, LLM calls and tool calls; pytest throughout |
| 2 | Always-on core | Long-running process, **Work item** queue (steer, follow up, priorities), scheduler, HTTP **Channel**, graceful shutdown and crash recovery, health/ready/status |
| 3 | Extensions and MCP | `setup(agent)` **Extensions**, Python tools, MCP servers, skills |
| 4 | Human-in-the-loop | **Human requests**, **Parked runs**, approval policy, expiry defaults |
| 5 | Objectives and threads | **Objectives** with progress notes and reviews; keyed-thread **Session strategy** |
| 6 | Docker and examples | Image, compose file, `config-only` and `custom-logic` examples |
