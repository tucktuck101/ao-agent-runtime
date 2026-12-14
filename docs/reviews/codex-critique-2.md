# 1. Verdict

**The amended design is still not safe to implement as specified.** Its remaining faults concentrate at boundaries the scope reduction did not remove: restoring past external effects, transferring authority through an orchestrator, isolating scopes inside one agent, and sharing one PostgreSQL cluster.

The most serious mistake is treating external orchestration and separate databases as removal of distributed-system problems. They move those problems across interfaces; they do not eliminate them.

The adopted fixes correctly address several original defects, including pgmq removal, content-off telemetry defaults, and uncertain-charge accounting. Those findings are not repeated here. This report attacks the amended protocols and their interactions.

**Evidence:** All requested design, review, ledger and research documents were read. External facts cited below were checked against primary sources. Failure scenarios are **[INFERENCE]**, not observed implementation failures. No files were changed and no tests or builds were run.

# 2. Findings table

**Reference shorthand:** “Ledger” means `docs/reviews/rebuttal-ledger.md`. Decision numbers identify its **“Maintainer decisions after the review”** table.

| ID | Severity | Area | Claim attacked — document reference | Failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX2-01** | **Critical** | Restore safety | Blocking Work items unfinished at the checkpoint replaces an external effect ledger — Ledger, decision **1**; ADR-0015, **“Between agents”** | Work accepted and completed after the checkpoint disappears entirely. Restored schedules or orchestrator retries recreate it, repeating external effects. A completed Run’s restored pending delivery can also replay despite the unfinished-work block. | Restore into a fail-closed recovery mode covering schedules, intake, outbox delivery and spending—not merely unfinished Runs. Reconcile against independently surviving receipts before reopening. |
| **CX2-02** | **Critical** | Cross-agent authority | Trust stamped at authenticated ingress; orchestrators may use the operator surface — Ledger, **FB-02**, decision **5**; ADR-0015, **“Between agents”** | An external-derived result from agent A travels through n8n and enters B under the orchestrator’s trusted credential. B treats attacker-influenced content as a trusted instruction. | Separate transport identity from content authority. Preserve provenance and trust ceilings across agent boundaries; separate routing credentials from approval/deployment authority. |
| **CX2-03** | **Major** | Scope confidentiality | Per-runtime grants and scope-filtered Memory remain sufficient inside each agent — ADR-0013, grants paragraph; ADR-0011, **“Scope, trust and deletion”**; Ledger, **CX-08/CX-03** | A maintenance job authorized for private and shared scopes writes a shared Observation containing private evidence. Its trust remains valid and its destination scope passes authorization, but later shared-scope readers receive private information. | Define server-enforced confidentiality propagation and per-Run authorization. Derived readers must be restricted by every contributing input unless explicitly declassified. |
| **CX2-04** | **Major** | Backup topology | Independently checkpointed agents share one PostgreSQL server/CloudNativePG cluster — ADR-0015, **“Topology”**; Ledger, decision **1** | Restoring one agent using the cluster’s physical backup also rolls back other agents—or requires an undocumented temporary-cluster extraction procedure. Their workspace checkpoints no longer align with database state. | Choose and document per-agent logical checkpoints or cluster recovery followed by isolated extraction. Include workspace alignment, scratch capacity and measured recovery bounds. |
| **CX2-05** | **Major** | Shared-resource isolation | Fleet fairness/isolation requirements disappear with per-agent databases — Ledger, **“Scope change”**, CX-13/FB-21/CX-14/FB-22 row; ADR-0015, **“Topology”** and rejected shared-database option | One agent’s ingest, indexing or storage growth exhausts shared I/O, connections or WAL space, stopping unrelated agents. | Retain cluster-wide resource governance: connection allocations, aggregate admission, maintenance scheduling, byte quotas and shared-storage headroom. |
| **CX2-06** | **Major** | Orchestration contract | Triggers plus Outcome Channel deliveries constitute the external workflow interface — ADR-0015, **“Between agents”**; architecture, **“Communication”**; TD-6; roadmap **M7** | A quiet successful Outcome is suppressed, leaving the workflow waiting. Alternatively, an outbox duplicate advances the wrong waiting step, or a delayed retry exceeds the 24-hour dedup window and creates fresh work. | Define a durable machine-completion protocol independent of human notification policy, with operation/attempt/delivery IDs, correlation, authenticated acknowledgements, replay rules and terminal-result lookup. |
| **CX2-07** | **Major** | Parked-work exhaustion | Parked Runs release concurrency; queued successors are exempt from shedding, aging and dedup expiry — Ledger, **FB-06**, **FB-07**, **CX-06** | Repeated requests park on different Sessions, continually releasing execution slots while accumulating durable continuations and exempt successors. `max_concurrent_runs` does not bound this resource. | Bound parked continuations, reserved Sessions and retained bytes separately, globally and per source. Reject excess work before acceptance and provide operator-visible expiry/cancellation controls. |
| **CX2-08** | **Major** | Erasure across agents | Redaction reaches derived copies, with specified exclusions — Ledger, decision **8**; ADR-0015, **“Between agents”**; roadmap **M7** | Deleting a subject from A leaves their data in n8n’s execution database and in B’s independent Sessions and Memory. These are not covered by the listed exclusions or local lineage cascade. | State the export boundary explicitly. Prefer governed references and carry export/lineage identifiers; define downstream erasure responsibilities and integration hooks. |
| **CX2-09** | **Minor** | Executor contract | “Tools run only in the tool-runner container” — Ledger, decision **6**; versus roadmap **M4/M5**, ADR-0014 **“No model calls”**, and TD-17 | Literal compliance puts MCP and Memory tools in an offline, credential-free runner where they cannot function. Following the retained host-side design instead violates the adopted universal rule. | Narrow the invariant to untrusted process/file execution and explicitly enumerate trusted Harness-side domain tools and network clients. |

# 3. Detailed Critical/Major findings

## CX2-01 — Critical: The chosen restore policy misses work that no longer exists

**Location:** Ledger, **“Maintainer decisions after the review,” decision 1**; ADR-0015, **“Between agents.”**

This is a defect in the adopted replacement for the effect ledger, not a repetition of the original inconsistent-backup finding.

Consider:

1. At checkpoint C, no Work item exists for a future schedule firing.
2. After C, the schedule fires, its Run performs an automatically permitted external action, and completes.
3. The agent loses its current durable state and restores C.
4. The schedule’s restored bookkeeping makes the firing eligible again.
5. The replacement Work item receives new execution records and repeats the action.

There is **nothing to block as “unfinished at the checkpoint.”** The entire original operation is absent.

External intake has the same problem: a surviving orchestrator can retry a request whose acceptance and completion vanished. A separate counterexample requires no vanished Work item: a Run is complete at C, but its outbox delivery is pending. The delivery succeeds after C; restoring C retransmits it. Blocking unfinished Runs does not touch it.

The security ledger’s consumed approvals do not close this generally. Some actions require no approval, and a new approval is not a receipt proving whether an earlier business operation occurred. Restoring the spend ledger also loses post-checkpoint charges, weakening the daily cap unless recovery accounts for them.

**Fix:** Make restoration an explicit, fail-closed operational state:

- Disable schedule catch-up, ordinary intake and outbox transmission.
- Reconcile business operations and deliveries against independently surviving receipts.
- Preserve logical operation identities through recovery.
- Reconstruct or conservatively charge lost spending.
- Require operator review wherever reconciliation cannot establish safety.

Dropping the effect ledger can remain a scope choice, but its price is **broader recovery quarantine**, not merely blocking the checkpoint’s unfinished rows.

## CX2-02 — Critical: The orchestrator becomes a trust-laundering service

**Location:** ADR-0015, **“Between agents”**; Ledger, **FB-02** and maintainer decision **5**.

The adopted trust rules constrain follow-ups submitted by the originating runtime. They do not specify what happens when the same content leaves that runtime and returns through another authenticated principal.

**Failure scenario [INFERENCE]:**

- A processes an attacker-controlled issue.
- Its result contains attacker-influenced instructions, recommendations or structured arguments.
- n8n submits those bytes to B using an authenticated integration credential.
- B’s ingress assigns the credential’s configured trust.
- B now has more authority over that content than A had.

No credential theft is necessary. The ordinary workflow is the laundering path.

Even if a human approved A’s outbound delivery, **permission to transmit those bytes is not permission to execute them as operator instructions at B**.

Decision 5 also permits an orchestrator to use the operator API. Without separate roles, a routing integration becomes an approval, Memory-promotion and potentially deployment authority across the agents it coordinates. That is a substantial new trust concentration, not “no messaging between agents.”

The [CaMeL paper, §§2 and 5.2–5.3](https://arxiv.org/html/2503.18813) directly distinguishes controlling which operations execute from controlling how untrusted values flow into their arguments. Moving values through an orchestrator does not make their origins trusted.

**Fix:**

- Distinguish **authenticated sender**, **authorized operation**, and **content provenance**.
- Make upstream agent output external-derived by default at downstream ingress.
- Preserve authenticated provenance and a non-increasing trust ceiling across transformations.
- Use separate least-privilege credentials for intake, result retrieval, approval and deployment.
- Require explicit declassification for a specific artifact/action, not blanket trust in the integration account.

## CX2-03 — Major: Trust inheritance does not preserve confidentiality

**Location:** ADR-0013, grants paragraph; ADR-0011, **“Scope, trust and deletion”**; Ledger, **CX-08/CX-03** and **“Scope change”** scope-isolation row.

The amended design propagates **integrity trust** through generated content. It does not define the corresponding rule for **who may read that content**.

These are independent properties. A private operator-authored Fact and a public operator-authored Fact have the same trust.

**Failure scenario [INFERENCE]:**

1. A maintenance job legitimately reads both a private subject scope and a shared project scope.
2. Consolidation emits an Observation tagged only with the project scope, containing information from the private source.
3. The writer has permission to read both sources and write the project scope.
4. Later project-scoped Runs retrieve the Observation.

Checking source access during expansion does not prevent this: the confidential content is already embedded in the authorized derived row.

There is a related identity gap. Grants attach to the runtime, while several Runs can serve different people or scopes using that runtime’s token. An immutable runtime principal does not establish an immutable **Run-specific authorization context**.

**Fix:** Define both:

- An ingress-bound actor and permitted-scope envelope for each Work item/Run.
- A derived-content rule restricting readers to those permitted by **all** contributing inputs.

If precise dependency tracking remains deferred, conservatively carry the confidentiality restrictions of the whole loaded Context. Maintenance jobs need the same rule. Broadening readership requires an operator declassification operation; a model-supplied scope tag is not sufficient.

## CX2-04 — Major: The backup unit and the claimed recovery unit differ

**Location:** ADR-0015, **“Topology”**; Ledger, maintainer decision **1**; roadmap **M4.5**.

The design promises bounded pauses and checkpoint restoration **per agent**, while putting all agent databases in one PostgreSQL cluster.

**Verified:** PostgreSQL’s [continuous-archiving documentation](https://www.postgresql.org/docs/current/continuous-archiving.html) explicitly states that physical recovery restores an **entire cluster, not a subset**. [CloudNativePG’s backup documentation](https://cloudnative-pg.io/docs/current/backup/) describes physical cluster backups and does not manage `pg_dump` logical backups.

**Failure scenario [INFERENCE]:** Agent A needs restoration to its checkpoint. Restoring the shared physical backup in place also rolls B–T back. Their current workspaces and downstream effects now correspond to different database histories. Alternatively, recovery must first restore a temporary cluster and extract A—but that procedure, its capacity requirements and its security-state handling are unspecified.

Logical per-agent backups are possible. That does not establish that copying a growing database and workspace completes during the chosen two-minute pause. Repeatedly abandoning overlong captures also supplies no successful-backup freshness guarantee.

**Fix:** Select a concrete procedure:

- Per-agent logical snapshots coordinated with workspace capture and blob pins; or
- Shared physical recovery into an isolated temporary cluster, followed by selected-agent extraction and controlled cutover.

Specify the snapshot boundary, workspace alignment, replay of external security decisions, required temporary storage, and recovery bounds. Test the actual supported Compose storage arrangement rather than assuming snapshot primitives exist.

## CX2-05 — Major: Separate databases do not remove the shared failure domain

**Location:** Ledger, **“Scope change,”** fleet-fairness/isolation row; ADR-0015, **“Topology”** and **“Considered Options.”**

Separate databases improve access-control separation. They do not allocate separate CPU, I/O, WAL, connection capacity or storage.

**Verified:** PostgreSQL documents shared cluster resources and warns that unrelated databases remain closely bound administratively in its [database overview](https://www.postgresql.org/docs/current/manage-ag-overview.html). Its [resource documentation](https://www.postgresql.org/docs/current/runtime-config-resource.html) explains how concurrent operations multiply memory use. Its [WAL archiving documentation](https://www.postgresql.org/docs/current/continuous-archiving.html) states that exhaustion of `pg_wal` storage causes a PANIC shutdown.

**Failure scenario [INFERENCE]:** One agent performs heavy ingestion or index maintenance while an archive destination is unavailable. WAL accumulates on the shared server. The resulting storage exhaustion takes all twenty agents offline, regardless of their individual queues and Run limits.

The active-Fact cap does not bound Session bytes, blob bytes, retained evidence, archive storage or WAL generation. A model-spend Budget is not a storage or database-resource Budget.

**Fix:** Keep cross-agent resource governance despite separate databases:

- Aggregate connection and query-concurrency allocations.
- Scheduling limits for index builds, migrations and maintenance.
- Per-agent ingress, upload and retained-byte limits.
- Shared disk/WAL reserve and admission cutoffs.
- Aggregate-load tests with one deliberately abusive or malfunctioning agent.

The new topology simplifies tenancy. Declaring fleet admission unnecessary discards a protection the topology still needs.

## CX2-06 — Major: Notification Outcomes are not a durable workflow protocol

**Location:** ADR-0015, **“Between agents”**; architecture, **“Communication”**; TD-6; roadmap **M7**.

Human notification policies may suppress quiet results or combine them into digests. A workflow waiting for completion cannot safely inherit those semantics.

**Failure scenarios [INFERENCE]:**

- A successful `nothing_to_report` Run sends no notification, so the orchestrator waits indefinitely.
- A terminal result arrives after the orchestrator has timed out and started a replacement attempt.
- The outbox retransmits a result and starts the next workflow step twice.
- A delayed retry arrives outside the default 24-hour dedup window and creates new work.

**Verified:** The [transactional-outbox pattern](https://microservices.io/patterns/data/transactional-outbox.html) explicitly requires idempotent consumers because a relay can publish more than once. n8n’s [Wait documentation](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/) says an execution’s resume URL can resume multiple Wait nodes sequentially. Consequently, a duplicate callback can reach a later waiting step unless correlation and deduplication are implemented around it.

The parked-thread dedup exception does not specify the lifetime or replay semantics of an external workflow operation.

**Fix:** Define a machine-facing completion envelope separate from human delivery policy:

- Stable logical operation ID, attempt ID and delivery ID.
- Exactly one durable terminal state per attempt, including quiet success, cancellation and expiry.
- Authenticated correlation and durable receiver deduplication.
- Terminal-result lookup after callback loss.
- Explicit late-result, timeout and replay rules.
- A supported dedup horizon; expired identities must not silently become new operations.

Move the two-agent acceptance slice forward to exercise this contract before advanced Memory stages. No internal message bus is required, but the HTTP boundary still needs a protocol.

## CX2-07 — Major: Parking escapes the resource bound

**Location:** Ledger, **FB-06**, **FB-07** and **CX-06**.

The fixes release execution capacity while parking, preserve Session reservations, pause wall-clock Budgets, and exempt queued successors from ordinary aging/shedding rules. Each rule can be justified individually. Together they introduce a separate, unbounded resource class.

**Failure scenario [INFERENCE]:**

1. A source submits work into many distinct Sessions.
2. Each Run quickly reaches an approval request and parks.
3. Parking releases its concurrency slot.
4. New work repeats the process.
5. Follow-up items accumulate behind reserved Sessions under the special exemptions.

`max_concurrent_runs=4` can coexist with thousands of parked continuations. A bounded ready queue does not bound this population once items leave it. Monetary Budgets limit model spending, not the retained continuation count, Session reservations, snapshots or operator attention.

**Fix:** Add explicit admission bounds for:

- Parked continuations.
- Reserved Sessions.
- Pending requests and successor items.
- Associated retained bytes.

Apply them per agent and per authenticated source. Enforce them before accepting work that creates the obligation. Preserve the existing no-silent-shedding guarantee; rejection and operator-controlled cancellation are preferable to retaining unbounded obligations.

## CX2-08 — Major: External orchestration creates undeclared copies outside erasure

**Location:** Ledger, maintainer decision **8**; ADR-0015, **“Between agents”**; roadmap **M7**.

The amended exclusions name backups, content telemetry and provider submissions. The newly central orchestration path introduces two more stores:

1. The orchestrator’s saved execution data.
2. Downstream agents’ independent evidence and Memory.

**Verified:** n8n’s [execution settings](https://docs.n8n.io/hosting/configuration/environment-variables/executions/) save successful and failed execution data by default. Its [Wait node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/) persists paused execution data to the database.

**Failure scenario [INFERENCE]:** A report containing a person’s data goes from A through n8n to B. `ao delete --subject … --sweep` on A removes A’s indexed and derived copies. n8n retains the report, and B retains a new Session and derived Facts with local provenance. A’s deletion epochs and source tombstones do not identify either copy.

This is particularly misleading because B is another instance of the same Harness in the same intended Software Factory—not merely an arbitrary recipient beyond operational control.

**Fix:** Make the guarantee boundary explicit and support a workable integration model:

- Prefer references to governed artifacts instead of copying full text through workflow state.
- Record exports and carry source/export identifiers downstream.
- Define downstream deletion responsibilities and hooks.
- Include orchestrator persistence and downstream-agent copies in the exclusion list unless propagation is actually supported.

Do not describe local redaction as reaching all derived copies of a factory-wide information flow.

# 4. Internal contradictions

These are contradictions in the **amended** design, not a list of stale first-round text awaiting rewrite.

| Conflict | Locations | Consequence and resolution |
|---|---|---|
| **Per-agent recovery versus cluster-wide physical recovery** | ADR-0015 **“Topology”**; Ledger decision **1** | Agent database separation does not supply independent physical restoration. Resolve with the concrete procedure in **CX2-04**. |
| **Fleet resource isolation removed, but the fleet still shares PostgreSQL** | Ledger **“Scope change”** fleet row; ADR-0015 **“Topology”** | Resource failures still cross agents. Retain aggregate governance as specified in **CX2-05**. |
| **Trusted authenticated orchestrator versus non-increasing provenance trust** | Ledger **FB-02/CX-03**, decision **5**; ADR-0015 **“Between agents”** | Routing can increase effective authority unless downstream ingress preserves content provenance. Resolve as **CX2-02**. |
| **Human notification delivery versus workflow completion delivery** | Architecture **“Communication”**; ADR-0015 **“Between agents”** | Suppression/digests and reliable terminal completion require different contracts. Resolve as **CX2-06**. |
| **Bounded intake versus specially retained parked obligations** | Ledger **FB-06/FB-07/CX-06** | The bounds cover different populations. Add explicit parked-state admission limits as in **CX2-07**. |
| **Every tool runs offline in the runner versus network/stateful native tools** | Ledger decision **6**; roadmap **M4/M5**; TD-17; ADR-0014 **“No model calls”** | **CX2-09 — Minor:** MCP clients and Memory domain operations need Harness-side capabilities excluded from the runner. Narrow the universal wording and define executor classes explicitly. |

# 5. What I could not verify

- **Executable guarantees:** The repository contains package scaffolding, not implementations of these protocols. No sandbox, authorization, recovery or deletion guarantee can yet be demonstrated.
- **Capacity and recovery bounds:** No hardware envelope, workload distribution, implemented schema, snapshot mechanism or measured restore procedure establishes the targets or two-minute capture bound.
- **Cross-agent security:** There is no concrete orchestrator workflow, credential-role matrix, provenance envelope or downstream authorization contract to inspect.
- **Archive behavior:** No implementation establishes authorized search, deletion, supersession handling or latency across archived Sessions and Facts.
- **Memory effectiveness:** The research does not establish that four-channel Memory improves this Software Factory workload. The adopted evaluation gates are future requirements, not evidence of delivery.
- **Dependency pins and deployment compatibility:** PostgreSQL major selection is reopened by the amendments; exact extension, container-runtime and telemetry-version compatibility remains unspecified.
- **Legal erasure compliance:** No legal conclusion is offered. The findings concern the design’s engineering guarantees and declared boundaries.