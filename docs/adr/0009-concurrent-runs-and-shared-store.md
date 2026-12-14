# Concurrent Runs and a store shared across agents

The Harness is designed for heavy automation: 10k+ Runs and 200k+ model calls a day. That load can come from one agent or from a fleet. This reverses two earlier choices: one Run at a time per agent, and one store per agent.

- **Concurrent Runs.** An agent runs up to `max_concurrent_runs` top-level Runs in parallel (default 1). A Session takes one Run at a time, so work on a keyed thread waits behind the Run already using it. Each concurrent Run gets its own workspace area. Budgets are reserved before each model call, and Objectives use versioned updates, so parallel Runs cannot overspend or overwrite each other's progress. Steering names the Run or Session it targets.
- **Shared store.** Several agents may share one store. A Work item is claimed under a lease with a time limit and an owner token, and an agent that dies loses its lease, so another agent can take the item over. The store must therefore accept several concurrent writers, which replaces the earlier single-writer requirement.

## Considered Options

- **One Run at a time, one store per agent, fleets coordinating through Channels.** Rejected because a single slow Run stalls the whole agent, and fleet-level load needs shared, leased work.
- **Share one workspace between concurrent Runs, with file locks.** Rejected because locks do not stop one Run from reading another Run's half-written files.

## Consequences

- The default of 1 keeps the simpler single-Run behaviour until an Application opts in.
- This puts heavy pressure on the store choice from Q7 (one SQLite file). Its fit is re-evaluated against the data store requirements in `docs/research/data-store-requirements.md`.
