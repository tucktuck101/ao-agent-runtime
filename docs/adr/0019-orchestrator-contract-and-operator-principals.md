# Orchestrator contract and operator principals

An external orchestrator (n8n, Kestra or a script) coordinates the agents, and people approve effects. Both need contracts that survive retries and cannot be forged by an agent. A Trigger may carry a **Correlation ID**: Triggers with different IDs never merge, and each ID binds to exactly one Work item and exactly one **Result** (the `ao.result` schema: status, Outcome, typed fields, trust, signed provenance, artefact links). Results are pushed to registered callbacks as signed webhooks, retried until acknowledged, with a lookup by correlation ID as fallback; the data service attests the Result, which the agent's runtime cannot forge. People act as individual **operator principals** with roles per agent. **Service credentials** (the orchestrator, connectors) have scoped roles and can never approve; relays may assert an end user's identity within bounds in `grants.yaml`. Human requests are either an `approval` (gates an effect, answerable only by a principal holding the approve right) or a `question` (answerable by the person asked, whose answer is information, never authority).

Details: `docs/design/orchestration-and-operators.md`.

## Considered Options

- **Orchestrator uses the agent's HTTP Channel and reads Outcomes as Channel deliveries** (the earlier ADR-0015 wording). Dropped: no correlation, no exactly-one Result, no signing.
- **Agent-to-agent messaging or a bus inside the template.** Rejected: workflow orchestration is a non-goal.
- **A shared operator login, or approval by any credential.** Rejected: no individual accountability, and a compromised orchestrator could approve its own work.
