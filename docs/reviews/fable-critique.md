# Adversarial design review: ao-agent-runtime (reviewer FB)

## 1. Verdict

The design is not ready to implement: its central safety claims rest on mechanisms that are either unspecified or contradicted by the components chosen. Tool confinement and "no network" have no enforcement mechanism. Approvals, Trust levels and quarantine promotion are all attested by the runtime the data layer claims not to trust. Leases have no fencing, and Memory trust inheritance depends on per-entry trust labels that exist nowhere in the data model. The 10k-Runs/day fleet target is asserted without a source and drives Postgres, pgmq, a token-exchange service, RLS and eight ports into a template whose brief says "standalone" and "minimal dependencies". The Memory design builds in v1 exactly what its own three research reports said to reject, defer or evaluate first. Milestone 1 is not a vertical slice.

Nothing is implemented, so every finding is against documents. `[V]` means I checked a primary source or the repo; `[I]` means inference. Paths are relative to `docs/` unless they start with a top-level file name.

## 2. Findings table

| ID | Sev | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB-01 | Critical | Security | `adr/0005:5,8`, `adr/0008:3`, `architecture.md:72,74`, `research/data-store-requirements.md:125` | Tool subprocess shares uid and container with the Harness, so it can read provider keys and the bootstrap secret; no mechanism blocks its network while the Harness keeps egress. | Run tools in a separate no-network container or pod with a different uid and only the workspace volume; keep keys out of the Harness environment. |
| FB-02 | Critical | Trust | `design/technical-decisions.md:26,45,53,105,106`, `architecture.md:75`, `adr/0010:3` | A compromised runtime approves its own Human requests, promotes quarantined Memory, stamps `operator` trust and under-reports spend. | Terminate approvals and operator actions at the data service with operator identities; stamp trust at an authenticated ingress outside the runtime; drop the `promote` grant. |
| FB-03 | Critical | Concurrency | `design/technical-decisions.md:66`, `adr/0009:6`, `adr/0007:5` | A stalled process loses its lease, another takes over, and the zombie keeps appending and starting side effects. | Own lease epoch on a `work_items` row, checked on every run-scoped write, especially journal start. |
| FB-04 | Critical | Memory trust | `adr/0010:3`, `GLOSSARY.md:67`, `design/technical-decisions.md:61,90`, `adr/0006:8` | Session entries carry no trust label, so either nearly every Fact is quarantined or injected content is laundered into `operator` Memory. | Harness-assigned provenance on every entry; effective Run trust is the minimum over the loaded Context. |
| FB-05 | Major | Queue | `design/technical-decisions.md:63-68`, `adr/0012:12`, `roadmap.md:9` | pgmq cannot give FIFO per Session across three queues, owner tokens, status queries, per-agent filtering or steering. | One `work_items` table claimed with `FOR UPDATE SKIP LOCKED`; drop pgmq. |
| FB-06 | Major | HITL | `GLOSSARY.md:23,55`, `adr/0009:5`, `architecture.md:75` | Parked Run on a keyed thread either locks the Session for days or lets other Runs interleave and break the provider's tool-result rule. | Define the Parked-run state machine: lock, Budget, Run identity, Context repair. |
| FB-07 | Major | Fleet | `adr/0009:5-6`, `design/technical-decisions.md:53,104`, `adr/0007:3` | Takeover by "another agent" is blocked by RLS on `agent_id`, and the dead Run's workspace is on another host. | Define agent versus replica; state that takeover loses the workspace, or make it network-reachable. |
| FB-08 | Major | Scale | `adr/0009:3`, `research/data-store-requirements.md:18,20,34,97,139,162`, `design/technical-decisions.md:37,79` | The target has no source, the requirements rows contradict it, and one busy agent passes Hindsight's measured degradation point within days. | Pick a measured target (the research's 500 Runs/day) and write a capacity model first. |
| FB-09 | Major | Memory | `adr/0011:8-12`, `design/technical-decisions.md:74-79,92`, `roadmap.md:12` | v1 ships graph, Entities, Observations, vectors and inline `reflect`, against the research verdicts. | Ship Run notes plus keyword search and a replay eval; gate the rest on measurement. |
| FB-10 | Major | Memory | `GLOSSARY.md:83`, `adr/0011:6`, `research/data-store-requirements.md:133` | "Rebuildable from Sessions" loses human edits and promotions, resurrects forgotten Facts and cannot re-read expired blobs. | Store edits, promotions and tombstones as evidence, or drop the claim. |
| FB-11 | Major | Privacy | `GLOSSARY.md:27`, `research/data-store-requirements.md:23,35,39`, `adr/0011:5,13` | Per-person deletion is a Must but only whole Sessions can be deleted; secrets sit in Sessions forever. | Entry-level redaction tombstones; scrub at write time; a subject index. |
| FB-12 | Major | Budgets | `adr/0009:5`, `architecture.md:70`, `design/technical-decisions.md:19-28,85-88`, `adr/0011:14` | No reserve operation, no price source, no handling of missing usage; "cannot overspend" is false. | Define reserve and settle with expiry, a versioned price table, fail closed on missing usage, a maintenance cap. |
| FB-13 | Major | Operability | `design/technical-decisions.md:15,41,70`, `adr/0013:3,11`, `adr/0002:3` | Data service is a stateful single point; a blip turns in-flight tool calls into `unknown` and burns crash counts. | Expand/contract migrations, an N-1 API policy, outage distinct from crash, blobs off the service volume. |
| FB-14 | Major | Identity | `design/technical-decisions.md:47,53,59`, `adr/0014:14`, `architecture.md:57` | The default static secret is the long-lived key ADR-0014 rejected; bearer tokens travel over plain HTTP; the RLS claim is overstated. | Drop token exchange for static mode or make bootstrap short-lived; TLS; reword the RLS claim. |
| FB-15 | Major | Tool policy | `GLOSSARY.md:71`, `architecture.md:114-119`, `adr/0008:3`, `design/technical-decisions.md:107` | A `read`-class MCP call exfiltrates data with no approval; any MCP fetch tool is internet access; `forget` runs unasked. | Add an egress dimension; treat MCP as network; classify hard deletion as destructive. |
| FB-16 | Major | Backup | `design/technical-decisions.md:70,108,109`, `research/data-store-requirements.md:152` | Blob GC between the two backup steps leaves dangling references; restore resurrects deleted data and loses its audit. | GC grace longer than the backup window; deletion ledger outside the restored database. |
| FB-17 | Major | Over-engineering | `adr/0012:5,10`, `design/technical-decisions.md:9,15,98` | Eight ports with one adapter each, an in-memory second implementation, and an inverted package dependency. | One engine, one client, tests against real Postgres; move contracts to a neutral package. |
| FB-18 | Major | Roadmap | `roadmap.md:8-17` | M1 is about half the system; MCP lands before approvals; evals are unscheduled. | Re-cut M1; move HITL before MCP; schedule the eval before Memory. |
| FB-19 | Major | Observability | `architecture.md:79,129`, `design/technical-decisions.md:96` | Content capture on by default copies Session content to a collector outside the deletion cascade; no metrics or alerts. | Default to no content; add metrics and a dead-man's switch. |
| FB-20 | Minor | Data | `design/technical-decisions.md:11,15,112` | The stated reason for pinning Postgres 18 is already false; SQL-only pgmq has no supported upgrade path. | Correct the rationale; budget for hand-porting pgmq. |
| FB-21 | Minor | Data | `design/technical-decisions.md:59,75,79` | Vector index design needs owner DDL at runtime and per agent, contradicting TD-10 and TD-11. | Decide who runs index DDL; require iterative scans; cap or halfvec above 2,000 dimensions. |
| FB-22 | Minor | Queue | `design/technical-decisions.md:65`, `architecture.md:69` | "Cannot starve" is false under sustained high-priority load; shedding after 202 contradicts the durability Must. | Compound aging; shed at admission with 429 or record a failed Outcome. |
| FB-23 | Minor | Memory | `architecture.md:89`, `adr/0011:12`, `research/data-store-requirements.md:139` | The default provider has no embeddings API; a 200 ms briefing cannot include an embedding round trip. | Keyword-only briefing; explicit embedder config. |
| FB-24 | Minor | Objectives | `architecture.md:76`, `design/technical-decisions.md:90` | `done_when` commands read agent-writable files; self-reported `nothing_to_report` suppresses extraction. | Run checks outside the workspace; do not let the Outcome alone gate extraction. |
| FB-25 | Minor | Scheduling | `architecture.md:78,102-107`, `research/data-store-requirements.md:84,100` | Every replica runs a scheduler; no time-zone field; rolling deploys flip Objectives between archived and active. | Unique `(schedule_id, fire_time)` key; add `tz`; reconcile by config version. |
| FB-26 | Minor | Caching | `architecture.md:65,110`, `adr/0006:3` | Trust-dependent tool lists and tool-result clearing invalidate the cache; the 5-minute TTL defeats cross-Run hits. | Keep the tool list constant and gate in policy; measure before claiming. |
| FB-27 | Minor | Docs | `src/ao_harness/work/__init__.py:1`, `README.md:13-30`, `design/technical-decisions.md:3` | Stale text contradicts the ADRs. | Fix. |

## 3. Detailed findings

### FB-01 (Critical): tool confinement and "no network" have no mechanism

- **What the design says.** Tools run "as subprocesses confined to a workspace directory, with a scrubbed environment" under "a non-root user" (`adr/0005:5,8`). They run "with networking blocked" while "only the Harness itself talks out" (`adr/0008:3`). Secrets "come only from environment variables" (`architecture.md:72`). Per-call sandboxes are rejected as "heavy" (`adr/0005:13`).
- **Why it fails.** `[I]` A child with the same uid can read `/proc/<harness-pid>/environ`, `/run/secrets/*` and the `agent/` tree. `proc_pid_environ(5)` gates access by a same-uid ptrace read check, which Yama does not restrict. Scrubbing the child's own environment does nothing about the parent's.
- **Network.** `[I]` Harness and subprocess share one network namespace, and the Harness must keep egress to providers, MCP and OTLP. Blocking only the child needs a network namespace, a seccomp socket filter or a uid-based firewall rule. None is named, the first needs privileges the non-root container lacks, and none exists on macOS, where `ao run` is supposed to work in M1.
- **Scenario.** An injected `bash` call reads the provider key and bootstrap secret, then leaks them through a tool result into the model and out via a `read`-class MCP call (FB-15) or the Outcome report. If `agent/extensions/` is writable, it also plants code that runs in-process on the next restart.
- **Self-contradiction.** `adr/0005:12` rejects "container boundary only" because an injected agent "could read credentials and state inside the container". The chosen design has the same property.
- **Fix.** A tool-runner in its own container or pod: different uid, `network_mode: none` or deny-all NetworkPolicy, only the workspace mounted, RPC over a Unix socket. State the dev-machine story honestly: no confinement outside Linux.

### FB-02 (Critical): every safety decision is self-attested by the runtime

- **Threat stated.** ADR-0013 exists because "a compromised or prompt-injected runtime could read every agent's data" (`adr/0013:9`).
- **What the runtime decides anyway.** TD-8 defines only a runtime identity (`design/technical-decisions.md:45`). With that token the runtime:
  - calls `POST /v1/human-requests/{id}/answer` (`:26`), while approver authentication sits in `human` and `channels` inside the Harness process (`architecture.md:75`);
  - assigns the Trust level of each Work item it submits to `POST /v1/triggers`;
  - writes Facts with whatever trust it states (`:27`);
  - reports its own spend rows (`:23`);
  - may hold a `promote` right on Memory scopes (`:53`).
- **Operator identity.** M-2 and M-3 give humans Memory edits and skill approval "through the data service API" (`:105-106`), but no human identity, credential or network path to the data service is defined.
- **Scenario.** An in-process Extension or MCP client bug gives an attacker the runtime. It answers its own approval for a destructive call with a fabricated approver, promotes its poisoned Facts, and submits follow-up Work items stamped `operator`. The audit log records a human approval that never happened.
- **Fix.** The runtime may create a Human request and read its outcome. Answers, promotion, Memory edits and skill approval authenticate humans at the data service or a control plane, with credentials the runtime never holds. Trust is stamped by the authenticated ingress and cannot be raised by a runtime token. Remove `promote` from agent grants.

### FB-03 (Critical): leases without fencing

- **What the design says.** "The lease is pgmq's visibility timeout (default 5 minutes)… a lost heartbeat means another worker can take the Work item over" (`design/technical-decisions.md:66`). ADR-0009 promises "an owner token" (`adr/0009:6`).
- **What pgmq provides.** `[V]` Queue rows are `msg_id, read_ct, enqueued_at, last_read_at, vt, message, headers`. `pgmq.set_vt(queue, msg_id, vt)` updates by `msg_id` alone. There is no owner column, so any holder of a `msg_id` can extend a lease it no longer owns.
- **Missing check.** No operation in TD-5 is described as rejecting a stale owner.
- **Trigger.** "Plain asyncio" (`architecture.md:63`) plus in-process Extension tools (`adr/0008:14`) means one blocking call stalls the heartbeat task. So does a container freeze or a partition. TD-7 only stops a Run when its own writes fail, and a Run inside a long model call or tool is not writing.
- **Scenario.** Replica A stalls for six minutes mid-Run. Replica B claims the item, rebuilds Context and proceeds. A wakes, appends to the same Session, and writes a journal "started" record for a tool B already ran. The result is the duplicate side effect ADR-0007 exists to prevent, plus an interleaved Session.
- **Fix.** A lease epoch on your own Work item row, incremented at claim. Every run-scoped write carries it and fails with 409 when stale. Journal start is the gate before any side effect; on 409 the Harness kills the tool and exits the Run.

### FB-04 (Critical): Memory trust inheritance cannot be implemented as written

- **What the design says.** "Every Memory records the lowest Trust level among the Session entries it was derived from" (`adr/0010:3`).
- **What the data model has.** Trust level is a property of a Work item (`GLOSSARY.md:67`). The entry envelope is "type, version, timestamp" (`design/technical-decisions.md:61`). Facts come from the model-written Run note (`:90`).
- **Both implementable readings fail.** `[I]`
  - *Per-entry labels with a conservative minimum.* Any Run that reads an MCP result is external. That is most useful Runs, so most Facts are quarantined pending "an operator promotes them through a Human request". At 1–20 Facts per Run this is an unworkable queue, and operators will enable the blanket "policy allows a specific Trigger source" bypass.
  - *Work-item trust only.* An `operator` scheduled Run that reads an attacker email through an MCP tool writes `operator` Facts. This is the Bedrock summarisation attack the ADR cites.
- **Model-reported provenance.** If the model cites which entries a Fact derived from, an injected model cites only the operator message.
- **Keyed threads.** A `user` Work item joins a Session that already contains `external` content, and its Run gets `user` tools over that Context. ADR-0006 admits only the case of data "fetched during a trusted Run" (`adr/0006:8`).
- **Workspace.** External Runs may write the workspace; later operator Runs read it. Whether per-Run workspace areas persist or are shared is unspecified (`adr/0009:5` versus `research/data-store-requirements.md:123`).
- **Fix.** Harness-assigned provenance on every entry, including tool results by tool. Effective trust of a Run and of everything it writes is the minimum over the loaded Context. Replace per-Fact human promotion with a capability rule: external-derived Memory is shown only to Runs without external or destructive tools.

### FB-05 (Major): pgmq is the wrong primitive

`[V]` against pgmq `main` (SQL source and function reference):

- **FIFO per Session** (`roadmap.md:9`) is not derivable. `pgmq.read` takes the oldest N visible messages and increments `read_ct`. If the Session is locked, a rollback re-reads the same head forever, and a commit hides the item for the visibility timeout. Strict priority across three queues reorders items of one Session.
- **Crash counting.** If `read_ct` is the crash count, an item waiting behind a busy Session is marked failed after N polls. `[I]`
- **Fleet filtering.** Queues are "fixed and shared by the fleet" (`adr/0012:3`). Messages have no `agent_id` column, so RLS (`design/technical-decisions.md:53`, "every table carries `agent_id`") does not cover the tables that hold untrusted payloads. Per-agent claims need the `conditional` argument, documented as "experimental, and the API is subject to change", implemented as an unindexed `message @> …` scan. One agent's backlog slows every other agent's claim, the opposite of the TD-15 isolation claim.
- **Requirements.** Lookup by ID, listing by status, joins to Run and Outcome, and deletion of personal data (`research/data-store-requirements.md:17,22,23`) all need a separate Work item table, giving two sources of truth.
- **Steering.** "Steering names the Run or Session it targets" (`adr/0009:5`), but a competing-consumer queue cannot route to the process that holds a Run. No inbox is defined.
- **Rationale.** `adr/0012:12` chose pgmq for "FIFO groups and topics", yet TD-13 declines FIFO groups and defers topics.
- **Fix.** One `work_items` table with priority, session sequence, lease epoch, owner and status, plus a per-Run steer inbox.

### FB-06 (Major): Parked runs are undefined where it matters

- **Vocabulary.** A Run is "the agent processing one Work item" (`GLOSSARY.md:23`), yet a Parked run is resumed by a second Work item (`GLOSSARY.md:55`). Whether the per-Run Budget (30 minutes, 40 turns, $2) spans both, pauses or resets is not stated.
- **Session lock.** With "one Run per Session at a time", a 24-hour approval on a keyed thread either holds the lock, so the user cannot send "cancel that", or releases it.
- **Provider constraint.** `[V]` Anthropic requires that "tool result blocks must immediately follow their corresponding tool use blocks… You cannot include any messages between". If the lock is released, other Runs append between the pending `tool_use` and its eventual result, and the resumed call is rejected unless the Context policy rewrites history. The append-only Session then no longer matches what was sent.
- **Fix.** Specify lock behaviour, Budget accounting, Run identity and the Context repair rule before M4.

### FB-07 (Major): fleet takeover contradicts isolation and local workspaces

- **Isolation.** "Another agent can take the item over" (`adr/0009:6`). With no grant, an agent reaches "only its own Sessions" (`design/technical-decisions.md:104`), and RLS filters on `agent_id` (`:53`). A different agent cannot read the Session it must resume from. If "another agent" means a replica of the same agent, that concept is undefined, and `max_concurrent_runs` "per agent" has no cross-process enforcement.
- **Workspace.** Resume "rebuilds context from the Session log" (`adr/0007:3`), but the workspace is a local volume "not transactional" (`research/data-store-requirements.md:120`). After takeover on another host, the model's Context says the files exist and they do not. `[I]`
- **Fix.** Define agent, replica and fleet in the glossary. State that cross-host takeover loses the workspace and tell the model so, or put workspaces on shared storage.

### FB-08 (Major): the scale target is unjustified and unsupported

- **No source.** "10k+ Runs and 200k+ model calls a day… ~500 incoming Triggers a second" (`research/data-store-requirements.md:162`) appears first as an assertion in `adr/0009:3`. The Memory research asked whether it is real (`research/agent-memory.md:365`); nothing answers.
- **Requirements not updated.** The item rows still say "hundreds to thousands per day" (`:18`), "One writer process" (`:20,36,52`), "500 Runs a day" (`:34`) and "thousands of rows a day" for the ledger (`:97`).
- **Memory growth.** At 1–20 Facts per Run (`:136`) a single 10k-Runs/day agent writes 10k–200k Facts a day. Hindsight measured recall falling from 7.0 to 1.9 queries/s between 33k and 164k memories on 4 vCPU (`research/hindsight-reference.md:177`, vendor data). One agent crosses that in 1–16 days. TD-15's "partitioned by `agent_id`… the lesson from Hindsight's measured single-bank limits" (`design/technical-decisions.md:79`) does nothing for one agent, and "nothing is forgotten automatically" (`adr/0011:10`).
- **LISTEN/NOTIFY.** `[V]` A November 2026 measurement on PostgreSQL 18.6 and 19 RC1 found transactions containing `NOTIFY` capped at about 3,900 commits/s cluster-wide, with one commit per WAL flush. 500/s fits on local NVMe; the author expects a lower ceiling on network volumes. TD-6 (`:37`) does not cost this. pgmq's own notify throttles at 250 ms for the same reason.
- **Data service.** It holds blobs "on its own volume" (`adr/0013:3`), so the claimed mapping to "a data-service Deployment" (`adr/0013:11`) cannot have more than one replica until the S3 adapter exists. `[I]`
- **Fix.** Adopt a target you can evidence, write the capacity model, and cap Facts per scope.

### FB-09 (Major): Memory v1 overrides its own research without saying so

| Research verdict | Location | Design |
|---|---|---|
| Graph arm, entity resolution, links: "Reject for v1" | `research/hindsight-reference.md:258` | Entities, aliases and depth-2 recursive traversal (`design/technical-decisions.md:76`) |
| Rank-fused recall: "Adopt, in stages", keyword first | `research/hindsight-reference.md:254` | Four channels at once (`adr/0011:12`) |
| Reflect: "not an inline tool in v1" | `research/hindsight-reference.md:260` | Inline capped loop in M5 (`design/technical-decisions.md:92`) |
| "Evaluate on our own workloads before building the consolidation layer" | `research/hindsight-reference.md:16` | Observations in M5; evals "deferred, not yet scheduled" (`roadmap.md:17`) |
| "Not recommended as requirements:… a vector index for the first release" | `research/data-store-prior-art.md:263` | pgvector HNSW from M5 |
| Files plus a pinned index first; "build the replay eval first" | `research/agent-memory.md:352` | Neither |

- **Only justification.** "Memory is meant to be the Harness's defining strength" (`adr/0011:3`).
- **Keyword channel.** ADR-0011 cites "BM25 led on MemoryAgentBench" (`:19`) and implements `tsvector` with the `simple` configuration (`design/technical-decisions.md:74`). The research records that native `ts_rank_cd` is "not true BM25" and that native full-text search on a 210k bank "matched nearly every row" (`research/hindsight-reference.md:102,177`).
- **Fix.** v1 is Run notes, `remember`, keyword search over Facts and Sessions, and the replay eval. Each further channel is admitted by a measured gain.

### FB-10 (Major): "Memory can be rebuilt from Sessions" is false

`[I]` from the documents:

- Human edits (`design/technical-decisions.md:105`) and quarantine promotions live outside Sessions and are lost on rebuild.
- `forget` leaves "a content-free audit record" (`adr/0011:13`), so a rebuild re-extracts what was forgotten. The research asked for tombstones (`research/agent-memory.md`, M14).
- Significant Runs re-read the "full Session" (`design/technical-decisions.md:90`), but blobs expire at 90 days unless Memory cites them, and after a Memory loss nothing cites them.
- Extraction is non-deterministic model output, so a rebuild yields a different Memory.
- Cost is every Run ever, paid from a daily Budget. "Losing it costs extraction money, not truth" (`research/data-store-requirements.md:133`) understates both.

### FB-11 (Major): deletion, retention and secrets cannot meet their own Musts

- **Granularity.** Sessions "must be deletable per person or per Session" (`research/data-store-requirements.md:39`), but "whole Sessions are removed only… never entries from the middle" (`:35`, `GLOSSARY.md:27`). On a keyed thread one Session spans months. Erasing one person mentioned once deletes the whole thread and, through the cascade, every Fact derived from it.
- **Finding the data.** There is no person-to-Session index. `[I]`
- **Secrets.** Sessions hold "file contents, possibly secrets" (`:39`) indefinitely. Encryption is only a "should", and scrubbing is specified for telemetry only (`architecture.md:79`). The research rated redaction at write time a Must (`research/agent-memory.md`, M15).
- **"Immediately".** "Deletion takes effect immediately" (`design/technical-decisions.md:108`) cannot hold for blob files, which wait for garbage collection, or for content already exported by telemetry (FB-19).
- **Archival.** Detaching old partitions to object storage (`:61`) conflicts with indefinite evidence, source links and thread resume.

### FB-12 (Major): Budget enforcement has holes

- "Budgets are reserved before each model call… so parallel Runs cannot overspend" (`adr/0009:5`), but TD-5 lists no reserve operation (`design/technical-decisions.md:19-28`).
- Reserving the worst case (maximum output tokens) starves concurrent Runs; reserving an estimate overspends. The research already noted caps "can overshoot by one model response" (`research/always-on-agents.md`, §6.2 item 1).
- No price source is specified for the cost in USD, including cache-write premiums. `[I]` "OpenAI-compatible" servers that omit usage would record zero cost.
- A crash after the provider call and before the ledger write loses the spend.
- Reservations leaked by crashed processes have no expiry.
- Embedding calls on every recall, `done_when` evaluator calls and compaction calls are not assigned to any Budget.
- Maintenance shares the daily Budget with "the rest falls behind when money runs out" (`adr/0011:14`). An agent that spends its day's Budget on Runs never consolidates, and the backlog grows without bound. The research proposed a cap (`research/hindsight-reference.md`, open question 3).

### FB-13 (Major): the data service is a stateful single point of failure with no upgrade story

- **Migrations.** Forward-only, with the service refusing "a schema newer or older than it expects" (`design/technical-decisions.md:15`). Every schema change is a fleet-wide outage, and R16's "previous version recoverable" (`research/data-store-requirements.md:151`) has no mechanism.
- **Outages become unknowns.** TD-7 stops Runs when writes fail (`:41`). A tool that finished during a blip cannot write its completion, so recovery marks it `unknown`, never re-runs it, and raises a Human request (`adr/0007:5`). `[I]` Each stop also counts toward "after N crashes… marked failed". ADR-0007 was written for an embedded store; the network hop multiplies the `unknown` rate, and nobody revisited it. A routine deploy now produces the human load that `adr/0007:10` rejected.
- **Version skew.** Projects fork the Harness (`adr/0002:3`) but may share one data service (`adr/0009`). The `/v1` contract types are Pydantic models in the same distribution (`:9`), with no compatibility policy.
- **Missing pieces.** JWT signing-key storage across replicas, compose-mode HA, and shutdown drain time against 30-minute Runs are all unspecified.

### FB-14 (Major): identity and "zero trust" claims overreach

- **Static secret.** ADR-0014 rejects long-lived API keys "because a leaked key would stay valid indefinitely" (`adr/0014:14`). The compose default is "a per-agent secret mounted as a Docker secret" (`design/technical-decisions.md:47`) that mints 15-minute tokens indefinitely. In that mode token exchange adds complexity and no security.
- **Transport.** The runtime-to-data-service hop is "HTTP API" (`architecture.md:57`). TLS is specified only for Postgres (`:55`). The agent sends its bootstrap secret to whatever answers the service name.
- **RLS.** "A service bug therefore cannot leak another agent's rows" (`:53`) is too strong. `[V]` PostgreSQL accepts any two-part setting name from any session, so the same service code, or any SQL injection, sets `ao.agent_id`. The second layer catches a missing `WHERE` and nothing else. It also does not cover the pgmq tables (FB-05) or blob files.

### FB-15 (Major): Effect classes model integrity only

- `read` is defined as changing "nothing" and is never asked about (`GLOSSARY.md:71`, `architecture.md:115`). A read-class MCP call with attacker-chosen arguments is outbound communication. That completes the lethal trifecta the research describes (`research/always-on-agents.md`, §3.4).
- `[V]` The MCP specification says clients must treat tool annotations as untrusted unless the server is trusted. Who classifies an MCP tool's Effect class is unspecified.
- "No internet access by any means" (`adr/0008:3`) sits in the same sentence as "configured MCP servers". Any MCP fetch tool is unguarded web access, the outcome ADR-0008 rejected.
- `forget` is class `memory`, "never asked about by default" (`design/technical-decisions.md:107`). If it triggers the purge cascade (`adr/0011:13`), an injected Run erases Memory unprompted. Whether `forget` is soft or hard is not stated.

### FB-16 (Major): the backup consistency claim is wrong

- **Claim.** "A backup that copies the database first and the blobs second is always consistent" (`design/technical-decisions.md:70`).
- **Counter-case.** `[I]` Garbage collection can delete a blob between the two copies that the database snapshot still references. Restoring the database to any point later than the blob copy also dangles.
- **Deleted data.** Restore resurrects deleted data, and the "content-free audit record" of that deletion is in the same restored database, so the record is lost too. M-5 (`:108`) accepts the backup retention but not the resurrection.
- **Fix.** A GC grace period longer than the backup window, and a deletion ledger kept outside the database and replayed after restore.

### FB-17 (Major): abstraction stack without a second implementation

- ADR-0012 rejects SQLite for dev as "two implementations of every port to keep in sync" (`adr/0012:10`). It then mandates eight ports, entry-point adapters and a conformance suite (`:5`). TD-21 adds an in-memory fake that "must pass the same client-contract tests" (`design/technical-decisions.md:98`), which is a second implementation of leases, dedup windows, quarantine and recall.
- The atomic operations in TD-5 span several ports in one transaction, so no single port can be swapped. ADR-0012 rejected NATS for exactly that reason (`adr/0012:12`).
- `ao_data` imports contracts from `ao_harness` (`:9`). `[I]` The most privileged image therefore installs the Harness package and its base dependencies.
- Application migrations get an `app_<name>` schema (`:15`) that no Extension can reach: the runtime has no database credentials and the API is "domain operations, not generic CRUD". Which project's `agent/migrations` a shared data service runs is undefined.

### FB-18 (Major): roadmap is not credible

- **M1** (`roadmap.md:8`) contains the provider model, two providers, the loop, streaming, confined no-network tools, policy, Budget, two containers, migrations, a port and adapter, token-exchange credentials, conformance tests, Context policy, config, CLI and OTel with scrubbing. It also needs the FB-01 mechanism, on a dev host where none exists, five milestones before the Docker image (M6).
- **M3 before M4.** MCP tools arrive while `external: ask` has no Human-request mechanism. Either everything external is denied or it runs unapproved.
- **M2** is the entire distributed core in one step.
- **Evals.** Memory ships in M5 as "the defining strength" with real-model evals unscheduled (`roadmap.md:17`).

### FB-19 (Major): telemetry defaults leak content; operations are blind

- **Defaults.** Content capture defaults to on (`architecture.md:79,129`). `[V]` The GenAI conventions say instrumentations "SHOULD NOT capture them by default" and the configuration default is `NO_CONTENT`. The design ships Session content to a collector outside the data-layer boundary and outside the deletion cascade.
- **Stale reference.** `[V]` TD-20's "content events" (`design/technical-decisions.md:96`) no longer matches the conventions. Content is now carried by opt-in span attributes such as `gen_ai.input.messages`, or a single operation-details event.
- **Long spans.** `[I]` A span from Work item to Run that covers days of parking is never exported until it ends.
- **No metrics or alerts.** Queue depth, lease expiries, `unknown` journal entries, quarantine backlog and Budget burn are not defined. The only escalation is a Human request, which silently times out to `deny`. An agent whose scheduler is down alerts nobody.

## 4. Internal contradictions

1. `adr/0009:6` "another agent can take the item over" contradicts `design/technical-decisions.md:53,104`, per-agent isolation with RLS.
2. `adr/0014:14` rejects long-lived keys; `design/technical-decisions.md:47` makes one the default.
3. `adr/0012:10` rejects two implementations per port; `design/technical-decisions.md:98` requires an in-memory one.
4. `adr/0012:12` picks pgmq for FIFO groups and topics; `design/technical-decisions.md:63,67` uses neither.
5. `design/technical-decisions.md:59` "without per-agent migrations" contradicts `:79` "every index is partitioned by `agent_id`".
6. `adr/0011:12` "reflect runs as a Sub-run" contradicts `design/technical-decisions.md:92` and the roadmap (M5 before M7).
7. `adr/0011:11` "a structured Run note at the end of every Run" contradicts `design/technical-decisions.md:90`.
8. `adr/0011:21` rejects Hindsight for "Postgres-specific storage"; ADR-0012 adopts Postgres-specific storage.
9. `adr/0008:3` "no internet access by any means" contradicts MCP egress in the same line and `adr/0008:14`.
10. `adr/0006:3` lists "no outbound network and no writes outside the workspace" as `external`-only limits; ADR-0005 and ADR-0008 already apply both to every Run.
11. `GLOSSARY.md:103` says a Runtime environment reaches "only its own workspace files and the Data layer"; `deploy/docker/README.md:9` adds LLM providers, MCP and OTLP.
12. `GLOSSARY.md:27` whole-Session-only deletion contradicts `research/data-store-requirements.md:23,39`, per-person deletion as a Must.
13. `GLOSSARY.md:23` one Work item per Run contradicts `GLOSSARY.md:55`, resume by a second Work item.
14. `GLOSSARY.md:67` Trust level belongs to a Work item; `adr/0010:3` needs it per Session entry.
15. `research/data-store-requirements.md:18,20,34,36,52,97` contradict its own `:150,162`.
16. `research/data-store-requirements.md:151` "previous version recoverable", "migrated forward on open" contradicts `design/technical-decisions.md:15`.
17. `research/data-store-requirements.md:152` "one consistent unit" contradicts `design/technical-decisions.md:109`, "ordered, not simultaneous".
18. `research/data-store-requirements.md:125` credentials "where tools cannot reach them" contradicts `architecture.md:72`, secrets in the Harness environment (see FB-01).
19. `vision.md:143,146,160-164` (standalone, minimal dependencies, not a multi-agent platform) contradict `adr/0012:16` and ADR-0009. The supersession note at `vision.md:3` lists only the Pi items.
20. `adr/0007:10` rejects a human per deploy; `adr/0007:5` plus TD-7 produce one per interrupted external call.
21. `roadmap.md:9` "FIFO per Session" contradicts `design/technical-decisions.md:65`, strict priority across queues.
22. `design/technical-decisions.md:3` "change nothing a user or developer sees" contradicts `:110-115`.
23. `design/technical-decisions.md:88` per-agent in-process maintenance contradicts `:63`, a fleet-shared `maintenance` queue.
24. `src/ao_harness/work/__init__.py:1` "one Run at a time" contradicts ADR-0009. `README.md:13-30` omits `src/ao_data/` and the Data layer.

## 5. What I could not verify

- **Runtime behaviour of anything.** No code exists. FB-01, FB-03, FB-06 and FB-12 are reasoned from the documents plus kernel, pgmq and provider documentation, not observed.
- **Subprocess network blocking.** I did not test whether an unprivileged process under Docker's default seccomp profile can create a network namespace. A container test would settle which mechanisms are open.
- **Data-service throughput.** Whether one FastAPI and psycopg process sustains 500 trigger writes/s was not benchmarked.
- **Hindsight's scale figures** are vendor data quoted from the repo's research file. I did not open the vendor post.
- **The NOTIFY ceiling** is one independent measurement on local NVMe. The lower ceiling on cloud volumes is that author's inference.
- **CloudNativePG details.** I did not check whether its operand images ship `pg_trgm`, or how the cluster behaves with SQL-only pgmq.
- **pgmq under RLS.** I confirmed the SQL has no row-security statements and the queue tables have no tenant column. I did not test adding policies.
- **`uv_build` with two modules.** `pyproject.toml:23` is configured for it; I did not run a build.
- **Legal sufficiency** of the deletion design. FB-11 is an engineering finding.
- **Not read:** `.agents/skills/` (development tooling, out of scope).

**External claims checked and found accurate.** `[V]`

- pgmq has a SQL-only install, states "Supported on Postgres 15-18", and has per-queue FIFO groups and topic routing.
- pgvector documents the untyped-column plus partial expression-index pattern TD-15 uses.
- The GenAI semantic conventions are still at Development status.
- `croniter` is maintained (7.0.0, November 2026).

**External claims found wrong or stale.**

- TD-2 and M-7: CloudNativePG published pgvector for PostgreSQL 19 on 2026-11-23, three weeks before those decisions were committed. The binding constraint on 19 is pgmq, whose SQL-only install is documented as unversioned with no supported upgrades.
- TD-20: "content events" (see FB-19).
- TD-14: "always consistent" (see FB-16).
- TD-9: "cannot leak" (see FB-14).
- TD-15: pgvector's HNSW index on `vector` is limited to 2,000 dimensions, and filters apply after the index scan unless iterative scans are enabled. Concurrent index builds on partitioned tables are unsupported in PostgreSQL.
- ADR-0011's default embedder: Anthropic's documentation states it offers no embedding model, so the default provider cannot supply one.