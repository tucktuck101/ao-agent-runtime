# Rebuttal ledger

The adversarial reviews are in [codex-critique.md](codex-critique.md) (CX-) and [fable-critique.md](fable-critique.md) (FB-). Each finding was taken back to the critic that raised it, one at a time. For each, I either defended the design or conceded.

- **Defended:** the critic accepted the defence; no fault.
- **Fault:** I conceded, or the critic rejected the defence. The design must change.
- **Partly:** part of the finding was defended and part stands as a fault.

| ID | Response | Critic verdict | Outcome |
|---|---|---|---|
| CX-01 | Conceded. Proposed: a claim epoch on our Work-item row, checked on every run-scoped write; journal start gates side effects | REJECT, closed if documented. Journal start alone does not fence execution: takeover must treat started actions as unresolved, never reissue them without reconciliation, keep the same idempotency key across attempts, and block recovery where downstream idempotency is unavailable | Fault |
| FB-01 | Conceded. Proposed: a separate tool-runner (different uid, no network, workspace only, Unix-socket RPC, resource limits, fail closed) | REJECT, closed if documented with three conditions: a separate pod in Kubernetes, not a sidecar; the socket on its own volume with the runner as server only; `agent/` never mounted writable in the runner | Fault |
| FB-02 | Conceded. Proposed: humans answer, edit, promote and approve only through an operator surface with credentials the runtime never holds; trust stamped at authenticated ingress; `promote` removed from agent grants; spend under-reporting stated as out of scope | REJECT, closed if documented with three additions: Work items the runtime submits (follow-ups, Sub-runs, schedule firings) are capped at the originating Run's trust, and operator-trust schedules fire outside the runtime; the data service derives Fact trust from source entries and the Work item, never from the runtime's label; the operator surface shows tool-call arguments from the stored Session entry, not text supplied by the runtime | Fault |
| CX-02 | Conceded. Proposed: a separate tool-runner container or pod (different uid, no network, workspace only, `agent/` read-only, resource limits, Unix-socket RPC, no credentials, fail closed) | PARTIAL, closed if documented: the runner is unprivileged, with no host namespaces, devices or container-daemon access; each execution sandbox mounts only the calling Run's workspace, never siblings'; tool subprocesses cannot reach the runner's control socket | Fault |
| FB-03 | Conceded. Proposed: the lease epoch from CX-01, plus a heartbeat off the event loop's critical path | REJECT, closed if documented with four conditions: the epoch check runs in the same transaction as the write; the Session lock carries the epoch and transfers atomically at takeover; on 409 the Harness kills the tool subprocess and stops the Run; the heartbeat is tied to a progress watchdog or bounded by the Run's wall-clock Budget | Fault |
| CX-03 | Conceded. Proposed: the Harness stamps trust on every entry; a Run's effective trust is the minimum over its Context and only goes down; generated entries inherit it; the data service derives Fact trust | PARTIAL, closed if documented: maintenance extraction and consolidation follow the same rule; workspace and local file content is external by default unless its provenance is trusted; the data service constrains the trust on submitted entries (it can never exceed the trust of the Work item the data service recorded); effective trust also drives later tool-policy checks | Fault |
| FB-04 | Conceded. Proposed: Harness-stamped entry trust; a Run's effective trust is the minimum over its Context; the data service derives Fact trust; external Memory shown only to Runs without external or destructive tools; sidecar trust labels on workspace files | REJECT, closed if documented: a drop in trust changes policy mid-Run; the operator configures result trust per tool; the capability rule also excludes read-class tools that send arguments off-host; trust is labelled per workspace area, not per file, and any Run with shell access to an area is tainted by it; the data service caps Fact trust at the Work item's ingress trust | Fault |
| CX-04 | Conceded. Proposed: a blob GC grace period; a backup manifest; a Harness-coordinated workspace checkpoint recorded in the database; an erasure ledger outside the backup, replayed on restore; post-recovery effects reported | PARTIAL, closed if documented: writers stay quiesced through both captures (or an exact replay boundary is defined); the manifest's blob set is pinned until the backup completes (or the backup duration is capped); an independently durable effect ledger (or downstream reconciliation, or blocking affected work) covers effects lost with the post-recovery state; erasure replay is durable and idempotent | Fault |
| FB-05 | Partly defended. Work items move to our own leased `work_items` table; pgmq kept for deliveries, maintenance and events, carrying IDs only, with per-agent queue names | PARTIAL: deliveries on pgmq withdrawn (defended). Still faults: maintenance jobs need epochs and one writer per scope, so they belong in the leased table; per-agent queue names need owner DDL at runtime, contradicting TD-10 and TD-11. Events not needed yet. Keeping pgmq for one outbox is a cost judgement for the maintainer, not a fault | Partly |
| CX-05 | Conceded. Proposed: agent vs replica; takeover only between compatible replicas (image digest, Extension versions, config hash); shared or local workspaces, with cross-host takeover disabled for local ones; a concurrency limit across replicas | PARTIAL, closed if documented: verify the workspace volume's identity and incarnation, not just the host; a lost workspace blocks resumption until it is restored or an operator explicitly authorises replanning (external-effect history kept); shared storage still uses CX-01 fencing; the concurrency limit is enforced atomically in the claim | Fault |
| FB-06 | Conceded. Proposed: keep the Run's identity; reserve the Session; a `parked` lease state outside recovery; control messages bypass; wall-clock Budget paused | REJECT, closed if documented: every exit from parked (answer, deny, expiry, cancel, config mismatch) appends a tool result; define how several tool calls in one turn behave (ungated ones run first, resume waits for all requests); expiry is applied by the data service; items queued behind a parked thread are exempt from shedding, aging, crash counts and the dedup window; the answer's free text cannot raise the Run's trust | Fault |
| CX-06 | Conceded. Proposed: `work_items` state machine; parking keeps the Run and the Session reservation outside crash recovery; answers and controls resume the same Run; admission picks from Session heads before priority | ACCEPT the revised design. Clarifications: expiry uses the atomic timeout transition; the reservation holds until the continuation finishes; claiming a resumed Run checks the epoch; answers and control decisions are durably audited | Fault (fix accepted) |
| FB-07 | Conceded. Proposed: agent vs replica; takeover only between compatible replicas; verified workspace identity and incarnation; a lost workspace blocks resumption; concurrency enforced in the claim | REJECT, closed if documented: execution identity is recorded, not required to match (routine deploys would otherwise strand Runs; re-check policy and continue with a note); takeover on shared storage switches to a new workspace incarnation or kills the old tool-runner first; the lease owner is a per-replica ID; the concurrency count uses a per-agent lock row and excludes Parked runs and expired leases. **Conflict with CX-05** on whether compatibility is required; to be resolved in the design update | Fault |
| CX-07 | Conceded. Proposed: the approval binds to operator, tool identity and version, destination, Effect class, argument hash and hashes of referenced files; a mismatch on resume invalidates it and asks again | PARTIAL, closed if documented: bind to operator-controlled, immutable deployment and account identities (an MCP schema hash or package version is not enough); ask again when those cannot be established; run approved immutable snapshots of referenced files, or use tool-specific binding rules that reject unsupported mutable dependencies (no check-then-use race) | Fault |
| FB-08 | Partly defended: the target is the maintainer's explicit requirement (ADR-0009). Conceded: stale requirement rows, no capacity model, per-agent partitioning not helping one large agent, unbounded growth | PARTIAL: "no source" withdrawn (defended). Still faults: ADR-0009 must say who set the target and why; the capacity model must come before M1's data-layer slice; the roadmap must schedule a load test at the target; a cap on active Facts with archival needs ADR-0011's "nothing is forgotten automatically" amended | Partly |
| CX-08 | Conceded. Proposed: restate RLS as defence in depth; the principal set once per request by middleware; a `scope_grants` table; per-operation policies; no agent promotion; checks when expanding linked sources | PARTIAL, closed if documented: an immutable principal is an application invariant, not a database guarantee (a SECURITY DEFINER wrapper doesn't stop direct `SET`); context is applied transaction-locally on every pooled connection used; policies cover DELETE, with INSERT/UPDATE `WITH CHECK` blocking ownership or scope reassignment | Fault |
| FB-09 | Partly defended: full four-channel memory is the maintainer's deliberate product decision. Conceded: no evaluation gate, keyword search isn't BM25, no raw-evidence search | PARTIAL: the scope itself is withdrawn (defended). Still faults: the decision to override the research must be recorded in ADR-0011 (staged retrieval, deferral and evaluate-first listed as rejected options, with the maintainer's reason); gate thresholds set before measuring, including poisoning and deletion-correctness cases; real-model evals funded on the roadmap; any BM25 extension must fit CloudNativePG's supported extensions | Partly |
| CX-09 | Conceded. Work items and maintenance jobs move to our own RLS-protected tables; pgmq is kept only as a service-internal delivery outbox carrying IDs, with fixed queue names and upgrade-conformance tests | ACCEPT the revised design. Clarifications: tenant-facing APIs never expose queue contents or resolve message IDs through privileged lookups; authorisation, recipient and payload come from the referenced outbox row; the exception to "every table has agent_id" is documented; worker privileges are constrained; conformance covers transactional enqueue, reference resolution and duplicate delivery | Fault (fix accepted) |
| FB-10 | Conceded. Proposed: a memory-decisions log replayed on rebuild; content-hash tombstones; blob expiry suspended for pending extraction; the claim restated as "re-derivable, non-deterministic, costly" | REJECT, closed if documented: tombstones keyed on source entries and subject, not content hash; a human edit stored as a self-contained operator Fact; promotions not replayed onto re-derived text (it goes back to quarantine); the decision log covered by the deletion cascade and backups; a ceiling on how long pending extraction can suspend blob expiry | Fault |
| CX-10 | Conceded. Proposed: a durable attempt record with a worst-case reservation from a versioned price table before sending; Harness-owned retries; unknown outcomes settled at the full amount; dead-replica reservations settled; time zone per agent; covers every model and embedding call | ACCEPT the revised design. Clarifications: reservation checks all applicable limits atomically before sending; settlement is idempotent across recovery and late responses; it bounds provider-enforced output limits and all billable input types; the guarantee is described as a cap under the configured price schedule, not the actual invoice | Fault (fix accepted) |
| FB-11 | Conceded. Proposed: audited entry-level redaction; a subject index; secrets scrubbed at write; encryption a Must (volume plus application-level, per-agent keys); "immediately" restated; archival keeps data addressable | REJECT, closed if documented: redaction cascades to derived copies (compaction summaries, handoff and Run notes, Work-item payloads, the idempotency result store, delivery records); scrubbing happens before the model sees content, and scrubbed arguments still match the approval hash; application-level encryption conflicts with server-side search and adds nothing if the service holds the keys, and per-agent shredding doesn't serve per-person erasure (so rethink); a best-effort index doesn't meet the Must (add an operator-reviewed keyword sweep, or downgrade it) | Fault |
| CX-11 | Conceded. Proposed: tombstones keyed on source, subject and scope; deletion epochs checked by maintenance; retraction notices to active Runs; a full inventory of data classes; forget and erasure distinct; access revoked at once, blobs removed by later GC | PARTIAL, closed if documented: stop or reset affected in-flight Runs, invalidate pending generations, and check deletion epochs on their later writes and effect gates; define whether `forget` suppresses regeneration; enforce or support erasure of config and prompt snapshots; explicitly exclude telemetry from the erasure guarantee, with safe capture defaults; migrate the append-only Session contract to allow audited redaction | Fault |
| FB-12 | Conceded. Proposed: the CX-10 accounting design, plus a guaranteed 10% minimum share of the daily Budget for memory maintenance and a backlog alert | REJECT, closed if documented: derive each call's `max_tokens` from the remaining Budget, so the reservation is a limit the provider enforces; mark rows settled at the full amount as estimated and reconcile them; refuse a model missing from the price table; define when an unused maintenance share is released and what happens once the backlog passes the alert | Fault |
| CX-12 | Conceded. Proposed: evidence references (don't block expiry) vs pins (block expiry: Memory citation, extraction capped at 30 days, approval snapshot, backup manifest); GC after expiry with no pins plus a grace period; expired stubs in reads and exports; re-derivation limited to retained content | ACCEPT the revised design. Clarifications: pin creation, expiry and GC claiming are coordinated atomically; the 30-day extraction cap is an explicit loss policy that is surfaced, and affected jobs never report complete extraction; backup pins survive process failure until the backup completes or is abandoned | Fault (fix accepted) |
| FB-13 | Conceded. Proposed: expand/contract migrations supporting N and N-1; online DDL as separate steps; outages paused and retried within a 15-minute window, not counted as crashes; a `/v1` compatibility policy; JWT keys in the database; S3 before more than one data-service replica; drain on shutdown | REJECT, closed if documented: the data service suspends lease expiry for a grace period after its own downtime (otherwise the 5-minute lease defeats the outage window); Harness deploys stop claiming on SIGTERM, let in-flight tools commit and release the lease at a turn boundary; concurrent index builds are done per partition; a per-agent client-version metric supports the deprecation window; state where the key that encrypts the JWT signing keys lives | Fault |
| CX-13 | Conceded. Proposed: iterative HNSW scans with scan bounds; partitions by agent and scope, with exact search for small partitions; the embedding model chosen per scope; candidate and graph fan-out limits; timeouts; per-agent admission; p95 targets verified by a load test; a cap on active Facts | PARTIAL, closed if documented: define a physical scope key for partitioning, handling Facts with several scopes, queries across scopes and growth in partition count; global admission and fair sharing across the fleet, not only per agent; test retrieval quality alongside latency, and surface truncation and timeouts rather than returning "nothing known"; latency and capacity numbers are targets until measured; distinguish latency excluding embedding from end-to-end recall latency | Fault |
| FB-14 | Conceded. Proposed: static secrets restated as long-lived and limited to dev and compose, with Kubernetes ServiceAccount tokens and SPIFFE for production; TLS required on the runtime-to-data-service hop; RLS restated; a replica ID in the token | REJECT, closed if documented: compose (the only deployment on the roadmap) has no production identity, so say so or add the Kubernetes provider to the roadmap; the data service mints the replica ID at token exchange, never self-declared; tokens carry identity only and grants are checked per request; uploading full blob content is required to gain an ownership row, so knowing a hash is not enough | Fault |
| CX-14 | Conceded. Proposed: earliest-deadline selection from Session heads; weighted fair sharing across agents and sources; a control path plus one reserved slot per agent; queue-age and fairness metrics | PARTIAL, closed if documented: state the waiting-time bound under explicit capacity assumptions (occupied slots, Session predecessors, parking, overload); define how fair sharing composes with deadline selection; a reserved slot fails when `max_concurrent_runs=1`, so process cancellations and answers outside Run slots, and give resumption and recovery borrowable capacity within the configured bound | Fault |
| FB-15 | Conceded. Proposed: an `egress` flag on each tool alongside its Effect class; operator-declared classes (MCP annotations never trusted; undeclared means external plus egress); ADR-0008 reworded; `forget` as a soft tombstone, never a purge | REJECT, closed if documented: egress approval uses the Run's effective trust; Channel deliveries and Outcome reports to outside recipients are egress too; declarations bound to tool name and schema hash, and a changed definition counts as undeclared; `forget` denied or queued when the Run's effective trust is below the Fact's, and audited | Fault |
| CX-15 | Conceded. Proposed: expand/contract with N and N-1 supported; online DDL as separate resumable steps, per partition; old instances drain; idempotent recorded steps; rollback by redeploy; a rollout sequence; Application migrations run by the operator into a registered schema | PARTIAL, closed if documented: compatibility in both directions (the old binary must tolerate the expanded schema); contract only once incompatible consumers are gone, backfills have finished, and the rollback version no longer needs the removed structures; resuming inspects and repairs catalog state (invalid indexes), not just reruns statements; the rollout sequence is a test requirement until it has been executed | Fault |
| FB-16 | Conceded. Proposed: GC grace period and pinned manifest; writers quiesced for both captures with a checkpoint ID; an erasure ledger outside the database, replayed on restore; a separate effect ledger to detect effects after the recovery point | REJECT, closed if documented: quiescing contradicts R20's "while the agent runs" and stalls the fleet, so restate R20 and say restores are only at checkpoints; the outside ledger must replay all security state, not just erasures (revoked secrets, quarantine, tombstones, consumed approvals); define the effect ledger's write order and failure handling, or drop it and block every Work item that was unfinished at the recovery point | Fault |
| CX-16 | Partly defended: the four-channel memory scope is the maintainer's product decision. Conceded: a raw-evidence search tool in the baseline; memory-bench as a decision gate with thresholds set before measuring and cases for quiet Runs, contradictions, poisoning and deletion; staged build with failed stages disabled; real-model evals funded | ACCEPT. Conditions: record the maintainer's scope decision; include cost, latency and safety thresholds alongside retrieval quality; a disabled stage is an unmet part of the target, not delivered | Defended (with conditions) |
| FB-17 | Partly defended: ports where a swap is expected (the maintainer asked for an extensible engine). Conceded: regroup into CoreStore (transactional, Postgres only), MemoryIndex, BlobStore and EventBus; drop the in-memory fake in favour of HTTP-boundary fixtures; a separate `ao_contracts` package; Application schemas reached only through operator-registered server-side operations, otherwise deferred | PARTIAL: ports with a named swap and no cross-port transaction withdrawn (BlobStore now, EventBus once events exist). Still faults: MemoryIndex must be a derived index (Facts stay in CoreStore, which re-checks authorisation after retrieval); recorded fixtures regenerated and verified against the real service; server-side Application plugins run under a database role confined to `app_<name>` | Partly |
| CX-17 | Partly defended: full content visibility is the maintainer's deliberate choice. Conceded: contradicts GenAI convention defaults without saying so; content leaves the deletion, grant and backup boundary; stale TD-20 wording. Proposed: content capture by deployment profile (dev on, production off) | PARTIAL: production controls accepted (defended). Still faults: dev capture must be an explicit, visible profile choice, with unknown or default deployments content-off and no ambient exporter redirecting content without approval; content size and buffering limits enforced before export; collector exposure, persistence, retention and erasure exclusion documented; content mapping follows the pinned conventions version (events and/or spans) | Partly |
| FB-18 | Conceded. Proposed: M0.5 design closure; a thin M1; M2a/M2b; human-in-the-loop before Extensions and MCP; staged memory with gates; Docker and the Kubernetes identity provider in M6; a load test before M5; compose from M1 | REJECT, closed if documented: per-entry provenance in M1's entry envelope; authenticated ingress and trust stamping in M2b; erasure and redaction, backup and restore, and an N/N-1 upgrade test placed before M5; a Kubernetes identity provider needs a Kubernetes deployment to test (add one or stay compose-only); a memory-growth load test after M5; say where Objectives, keyed threads, Sub-runs and web access now sit | Fault |
| CX-18 | Conceded the factual error. Corrected rationale: stay on Postgres 18 because of pgmq's supported range (15–18), not pgvector | PARTIAL, closed if documented: say that our vendored, unversioned SQL-only install needs an explicitly maintained upgrade procedure (pgmq's versioned SQL-only install does support upgrades); distinguish upgrading pgmq objects from upgrading Postgres | Fault (minor) |
| FB-19 | Partly defended: content capture on the terms Codex accepted (explicit profile, off by default, limits before export, erasure exclusion documented). Conceded: long-parking spans split per active segment with links; defined metrics and example alert rules; Human requests that expire to deny emit an alert | PARTIAL: capture objection withdrawn on those terms (defended), provided architecture.md drops "defaults: both on" and choosing the capture profile states it voids the erasure guarantee for exported content. Still faults: offer a reference-based visibility profile (spans carry Session and entry IDs; a viewer fetches content from the data service, under grants and erasure); the scheduler-heartbeat alert fires on absence, from the data service's last-seen record | Partly |
| CX-19 | Conceded. Proposed: ADR-0014 states both lifecycles (static secrets long-lived and only for dev and compose; Kubernetes ServiceAccount tokens for production, with a Kubernetes test deployment); immediate revocation, rotation with overlap, rate limits, audited issuance; the data service mints the replica ID; an incident procedure | PARTIAL, closed if documented: each access token is bound to its issuing credential ID or revocation generation, checked per request; the same for Kubernetes-issued tokens when the workload or credential is revoked; "dev and compose" is an explicit support policy, not a claim that compose can't be production or hold sensitive data | Fault (minor) |
| FB-20 | Conceded. Corrected rationale: stay on Postgres 18 because of pgmq's 15–18 support; use pgmq's versioned SQL-only install; document pgmq upgrades separately from Postgres upgrades; dropping pgmq is the fallback | REJECT, closed if documented: the versioned install is client-provided (Rust `pgmq-cli`, or pgmq-py's installer, whose upgrade support is unverified), which contradicts TD-3 and TD-4, so amend both; define the ordering between pgmq installs and our migration runner, and include the pgmq version in the data service's startup schema check | Fault (minor) |
| FB-21 | Conceded. Proposed: index and partition DDL only in the operator-run migration job; the service role has no DDL; exact-search fallback when no index exists; TD-11 reworded | REJECT, closed if documented: per-scope partitions are infeasible (thousands of subject and thread scopes, each with an HNSW index), so partition by agent only and filter scope as a column (this **overrides the CX-13 proposal**); require iterative scans, or exact search for small scopes; model registration rejects dimensions above 2,000 or indexes a `halfvec` cast; a default partition so unprovisioned agents can insert; a row-count bound on exact-search fallback | Fault (minor) |
| FB-22 | Conceded. Proposed: deadline-based selection with fair sharing and a stated wait bound; a full queue rejected at intake (429/503) before acceptance; queued items expire only by an operator-set TTL, recorded as an Outcome | REJECT, closed if documented: fair sharing across agents has nothing to share (each agent claims only its own items), so drop it (this **tensions with CX-14**; resolve as fairness across sources within an agent, plus database-level admission across agents per CX-13); define what a full queue does to schedule firings (apply the missed-run policy) and exempt internal items (answers, expiries, resumes); the wait bound and TTL exclude items queued behind a parked thread | Fault (minor) |
| FB-23 | Conceded. Proposed: default embedder is a configurable OpenAI-compatible endpoint; without one, semantic search is disabled with a startup warning; the briefing uses keyword and recency only, and semantic search stays in `recall`; latency stated separately for the query and end to end | REJECT, closed if documented: the semantic channel stays off until the backfill of existing Facts completes, and the backfill is charged to a Budget; a disabled channel shows in `/status` and a metric, and the FB-09 gates also run for the three-channel configuration; the embedding model goes in the price table, and the data flow to a second vendor is documented; add embedding and `memory.model` settings to the agent.yaml example | Fault (minor) |
| FB-24 | Conceded. Proposed: `done_when` commands run on a read-only workspace snapshot with a separate identity, should check outside state, and the docs say agent-authored inputs are no stronger than self-assessment; a Run skips extraction only if it is quiet in every observed respect, not on the model's Outcome; TD-18 reclassified as visible | REJECT, closed if documented: the tool runner has no network, so checking outside state needs an operator-declared tool with its own egress, not a runner command; the evaluator gets no tools, receives evidence as data blocks, and requires a human when evidence is externally tainted; an empty Run note makes extraction a no-op with no model call, and polling volume goes in the capacity model | Fault (minor) |
| FB-25 | Conceded. Proposed: schedules fire from the data service with one leader (advisory lock), registered at deploy; a `timezone` field; Objective reconciliation once per config version in the deploy step | REJECT, closed if documented: skip leader election (advisory locks break behind a transaction-mode pooler), and let any replica claim due schedule rows with `SKIP LOCKED` under a unique `(schedule_id, fire_time)` key; schedules registered by Extensions in code need a deploy-time export step or capped trust; define one deploy command and its operator credential (compose included), and a replica on an inactive config version stops claiming; pin croniter's major version (7.0.0 changed meanings) and document skipped and repeated local times | Fault (minor) |
| FB-26 | Partly defended: the design records cache hits rather than promising them; volatile parts already go last. Conceded: a fixed tool list per Run with trust drops enforced in policy; tool-result clearing only at compaction; a configurable `cache_ttl` | PARTIAL: the claim that the design promises cache hits is withdrawn (defended). Still faults: keyed threads swap tool lists between Runs of different trust, so use one list for all trust levels and gate in policy, or accept and record the miss; `cache_ttl` set per source with a 5-minute default (the 1-hour option doubles the write price) | Partly |
| FB-27 | Conceded. Bring every module docstring, README, AGENTS.md, the vision's supersession note (including standalone operation, minimal dependencies and multi-agent scope) and the technical-decisions introduction in line | REJECT, closed if documented: also list the vision's "primarily through YAML configuration" success criterion as superseded, or explain how a config-only agent still meets it | Fault |

## Contradictions still open (Codex, after the rebuttal round)

- ADR-0013 and TD-9 (deny-by-default) vs M-1 (implicit access to an agent's own resources): make the default grant explicit.
- ADR-0008's "no internet access by any means" vs network-capable MCP and Extension tools: narrow the invariant (covered by the FB-15 rewording).
- ADR-0013's zero-trust claim must explicitly exclude trusted in-process Application code and its dependencies.
- ADR-0012 and 0013 portability claims: specify supported Kubernetes, container-runtime and extension-image prerequisites.
- Technical-decisions introduction ("no visible change") vs TD-18 (no extraction for quiet Runs): reclassify TD-18 as visible behaviour.

## Contradictions still open (Fable, after the rebuttal round)

- ADR-0012 still justifies pgmq by FIFO groups and topics; rewrite it either way.
- ADR-0011 says `reflect` runs as a Sub-run; TD-19 and the roadmap make it an inline loop first.
- ADR-0011 says every Run ends with a Run note; say whether a Run that skips extraction still writes one.
- ADR-0011 rejects Hindsight for "Postgres-specific storage" while ADR-0012 adopts it; replace the reason.
- ADR-0006 lists "no outbound network" and "no writes outside the workspace" as external-only limits; rewrite under one tool list, policy gating and effective trust.
- The glossary's Runtime environment must separate the Harness container (providers, MCP, OTLP) from the tool runner (workspace only).
- R20's "while the agent runs" vs quiesced backups is unsettled.

## Tally

| Outcome | Codex | Fable |
|---|---|---|
| Defended (critic accepted, with conditions) | 1 (CX-16) | 0 |
| Partly defended | 1 (CX-17) | 6 (FB-05, 08, 09, 17, 19, 26) |
| Fault, revised fix accepted | 4 (CX-06, 09, 10, 12) | 0 |
| Fault, closes once documented with the critic's conditions | 13 | 21 |
| **Total** | **19** | **27** |

No finding was dismissed outright. Every fault has an agreed direction; none is closed until the design documents are rewritten to include the critic's conditions.

## Scope change after the review (ADR-0015)

Revisiting the load target replaced ADR-0009 with [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md): team-tier agents with no replicas, a few concurrent Runs inside one process, a database and data service per agent on a shared Postgres server, and an external orchestrator between agents. Effect on the findings:

| Finding | Effect |
|---|---|
| CX-05, FB-07 | Closed by scope: no takeover between replicas or agents. Restart recovery on the same workspace still has to verify the workspace's identity and incarnation |
| CX-09, FB-05 | Closed by scope: pgmq dropped; delivery uses an outbox table; Work items and maintenance jobs live in our own leased tables |
| FB-20, CX-18 | Closed by scope: the pgmq-driven Postgres pin is gone; choose the major version on its own merits |
| CX-08, FB-14 (RLS parts) | Mostly closed: a database per agent removes row-level security between agents; scopes inside one agent still need it, and identity binding to the right agent database still applies |
| CX-13, FB-21, CX-14, FB-22 (fleet parts) | Fleet fairness and isolation between agents are gone; scope filtering, scan bounds, deadline selection and fair sharing across sources inside one agent remain |
| CX-15, FB-13 | Reduced: each agent's database migrates with its own data service; compatibility in both directions and online DDL still apply within one agent |
| FB-08 | Closed: the target is now evidenced by a stated use case, recorded with who set it and why; the capacity model and load test remain |
| CX-01, FB-03 | Remain: concurrent Runs and restart recovery still need claim epochs and fencing, but only within one process |

All other findings are independent of scale and remain as recorded.

## Maintainer decisions after the review

Taken one at a time after the load-target change. They resolve the remaining open questions from the rebuttal round.

| # | Decision |
|---|---|
| 1 | **Backups:** a brief, bounded pause per agent (at most about 2 minutes, otherwise give up and retry) covering the database snapshot, workspace snapshot and blob manifest together; restores to checkpoints only; every Work item unfinished at the checkpoint is blocked for operator review after restore (no separate effect ledger); an erasure and security ledger stored outside the database (erasures, revoked credentials, quarantine decisions, used approvals) is replayed after restore. R20 becomes "backed up with at most a brief, bounded pause per agent". |
| 2 | **Telemetry:** three explicit profiles. `metadata` (the default for any deployment that doesn't choose): no content. `reference` (recommended for visibility): spans carry Session and entry IDs, and `ao inspect` fetches content from the data service, still covered by permissions, deletion and backups. `content`: full content, opt-in only, with separate secret scrubbing, size limits before export, and a startup warning that exported content is outside the deletion guarantee. |
| 3 | **Memory budget:** a protected floor for memory upkeep, 10% of the daily Budget by default; any unused part is released to Runs at a set local time; an alert if the backlog stays above its threshold for 24 hours, with an optional temporary increase. |
| 4 | **Memory delivery:** the four-channel target is kept and built in stages: A (Run notes, remember/forget, BM25 keyword search, `search_sessions` over raw history), B (semantic), C (Entities, graph, time-based), D (Observations, `reflect`). Each stage has quality, cost, latency and safety thresholds set before measuring, tested with `ao memory-bench` plus a replay set from real Sessions. A stage that misses its gate ships switched off and is reported as not delivered. |
| 5 | **Operator surface:** an operator API on each agent's data service, with operator credentials the agent never holds, used through the `ao` CLI (`ao approve`, `ao memory`, `ao delete`) or by an orchestrator. Trigger intake and trust stamping run in the data service. `ao deploy` reads `agent.yaml` and `grants.yaml` (a minimal one is generated) to provision the database, run migrations, and register schedules and Objectives. The vision's "primarily YAML" criterion holds, with one extra command. |
| 6 | **Tool runner:** Docker always. Tools run only in the tool-runner container on every host, and there is no unsafe local mode. |
| 7 | **Identity:** compose uses a per-agent Docker secret exchanged for short-lived tokens over TLS. Each token records the secret that issued it, so revoking the secret revokes its tokens, and issuance is audited. The support policy is stated plainly. A later milestone adds Kubernetes (CloudNativePG, NetworkPolicies, ServiceAccount identity). |
| 8 | **Erasure and encryption:** audited entry-level redaction that reaches derived copies; a subject index plus an operator-reviewed keyword sweep (`ao delete --subject … --sweep`); exclusions documented (backups until expiry with erasure replay, the `content` telemetry profile, data already sent to providers); volume encryption plus TLS on every connection; encryption inside the application dropped; secrets scrubbed before the model sees them and before storage. |
| 9 | **Roadmap:** M0.5 design closure (doc rewrite, capacity model, sandbox spike, threat model), then M1 thin slice, M2a durable work, M2b always-on, M3 human-in-the-loop, M4 Extensions and MCP, M4.5 operations, M5 memory stages, M6 Objectives and threads, M7 packaging and examples; later: Kubernetes, replicas, Sub-runs, web access. |

# Round 2

Reviews: [codex-critique-2.md](codex-critique-2.md) (CX2-) and [fable-critique-2.md](fable-critique-2.md) (FB2-). This round, technical faults were fixed directly by spec subagents (`docs/design/*.md`), and faults that change behaviour were escalated to the maintainer. Maintainer decisions were not defended as requirements.

## Maintainer decisions (round 2)

| # | Findings | Decision |
|---|---|---|
| 1 | CX2-04, CX2-05, FB2-05, FB2-07, FB2-09 | **Topology A:** one data platform per factory: one data service routing by agent credential, an ingress gateway and a delivery worker (no database credentials), one Postgres with a database per agent behind PgBouncer, connection allocations and quotas per agent; fleet-wide backup and restore with per-agent logical export and import |
| 2 | FB2-01 | **Trust gates sinks, not tools:** provenance on every entry; per-agent destination allowlists; approval for non-allowlisted or credentialed effects when the Run has seen external content; external Memory labelled, not hidden; approvals per day as a design metric |
| 3 | CX2-02, FB2-02 | **Trust across agents:** a ceiling per ingress credential (the orchestrator defaults to external); Outcomes carry signed provenance; the receiver takes the minimum; routing credentials separate from operator authority |
| 4 | FB2-03, FB2-04 | **Credential broker and egress proxy** in the data platform: the tool runner's only route is the broker; allowlisted destinations only; credentials never in the Harness or runner; approvals enforced at the broker; stdio MCP servers sandboxed; ADR-0008 reworded to "no general internet access" |
| 5 | FB2-08 | **Targets from the workload:** per agent 500 Runs/day, about 20 model calls per Run, 10k calls/day, 4 concurrent, 10 Triggers/s bursts; up to 20 agents per platform; a shared provider rate limiter. **No daily Budget by default** until one is set (the $50 default was dropped after it proved inconsistent with 500 Runs/day) |
| 6 | CX2-06, FB2-12 | **Orchestrator contract:** correlation IDs, exactly one result each, the versioned `ao.result` schema, signed webhook delivery with acknowledgement plus lookup, signed artefact links, machine results separate from human notifications |
| 7 | FB2-15 | **Operator principals:** individual identities; service credentials never approve; relayed approvals carry the person's identity through a trusted integration; separate `approval` and `question` requests |
| 8 | CX2-08, FB2-20 | **Erasure reach:** complete inside the platform (archives, workspaces, hashed ledger), cascading along lineage across agents, an erasure event to registered callbacks, the outside boundary documented |
| 9 | FB2-11 | **Workspaces:** persistent areas declared in agent.yaml (one writer at a time, provenance per area) plus per-Run scratch deleted after 24 hours; size limits |
| 10 | FB2-18, FB2-19 | **Roadmap:** M0.5 design closure with exit criteria; M1 walking skeleton driven by n8n; M2 durable work; M3 always-on; M4 human-in-the-loop; M5 factory slice; M6 memory stages gated on the slice's replay set; M7 operations hardening; M8 Objectives, threads, examples |
| 11 | FB2-25 | **Viewer:** a read-only, per-operator, view-audited endpoint on the data service, linked from traces |
| 12 | FB2-21 | **No server-side plugins:** a scoped per-agent document store instead |
| 13 | (spec follow-up) | **auto_effects:** configurable, default empty; every credentialed action asks; approvers choose "allow once" (intended default) or "always allow", which updates the egress config as an audited change |
| 14 | (spec follow-up) | **Inbound Channels:** adapters in the ingress gateway for webhooks (built-in generic, GitHub, Slack) and connector containers for polling sources; never inside the Harness |

## Technical fixes

Written by spec subagents and then integrated into the ADRs and architecture:

| Spec | Round-2 findings addressed |
|---|---|
| [execution.md](../design/execution.md) | FB2-10, FB2-11, FB2-13, FB2-14, FB2-22, FB2-27, CX2-07, CX2-09 |
| [memory.md](../design/memory.md) | CX2-03, FB2-16, FB2-17, FB2-18 (gating) |
| [operations.md](../design/operations.md) | FB2-08 (budgets, rate limiter), FB2-23, FB2-24, FB2-25, FB2-26 |
| [data-platform.md](../design/data-platform.md) | CX2-01, CX2-04, CX2-05, FB2-05, FB2-06, FB2-07, FB2-09, FB2-20, FB2-21 |
| [trust-and-egress.md](../design/trust-and-egress.md) | FB2-01, FB2-02, FB2-03, FB2-04, CX2-02 |
| [orchestration-and-operators.md](../design/orchestration-and-operators.md) | CX2-06, CX2-08 (callbacks), FB2-12, FB2-15 |

Technical decisions Main took during integration: the CONNECT request line in cleartext on the isolated internal network is an accepted exception to "TLS on every connection" (TLS inside the tunnel is end to end); the default Harness provider route is through the broker tunnel.

# Round 3

Reviews: [codex-critique-3.md](codex-critique-3.md) (CX3-01..17, CX3-S1..S7) and [fable-critique-3.md](fable-critique-3.md) (FB3-01..37, FB3-S01..S22). First round under the simplification mandate in [review-brief.md](review-brief.md).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 1 | 13 | 3 | 2 |
| Fable | 0 | 8 | 29 | 6 |

No finding was rebutted. Every Critical and Major finding was accepted, or closed by a simplification that removed the mechanism it attacked.

## Pre-round decision

Approval default: every credentialed action not in `auto_effects` asks, whatever the Run has seen. Exposure no longer decides whether to ask; it still governs Memory labelling, `forget` and what approvers see. Off-allowlist effects also ask (or are refused where the host is set to refuse).

## Maintainer decisions (round 3)

All visible simplifications were accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | FB3-S06, CX3-04, FB3-07 | **M1 trimmed:** Postgres, data service, broker, Harness, one slot; n8n reads Results by GET. Outbox, delivery and webhook signing move to M2. Interfaces carry incarnation and epoch from M1 |
| 2 | FB3-S02 | **Zero-pause backup:** base backup, WAL archive (RPO about 2 minutes), continuous blob copy, recovery mode. Replaces the fleet Checkpoint (round-1 decision 1) |
| 3 | FB3-S03 | **No signed attestations:** Results are resolved by reference inside the platform. Cross-platform provenance: Later |
| 4 | FB3-S04 | **No confidentiality labels:** no private Memory scopes in v1 |
| 5 | FB3-S05 | **Private persistent areas per slot**, replacing shared gated areas |
| 6 | FB3-S07 | **No built-in inbound adapters or connectors;** the orchestrator handles inbound Channels. The ingress gateway leaves the default topology. Reverses round-2 decision 14 |
| 7 | FB3-S09 | **Ledger** out of M1; later holds only erasure and security records |
| 8 | FB3-S10 | **No shared provider limiter;** per-agent provider workspaces or projects with provider-side limits |
| 9 | FB3-S11 | **Daily-budget machinery deferred** (reconciliation, memory floor, boost, daily scopes) until a daily cap is requested |
| 10 | FB3-S12 | **MCP deferred** to Later (exclusive host leasing when built) |
| 11 | FB3-S15 | **No internal PKI or TLS on single-host Compose;** TLS on every connection crossing a host. Narrows round-2's "TLS on every connection" |
| 12 | FB3-S17 | **Archival deferred** to Later |
| 13 | FB3-S19 | **No `content` telemetry profile;** the viewer is the visibility path |
| 14 | FB3-S20 | **Three operator roles:** viewer, approver, admin |
| 15 | FB3-S21 | **No lineage cascade;** erasure uses the subject index plus a complete scan of every agent |
| 16 | CX3-S6 | **Orchestrator Pattern A only** at first |

## Technical resolutions

Applied by spec owners from a single resolution contract:

- **Simplifications:**
  - PgBouncer removed; per-agent psycopg pools plus `CONNECTION LIMIT` (CX3-S1, FB3-S01).
  - `pg_textsearch` replaces the bespoke BM25, with a spike in M0.5 and built-in full-text search as the fallback (CX3-S2).
  - Engine ports collapsed to the HTTP client, retrieval seam and `BlobStore` (CX3-S3, FB3-S22).
  - Delivery runs as a module in the broker process (CX3-S4, FB3-S08).
  - Borrowed slots removed (CX3-S5).
  - Scratch retained by rename, not tar export (FB3-S13).
  - Migration machinery reduced to expand-only until the first contract migration (FB3-S14).
  - Review residue removed from the specs (CX3-S7, FB3-S16).
- **Approval binding (CX3-01):** the broker derives the canonical outbound operation and its digest at approval time and compares it at send. Raw tunnel traffic cannot be approved.
- **Erasure:**
  - A server-side read set per Run and an erasure fence checked atomically by Result writes, journal start and permits (CX3-07).
  - A complete streaming scan rather than ranked search (CX3-08).
  - An explicit erased Result form (CX3-09).
- **Recovery and cursors:**
  - A recovery claim (`recovering` state) before repair writes (CX3-11).
  - Result cursors carry a restore generation (CX3-13).
  - Blocked items are never auto-failed; the orchestrator gets a non-terminal notification (FB3-05).
- **Isolation:**
  - Docker `isolated` gateway mode on every slot and Harness network, with Engine 28+ (FB3-01).
  - A pre-forked reaper kills tools even when the PID limit is full (CX3-06).
  - Platform-owned per-agent networks connected at runtime (FB3-08).
- **Other:**
  - Fact cap enforced by retirement (CX3-14).
  - Parks and blocks never refuse the Human request for lack of stash space (FB3-02, FB3-16).
  - Scrubbing on workspace reads limited to known secret values (FB3-03).
  - A durable router inbox (CX3-05).
  - Redirect and `Link` handling in the broker (FB3-14).
  - Every cross-document contradiction (FB3-17..37, CX3-15..17) resolved to a single owning document.

# Round 4

Reviews: [codex-critique-4.md](codex-critique-4.md) (CX4-01..15, CX4-S1..S3) and [fable-critique-4.md](fable-critique-4.md) (FB4-01..17, FB4-S01..S14).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 1 | 12 | 2 | 0 |
| Fable | 0 | 5 | 12 | 2 |

No finding was rebutted. Most faults sit in mechanisms introduced in round 3 (canonical-operation binding, private areas, timeline generation, erasure fence) or are dependencies left by round-3 removals (the Relay).

## Maintainer decisions (round 4)

All accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | FB4-S02 | **No Slack Relay in v1:** approvals through `ao approve`/`ao answer` or the viewer; the orchestrator gets `human_request.opened` and may post a notice. Reverses round-2 decision 7 |
| 2 | FB4-S03 | **No Results by reference:** orchestrator credentials fixed at `external`; no `attested_result`, `declassify` or cross-database intake read |
| 3 | FB4-S04 | **No pre-call budget reservation:** charge at settle; overshoot of at most one call |
| 4 | FB4-S05 | **No processing acknowledgement:** at-least-once delivery plus router inbox and cursor reconciliation |
| 5 | FB4-S06 | **Hash chain only in the ledger,** not in database audit tables |
| 6 | FB4-S07 | **Areas are always external;** no area trust labels |
| 7 | FB4-S09 | **Memory Stages C and D to Later;** M6 delivers A and B |
| 8 | FB4-S12 | **Approvals invalidated at restore,** not tracked as consumed |
| 9 | FB4-S14 | **n8n only tested;** Kestra documented |

## Technical resolutions

- **Simplifications:**
  - The broker builds credentialed effect requests itself from the canonical operation, with a closed header set (CX4-S2; closes CX4-01).
  - Derivation lives in the shared contracts module, with no broker call (FB4-S10).
  - Erasure resets area copies instead of scanning them (FB4-S01).
  - Memory uses the authoritative Exposure record (CX4-S1).
  - One delivery transport table (CX4-S3).
  - No in-memory storage fake; recorded fixtures instead (FB4-S08).
  - Priority plus FIFO admission with per-source caps (FB4-S11).
  - No broker effect-receipts file (FB4-S13).
- **Approval binding:** `git_push` takes an explicit repository (FB4-02); the git receive-pack discovery and probe requests are classified (FB4-12).
- **Parking:** the stash carries a git bundle of the commit that a pending effect references (CX4-04, FB4-01).
- **Recovery:**
  - The recovery claim covers `recovering` and `resumable` items (CX4-03, FB4-06).
  - Reaper completion is checked through `/proc` (CX4-02).
  - Areas reset when over quota (FB4-07).
- **Erasure:**
  - A typed read set (CX4-05).
  - An erasure hold that pauses new claims (CX4-06).
  - An `ao.result.erased` event and a new sequence number for the erased Result (CX4-07).
  - A ledger-sequence boundary for export and import (CX4-09).
  - A single lock order (FB4-10).
- **Restore:**
  - The cursor generation is `(timeline, dataset_epoch)`, with a Postgres major-upgrade procedure (CX4-08, FB4-03).
  - Results carry their generation (FB4-14).
  - Blob copy runs outside the heavy-job slot (CX4-10).
  - Import goes into an empty database (CX4-13).
- **Other:**
  - Provider isolation narrowed to what per-workspace keys actually give (CX4-12).
  - M1's hidden scope listed (FB4-04).
  - Test milestones made explicit (CX4-14).
  - Operator role administration given a single owning document (FB4-16).

# Round 5

Reviews: [codex-critique-5.md](codex-critique-5.md) (CX5-01..13, CX5-S1..S4) and [fable-critique-5.md](fable-critique-5.md) (FB5-01..21, FB5-S01..S14).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 0 | 9 | 4 | 0 |
| Fable | 0 | 3 | 18 | 1 |

First round with no Critical finding. No finding was rebutted. The Majors sit at the edges of round-4 mechanisms: export and import, slot-side erasure, cursor generations, and the caller-built read path.

## Maintainer decisions (round 5)

All accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | FB5-S01 | **No direct human Channel delivery in v1;** the orchestrator notifies people from result and event deliveries |
| 2 | FB5-S04, CX5-S2 | **Opaque random cursor generation,** minted on restore detection, import and major upgrade |
| 3 | FB5-S05 | **Viewer read-only;** approvals and answers via `ao approve` and `ao answer` |
| 4 | FB5-S07 | **Artefacts under bearer auth;** no signed links |
| 5 | FB5-S08 | **No scratch retention;** scratch deleted at Run end |
| 6 | FB5-S14 | **No `user` trust level or `trust.gate_below`** in v1 |

## Technical resolutions

- **Simplifications:**
  - Import replays the whole agent ledger (CX5-S1, FB5-S03).
  - Reads are recorded in Session entries instead of `run_reads` (FB5-S02).
  - Monotone Exposure without per-item marks (FB5-S10).
  - No operator-review Human requests (FB5-S06).
  - No `area_writes` (CX5-S4).
  - `attempts` unpartitioned (CX5-S3).
  - One embedding model per agent (FB5-S12).
  - Over-quota areas always reset (FB5-S13).
- **Erasure:**
  - Scan and review now come before the hold, and the hold cancels every non-terminal Run of the affected agents (CX5-02, FB5-04, FB5-10).
  - Slot tasks are acknowledged by the Harness (FB5-02).
  - Control-plane personal data is pseudonymised (CX5-08).
  - BM25 `REINDEX` runs at completion (FB5-14).
- **Recovery:**
  - An approved but unstarted call survives recovery (CX5-03).
  - The reaper excludes itself from its completion check (CX5-09).
  - One global lock order (FB5-06).
  - The resume push is built from a bare repository (FB5-08).
- **Egress:**
  - Explicit `read_paths` with a closed header set for reads (CX5-05, FB5-03).
  - Typed placeholder substitution and static headers per host (FB5-19).
  - Binding an area makes the Run external (CX5-11).
- **Import:** `--no-owner --no-acl` with explicit grants (CX5-07, FB5-07).
- **Receivers:** keep the highest `result_seq` seen per `result_id`, so an erased Result dominates a delayed full one (CX5-04).
- **Other:**
  - Approvals target counts only avoidable approvals (CX5-13).
  - One open attempt per Budget scope (FB5-16).
  - Workspace default of 120 GiB, validated at deploy (FB5-17).
  - Secrets loaded from a directory (FB5-05).
  - Milestone retags (FB5-20).
  - The residue list (FB5-21).

# Round 6

Reviews: [codex-critique-6.md](codex-critique-6.md) (CX6-01..09, CX6-S1..S3) and [fable-critique-6.md](fable-critique-6.md) (FB6-01..20, FB6-S01..S12).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 0 | 5 | 4 | 0 |
| Fable | 0 | 2 | 18 | 0 |

No finding was rebutted. Six of the seven Majors are in the round-5 erasure procedure (which agents it reaches, and the unreviewed delta purge) or in restore and import edges. The seventh, cross-platform import, was closed by removing the feature.

## Maintainer decisions (round 6)

All accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | FB6-S01 | **No per-Run Exposure:** everything a Run writes is `external`; `operator` items come only from the operator surface |
| 2 | FB6-S02 | **Import restores the same agent on the same platform only;** no `--as`, no cross-platform bundles |
| 3 | FB6-S03 | **No HTML viewer in v1;** `ao inspect` over the audited API |
| 4 | FB6-S04 | **Document store to Later** |
| 5 | FB6-S05 | **No question addressees;** any approver or admin answers |
| 6 | FB6-S06 | **No `declared_trust` or `part_trust`;** the credential ceiling is the stamp |
| 7 | FB6-S12 (FB5-S11) | **No coalescing:** a reused correlation ID with a different fingerprint gets 409 |

## Technical resolutions

- **Simplifications:**
  - Session tables unpartitioned (CX6-S1).
  - Full request manifests (CX6-S2, FB6-S10).
  - No cursor mint at upgrade (FB6-S07).
  - No `volume.delete` slot task (FB6-S08).
  - No late-response path (FB6-S09).
  - Tablespace quotas moved to Later (FB6-S11).
  - No attempts purge (CX6-08).
- **Erasure:**
  - Areas reset on every agent (CX6-01).
  - The delta pass runs on every agent from a platform-wide cutoff (CX6-02, FB6-02).
  - Delta hits are revoked under the hold but purged only after confirmation (FB6-01).
  - The hold clears at the last purge batch (FB6-05).
  - The fence is applied per purge batch (FB6-10).
  - Span masking (FB6-09).
  - Staged read IDs for Extension tools (FB6-08).
  - Separate `erased_input` and `erasure_hold` reasons, plus `effects_unknown` (FB6-11).
  - One table-by-table inventory (FB6-19).
  - Opaque principal IDs in audit records (CX6-06).
- **Restore:**
  - The runner resets its controller state when it sees a new generation (CX6-03).
  - Restore tasks run on any slot that is not Bound (CX6-04, FB6-04).
  - Claims are refused in recovery mode (FB6-03).
  - Stash blobs are deleted at restore (FB6-07).
  - Ledger replay applies the latest state per key (FB6-06).
- **Other:**
  - Extended lock order (FB6-12).
  - Degraded semantic search still serves queries (CX6-07).
  - Schedule suspension raises an operator alert (CX6-09, FB6-14).
  - Alerting is the primary operator path (FB6-15).
  - `git_push` gains a `cwd` argument (FB6-17).
  - Missing schemas added (FB6-20).

# Round 7

Reviews: [codex-critique-7.md](codex-critique-7.md) (CX7-01..09, CX7-S1..S3) and [fable-critique-7.md](fable-critique-7.md) (FB7-01..25, FB7-S01..S09).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 0 | 5 | 4 | 0 |
| Fable | 0 | 1 | 24 | 0 |

No finding was rebutted. The erasure delta pass under the hold produced Majors for the third round running, so it was replaced, not patched.

## Maintainer decisions (round 7)

| # | Source | Decision |
|---|---|---|
| 1 | FB7-S01 | **Erasure as a reviewed loop:** scan with no hold, review, hold only agents with confirmed hits, purge, release, repeat. It ends when a pass finds nothing, every area copy is reset, and every Run that was live at the previous cutoff has ended |
| 2 | FB7-S02, CX7-S1 | **Correlation ID required on every Trigger;** no uncorrelated dedup, coalescing or steering in v1 |
| 3 | FB7-S07 | **One erasure cancel reason,** `erased`, with `effects_unknown` |
| 4 | CX7-05 | **Operator authentication by key pair:** `ao keygen`, a public key registered with the principal, `ao login` signing a challenge; SSO stays Later |

## Technical resolutions

- **Simplifications:**
  - `slot_tasks` moved to the agent database (CX7-S2, FB7-S03).
  - Egress config versions kept per agent database (FB7-11).
  - One recovery flag (FB7-S05).
  - No run directory (FB7-S04).
  - No `trust_ceiling` column (FB7-S06).
  - Settings with no effect removed (FB7-S08).
  - Import mints no credentials (FB7-S09).
  - No briefing cap specific to external content (CX7-S3).
- **Erasure:**
  - Staged reads act as fence inputs (CX7-02, FB7-15).
  - Every derived item citing an erased source is deleted (CX7-03).
  - One active erasure per platform (FB7-06).
  - Cancelled erasures are finalised (FB7-07).
  - Cutoff margin set by `transaction_timeout` (FB7-08).
  - A `scan` slot (FB7-10).
  - Import refused during an erasure (FB7-16).
  - Harness acknowledgement stated as the limit of the guarantee (FB7-23).
- **Recovery:**
  - The recovery marker comes after pending approved calls (CX7-04).
  - Retired generations are refused (FB7-13).
  - Lock-order fixes for purge and registration (FB7-14).
  - `effects_unknown` covers unknown effects (FB7-04).
- **Other:**
  - Rendering of the request part (FB7-18).
  - `effect_unshaped` approvals count as mandatory (FB7-19).
  - Area population runs outside Run budgets (FB7-20).
  - The schedule guard counts only failures attributable to the Run (FB7-21).
  - The situation block is stored as a blob (FB7-22).
  - One principal schema, and "denied by an operator" (FB7-24).
  - Upgrade mints no generation (CX7-07).
  - Stale trust text removed (CX7-08, FB7-17).
  - Leftover contradictions applied (FB7-25).

# Round 8

Reviews: [codex-critique-8.md](codex-critique-8.md) (CX8-01..07, CX8-S1..S2) and [fable-critique-8.md](fable-critique-8.md) (FB8-01..14, FB8-S01..S05).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 0 | 3 | 4 | 0 |
| Fable | 0 | 2 | 12 | 0 |

No finding was rebutted. Both reviewers' Majors reduce to three causes, each with a small fix: replay of a cancelled erasure, the erasure end condition against workspace refill and live scratch, and import restoring old egress policy.

## Maintainer decisions (round 8)

All accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | FB8-S02 | **The hold applies to every erasure kind,** including redaction and `--session`; no fencing by read intersection |
| 2 | FB8-S03 | **`erased` items may be retried at once;** a held agent queues the retry |
| 3 | FB8-S04 | **No 8-hour operator token:** the CLI signs a stateless challenge, which includes the platform ID, for each 15-minute token |
| 4 | FB8-S05 | **No runtime follow-ups or schedule tools in v1;** schedules come from `agent.yaml` only |

## Technical resolutions

- **Simplifications:**
  - A fixed erasure wait set (FB8-S01).
  - No broker read cache (CX8-S1).
  - Trigger submission kept outside the generic idempotency store (CX8-S2).
- **Erasure:**
  - A cancelled erasure keeps the keys of passes already purged (CX8-01, FB8-04).
  - The boundary now states that areas mirror upstream sources and that a refill from upstream is new ingestion (CX8-02).
  - The loop ends at a review with no confirmed hit (FB8-06).
  - An `importing` state (FB8-05).
  - Retire cancels the agent's items, and `--force-cancel --agent` (FB8-07).
  - A commit slack in the cutoff margin (FB8-08).
  - Hashed correlation IDs and a disposition for blobs the scan can't read (FB8-11).
  - `ON DELETE SET NULL` on Fact references (CX8-06).
- **Restore and import:**
  - Policy loaded by deploy must be re-applied before recovery opens (CX8-03, FB8-02).
  - S-records for key and role reductions (FB8-03).
  - Restore-detection ordering (FB8-09).
- **Other:**
  - Population pool and exclusion rules (CX8-04, FB8-13).
  - No external-only truncation (CX8-05).
  - Leftover contradictions resolved (FB8-14, CX8-07).

# Round 9

Reviews: [codex-critique-9.md](codex-critique-9.md) (CX9-01..04, CX9-S1..S2) and [fable-critique-9.md](fable-critique-9.md) (FB9-01..14, FB9-S01..S05).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 0 | 2 | 2 | 0 |
| Fable | 0 | 1 | 13 | 0 |

No finding was rebutted. Three Majors: import against historical price rows (CX9-01), ownership lost on credential rotation (CX9-02), and areas of held agents not reset in later passes (FB9-01).

## Maintainer decisions (round 9)

All accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | FB9-S02 | **No `erasure` callback or delivery kind;** orchestrators get `ao.result.erased` and the operator alert event |
| 2 | CX9-S2 | **One telemetry profile,** with opaque references always included |
| 3 | FB9-S05 | **No approval storm breaker** |

## Technical resolutions

- **Simplifications:**
  - No `erasure_fenced` flag (CX9-S1, FB9-S01).
  - Timeline read without a forced checkpoint (FB9-S03).
  - Keys stored as hashes from the start (FB9-S04).
  - The erasure cutoff is taken from live transactions instead of a margin (CX9-03).
- **Import and restore:**
  - Tables loaded by deploy are restored as history, and deploy sets which version is current (CX9-01).
  - Restore steps resume idempotently (FB9-04).
  - Migrations run before replay (FB9-05).
  - Schedules count as deploy-loaded (FB9-08).
  - Import abort and ordering (FB9-09).
- **Ownership and auth:**
  - A stable service principal owns correlations across credential rotation (CX9-02).
  - The CLI pins the platform ID (FB9-06).
  - Key removal takes effect at once through the `kid` check (FB9-07).
  - M1 acceptance matches the stateless challenge (CX9-04).
- **Erasure:**
  - Held agents' areas are reset again (FB9-01).
  - Every agent is scanned on every pass (FB9-02).
  - `input_erased` on Results (FB9-03).
  - Tables with no timestamp are rescanned whole (FB9-10).
  - `--plan` for redaction (FB9-14).
- **Other:**
  - Broker capacity accounting (FB9-11).
  - Versions compared by content hash (FB9-12).
  - Leftover contradictions resolved (FB9-13).

# Round 10

Reviews: [codex-critique-10.md](codex-critique-10.md) (CX10-01..06, CX10-S1..S2) and [fable-critique-10.md](fable-critique-10.md) (FB10-01..14, FB10-S01..S06).

| Reviewer | Critical | Major | Minor | Simplify-High |
|---|---|---|---|---|
| Codex | 0 | 4 | 2 | 0 |
| Fable | 0 | 2 | 12 | 0 |

No finding was rebutted. The Majors fall into three groups:

- **Import:** a partial import is not cleaned up (CX10-01), and an erasure that ran while the agent awaited import is missed (FB10-02).
- **Egress:** extra objects in a git pack (CX10-02), and a retry offered after an effect was already forwarded (CX10-03).
- **Erasure and restore:** a race in the erasure cutoff (CX10-04), and restore progress across a major upgrade (FB10-01).

## Maintainer decisions (round 10)

All accepted as recommended.

| # | Source | Decision |
|---|---|---|
| 1 | CX10-S1 | **Every erasure pass scans all retained content;** the cutoff-based delta scan moves to Later |
| 2 | FB10-S01 | **Import goes into a new database,** switched over on success; no `needs_import` state |
| 3 | FB10-S06 | **One signed login assertion,** checked to ±60 s; no challenge round trip |
| 4 | CX10-S2 | **No reminder re-sends** of `human_request.opened` |

## Technical resolutions

- **Simplifications:**
  - One `restore_pending` flag (FB10-S02).
  - `deploy_current` pointers for prices and egress only, with `enabled` flags for schedules, Objectives and callbacks (FB10-S03).
  - No `rg` claim (FB10-S04).
  - No extra telemetry scrub pass (FB10-S05).
- **Egress:**
  - The broker checks that a git pack holds only objects reachable from the approved commits (CX10-02).
  - A completion failure after forwarding returns `effect_unknown` (CX10-03).
  - npm `maxsockets` is set, and the broker sends `Retry-After` (FB10-12).
- **Identity:**
  - The service principal is the actor, and ingress grants are keyed by it (CX10-05, FB10-04).
  - The pin is refused if the platform is already pinned to another server (FB10-06).
  - Grants and key additions are ledgered too (FB10-07).
  - An `agent_key` check value (FB10-08).
  - Stolen-key procedure (FB10-14).
- **Erasure:**
  - The foundation moves to M5 (CX10-06).
  - Operator alert events are defined (FB10-09).
  - Grant scope keys are hashed (FB10-13).

# Review rounds paused

After round 10 the maintainer stopped the review rounds in order to review the whole design. The stop condition (no Critical, no Major, no Simplify-High) was not met. Rounds 5–10 found no Critical faults; the Majors per round were 12, 7, 6, 5, 3 and 6. Almost all of them were in the M5+ protocols for erasure, restore and import. Every round-10 finding has been applied. Rounds 11 and later have not been run.
