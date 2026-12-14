# 1. Verdict

**Not ready for design closure.** I found **1 Critical, 12 Major and 2 Minor faults**, plus **3 Simplify-Medium opportunities**.

Round 3 removed substantial unnecessary machinery. Several replacements are correct:

- Authenticated outbox delivery is now correctly separated from tool sink policy.
- Private areas per slot remove shared-workspace locking.
- A recovery claim is the right way to authorize repair writes.
- Generation-aware cursors correctly address fleet PITR rollback.
- Metadata-only telemetry and the governed viewer preserve the intended content boundary.
- M1’s GET-based walking skeleton is substantially more coherent.

The remaining faults concern incomplete transitions and dependencies left behind by those changes—not objections to the removed mechanisms themselves.

**M1:** its boundary slice is now sensible, but the specified reaper cannot complete a normal sweep. Companion acceptance-test allocations also still require later milestones.

All failure scenarios below are **[INFERENCE] from the documents**, not observed runtime failures. I read the authoritative documents and review history in full, inspected the repository scaffolding, and checked selected load-bearing external claims against primary sources. No files were changed; no tests, builds or linters were run.

Reference abbreviations:

- **E:** `docs/design/execution.md`
- **T:** `docs/design/trust-and-egress.md`
- **P:** `docs/design/data-platform.md`
- **M:** `docs/design/memory.md`
- **O:** `docs/design/operations.md`
- **R:** `docs/design/orchestration-and-operators.md`

# 2. Findings table

| ID | Severity | Area | Claim attacked — location | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| **CX4-01** | **Critical** | Approval binding | T §3.10, §5.4: method, URL and body identify the exact HTTP operation | An adversarial caller adds `X-HTTP-Method-Override: DELETE` to an approved POST. Its digest still matches, while a supported upstream interprets it as deletion. The same omission bypasses method-based `auto_effects` classification. | Construct outbound requests from an approved, closed operation description. Bind permitted effect-bearing headers; reject caller-controlled headers outside that description. |
| **CX4-02** | **Major** | Runner cleanup | E §1.6: repeat `kill(-1, SIGKILL)` until `ESRCH` | After every tool dies, the root supervisor remains PID >1. Linux still counts it during broadcast signaling, so the syscall does not produce the required `ESRCH`. Healthy sweeps time out and restart the container. | Determine completion by enumerating/reaping tool processes, not broadcast-signal return status. Keep cleanup independent of new process allocation. |
| **CX4-03** | **Major** | Recovery ownership | E §3.3, §3.4, §5.4, §5.7 | A crash during recovery leaves `recovering` rows owned by the previous incarnation; registration updates only `running`. Separately, clean-drain or runner-loss items are `resumable`, but their required pre-claim repair writes fail the guard. | Define one recovery-claim operation covering both interrupted `running` and existing `recovering`/repair-needed `resumable` items. |
| **CX4-04** | **Major** | Private areas and approvals | E §2.4, §6.8; T §3.5–§3.6, §3.10 | A commit exists only in slot A’s private repository. Approval parks and releases A; resumption lands in B, where that object and possibly the repository do not exist. Approved calls execute before another model turn can repair the situation. | Preserve approved git inputs as pinned portable objects, or retain the required slot. Require an explicit repository identity in the effect arguments. |
| **CX4-05** | **Major** | Erasure read set | M MEM-3, MEM-7.7, MEM-9.3; E §3.4 | A Run reads a document version or Objective checklist entry, then that content is erased. Those identifiers cannot be represented by the specified read set. Before any corresponding Session append, the Run remains unfenced and can publish the content. | Record every governed content read atomically using typed item/version identifiers, including documents, checklists and direct blob reads. |
| **CX4-06** | **Major** | Complete-scan concurrency | P §6.2; M MEM-9.3–MEM-9.5 | The scan passes a destination table. A Run then copies subject data into it and completes before the source is revoked. Its read set is deleted at completion; neither the later fence nor the completed scan catches the copy. | Add an erasure/publication barrier covering the scan, review and finalization interval, or drain writers and scan a stable retained inventory. |
| **CX4-07** | **Major** | Erased Result propagation | R §3.7, §4.3, §4.6, §7.3; P §6.3 | A previously processed Result is erased. Replayed tombstones are discarded by `(agent,result_id)` dedup; incremental listing never revisits its old sequence; conditional GET retains the same ETag. The erasure callback supplies no affected identifiers. | Give erasure an independently processable revision/event identity, change validators, and expose affected Result/artefact identifiers through an authenticated change feed. |
| **CX4-08** | **Major** | Per-agent restore cursors | P §5.6–§5.7; R §4.6 | Logical import rewinds one agent’s `result_seq` on the existing cluster, but changes no PostgreSQL timeline. Its old cursor remains accepted and skips new Results below its saved sequence. | Include a per-agent dataset generation rotated on import and fleet restore; reject any mismatched generation. |
| **CX4-09** | **Major** | Export security replay | P §5.7, export steps 1–3 and import step 4 | An erasure occurs after the export snapshot but before the bundle timestamp. The dump contains the erased content; import replays only records after the bundle timestamp, skipping the intervening erasure. | Replay the bundled ledger and subsequent platform ledger idempotently, using explicit ledger sequence boundaries rather than a completion timestamp. |
| **CX4-10** | **Major** | Blob backup continuity | P §2.5, §5.2 | Base backup and blob copy share a heavy slot of capacity 1. A long base backup prevents the promised 60-second blob copying, expanding possible blob loss far beyond the documented last interval. | Separate continuous blob replication from base-backup concurrency, and specify successful-backup eligibility against blob-copy progress. |
| **CX4-11** | **Major** | Trust enforcement | M MEM-8.2 versus T §1.4, §7.4–§7.5 | An operator-triggered Run binds an external workspace. Its overall Exposure becomes external, but Memory’s separately defined `trust_floor` can remain operator. Memory consequently permits it to forget or supersede an operator Fact. | Use authoritative overall Exposure for these decisions; eliminate or strictly subordinate the duplicate Memory floor. |
| **CX4-12** | **Major** | Provider isolation after limiter removal | O §1.8; ADR-0015, rejected shared limiter | Distinct keys can share a workspace; distinct workspaces still share organization limits. One agent exhausts a shared organization limit while remaining within its own configured limit, stopping others. Unique-key checking does not prevent it. | Validate workspace/project separation and aggregate allocations against organization limits, or explicitly narrow the isolation guarantee. No shared runtime limiter is necessarily required. |
| **CX4-13** | **Major** | Logical import execution | P §1.4, §4.5, §5.7 import steps 1–2 | Import first provisions “exactly as §1.4,” creating migrated tables and fresh `platform_meta`, then restores pre-data and data over them. Object creation conflicts; restoring source metadata also conflicts with the newly assigned `db_uuid`. | Specify an empty-database import path, metadata exclusions/rewrites, migration ordering and fail-on-error behavior before registration. |
| **CX4-14** | **Minor** | M1 acceptance allocation | `docs/roadmap.md`, M1 scenario 9; R §14 | R assigns callback-delivery C5 and the full trust matrix C14 to M1, although callbacks, references and relays arrive later. “Every client request” carrying an epoch also includes pre-Run intake/authentication calls that have none. | Allocate test subcases explicitly and restrict incarnation/epoch requirements to their defined ownership scopes. |
| **CX4-15** | **Minor** | Canonical configuration | `docs/architecture.md`, `agent.yaml` starting shape; R §3.3 | The canonical example’s nested `tests` object omits `additionalProperties: false`; the declared deployment validator rejects every object without it. | Make the canonical example satisfy its own closed-schema rules. |

# 3. Simplifications table

No Simplify-High recommendation is warranted this round.

| ID | Rating | What to remove or merge — location | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX4-S1** | **Simplify-Medium** | Merge Memory `trust_floor`, `seen_external` and separately thresholded exposure flags into the authoritative Exposure record and derived views — M MEM-8.2; T §1.4 | Monotone trust, Memory labelling, forget restrictions, Result trust and approval display | Coarser diagnostic separation of Memory-origin exposure; retain source kinds for that diagnostic | Low: a diagnostic projection, without changing authority |
| **CX4-S2** | **Simplify-Medium** | Remove the second untrusted HTTP translation for approval-backed effect tools — T §3.6, §3.10, §5.4 | Exact-operation approval and broker-held credentials: the broker already possesses the canonical operation and can send that operation directly | Less freedom for effect-tool implementations; unusual request formats need explicit adapters | Medium: restore a verified translation interface when a real consumer needs it |
| **CX4-S3** | **Simplify-Medium** | Merge `deliveries` and `notification_outbox` transport bookkeeping while keeping notification selection separate — R §3.5, §4.10; P §3.5 | Machine delivery remains unconditional; human suppression happens before eligible human deliveries enter the common transport | A shared transport must not accidentally apply human policy to machine rows; enforce kind-specific operations and R3 tests | Low–medium: split transport storage later without changing the wire contract |

# 4. Detailed Critical and Major findings

## CX4-01 — The operation digest omits effect-bearing HTTP metadata

**Location:** T §3.10 and §5.4.

The HTTP canonical operation contains `{destination, method, url, body}`. The adapter strips authentication headers, but specifies no closed outbound-header policy.

This is not merely theoretical HTTP flexibility. Express’s [official method-override documentation](https://expressjs.com/en/resources/middleware/method-override/) demonstrates a POST with `X-HTTP-Method-Override: DELETE`, interpreted upstream as deletion.

An approved ordinary POST and that destructive request therefore have the same specified digest. Method-based classification also sees POST rather than DELETE.

**Fix:** The broker should construct the request from the approved operation, including fixed media type and permitted semantic headers. Do not forward arbitrary caller metadata alongside a matching digest. CX4-S2 removes much of this attack surface.

## CX4-02 — The sweep’s completion condition cannot work

**Location:** E §1.6.

The supervisor is expressly PID 1’s child. It remains alive while the reaper sweeps.

The [Linux implementation of `kill_something_info`](https://github.com/torvalds/linux/blob/master/kernel/signal.c) counts visible processes other than PID 1 and the caller. An unauthorized supervisor target still increments `count`; `ESRCH` is returned only when that count is zero. Consequently, removing all uid-T tools does not establish the specified termination condition.

This undermines normal `unbind`, higher-incarnation `hello`, recovery ordering and S5—not just the hostile full-PID case.

**Fix:** Separate “send termination signals” from “prove no tool process remains.” Use process enumeration/reaping or another explicit lifetime primitive without allocating another cleanup process.

## CX4-03 — Recovery works only for the first interrupted-running case

**Location:** E §3.3–§3.4, §5.4 and §5.7.

Two reachable paths remain uncovered:

1. Incarnation A dies while repairing a `recovering` item. B’s registration updates only A-owned `running` items. The item remains owned by A, so B cannot repair it.
2. A drain or runner loss produces `resumable` work with interrupted calls. §5.4 requires repair entries before claiming; §3.4 permits those writes only in `recovering`, `running` or restricted `cancelling`.

The statement that another crash “takes a new recovery claim” has no corresponding transition.

**Fix:** Centralize recovery acquisition, epoch advancement and owner transfer for every repair-needed continuation. Test crashes during recovery itself and clean-drain resumptions with unknown calls.

## CX4-04 — Immutable git identity is not portable git state

**Location:** E §2.4 and §6.8; T §3.5–§3.6 and §3.10.

A commit hash identifies immutable bytes but does not ensure those bytes exist in the resumed slot. Only scratch is stashed; private area repositories are not. An intervening Run can also change the original slot’s repository state.

Moreover, the example `git_push` accepts `commit` and `branch`, while canonical derivation requires a repository. Mutable `origin` configuration is not an independently stored argument.

**Fix:** Make repository identity explicit and preserve the approved object closure—such as a pinned bundle—through parking. Otherwise keep the required slot and document that resource cost.

## CX4-05 — Some governed reads cannot trigger the erasure fence

**Location:** M MEM-3, MEM-7.7 and MEM-9.3.

The read-set schema represents Facts, Observations and Session entries. Documents and checklist entries have their own read semantics and trust propagation, but no corresponding read-set representation.

Relying on a later Harness Session append leaves a race and contradicts the server-observed-read rationale: content has already been delivered before that append happens.

**Fix:** Generalize read tracking to typed content/version references. Every governed read must record delivery under the same erasure serialization discipline as Memory hydration.

## CX4-06 — A complete scan is not a consistent scan

**Location:** P §6.2; M MEM-9.3–MEM-9.5.

The replacement for cross-agent lineage scans each retained store, then waits for operator confirmation. No publication barrier spans that interval.

A writer can copy the exact subject string into an already-scanned store and terminate before the revoke phase. Terminal completion deletes its read set. This counterexample needs no paraphrasing or imperfect subject matching.

**Fix:** Specify how erasure closes over concurrent publications. A safe initial implementation could drain affected agents and prevent publication until inventory, confirmation and revocation finish. A more concurrent protocol needs explicit change tracking and a final barrier.

## CX4-07 — Consumers cannot reliably observe Result erasure

**Location:** R §3.7, §4.3, §4.6 and §7.3; P §6.3.

All three normal observation paths miss the transition:

- Callback replay has the same Result identity and is discarded by the mandatory inbox dedup rule.
- Incremental listing retains the original sequence, already behind the consumer’s cursor.
- Conditional GET retains `ETag=result_id`.

The last point also violates the purpose of an HTTP validator: [RFC 9110 §8.8.1](https://www.rfc-editor.org/rfc/rfc9110#section-8.8.1) requires a strong validator to change when observable representation data changes.

The separate erasure callback names neither affected Results nor a queryable subject/reference set.

**Fix:** Treat erasure as a new content revision with its own processing identity and reconciliation position, while retaining the original logical Result identity.

## CX4-08 — Timeline generation covers fleet PITR, not logical import

**Location:** P §5.6–§5.7; R §4.6.

PostgreSQL documents [control data as cluster-wide](https://www.postgresql.org/docs/18/functions-info.html#FUNCTIONS-INFO-CONTROLDATA). [`pg_restore`](https://www.postgresql.org/docs/18/app-pgrestore.html) reconstructs database objects through commands; importing one database does not promote the cluster onto another timeline.

Thus a supported per-agent rewind reintroduces precisely the cursor-loss scenario generation was added to solve.

**Fix:** Rotate a per-agent dataset generation on import as well as fleet recovery. The existing fresh database identity is a useful ingredient; clients need inequality detection, not necessarily a globally increasing integer.

## CX4-09 — Export timestamps skip security changes during the dump

**Location:** P §5.7.

Example:

1. Snapshot S contains a subject.
2. Erasure E commits while the dump continues.
3. Bundle B completes after E.
4. Import restores S and replays only records after B’s timestamp.

E is absent from S and excluded by the replay cutoff. Including E in the bundle does not help unless import explicitly replays that included ledger.

**Fix:** Replay all bundled security records plus subsequent target-platform records, idempotently. Record snapshot and ledger sequence boundaries explicitly; wall-clock completion time is not the snapshot’s security boundary.

## CX4-10 — Base backup serializes away continuous blob copy

**Location:** P §2.5 and §5.2.

The `backup` heavy slot has capacity one and includes both base backup and blob copy. A base backup lasting ten minutes necessarily prevents that slot’s 60-second blob-copy work for ten minutes.

The accepted missing-last-interval risk therefore becomes missing-the-entire-backup-duration risk. This is introduced by the zero-pause replacement’s scheduling composition.

**Fix:** Give blob replication independent bounded capacity and monitor actual copy progress. Do not describe the configured polling interval as its effective recovery bound.

## CX4-11 — Two trust minima disagree on authorization

**Location:** M MEM-8.2 versus T §1.4 and §7.5.

Overall Exposure includes workspace labels and broker responses. Memory’s floor explicitly includes the ingress ceiling and Memory/document/checklist reads, then feeds into overall Exposure—not vice versa.

Memory nevertheless authorizes forget and supersession using its narrower floor. Following the Memory owner’s specification permits an external-exposed Run to alter higher-trust Memory.

**Fix:** Use one authoritative minimum for authorization. Retain Memory-specific source information only for explanation and metrics.

## CX4-12 — Provider keys are not resource partitions

**Location:** O §1.8; ADR-0015.

Anthropic’s [primary documentation](https://platform.claude.com/docs/en/api/rate-limits#setting-lower-limits-for-workspaces) states:

- Unconfigured workspace limits match organization limits.
- Organization limits continue to apply even when workspace allocations sum above them.

A key uniqueness check proves neither distinct workspaces nor safe aggregate allocation. The removed limiter can remain removed, but its replacement needs a provisioning contract stronger than “different keys.”

**Fix:** Record and validate workspace/project identity, require limits, and budget their aggregate against organization constraints. Explicitly distinguish per-agent ceilings from guaranteed remaining capacity.

## CX4-13 — Import provisioning and restore ordering conflict

**Location:** P §1.4, §4.5 and §5.7.

“Provision exactly as §1.4” runs migrations and creates fresh routing metadata. The next import step restores schema and data from the source bundle, which includes those same objects and old metadata.

[`pg_restore`](https://www.postgresql.org/docs/18/app-pgrestore.html) does not silently merge these meanings; by default it continues after errors and reports them. The procedure needs an explicit empty-target path and metadata transformation.

**Fix:** Create roles and an unregistered empty database, restore under controlled ownership, migrate in a compatible order, rewrite destination-specific metadata, validate, then register/open. Abort on restore errors.

# 5. Internal contradictions

| Locations | Contradiction | Resolution |
|---|---|---|
| E §5.7 versus §3.3 | A second crash takes a new recovery claim, but registration does not transfer existing `recovering` rows | CX4-03 |
| E §5.4 versus §3.4 | Repair-needed `resumable` work writes before claim, but the guard excludes it | CX4-03 |
| M MEM-8.2 versus T §7.5 | Forget uses the Memory-only floor versus overall Exposure | CX4-11 |
| P §5.7 versus R §4.6 | Per-agent import rewinds state, but generation changes only with cluster timeline | CX4-08 |
| R §4.3/§7.3 versus §3.7 | Same-identity events are discarded, but an erased same-identity Result must be processed | CX4-07 |
| P §2.5 versus §5.2 | One backup slot serializes base backup and supposedly continuous blob copying | CX4-10 |
| R §14 versus roadmap M1 | M1 acceptance includes delivery and later trust/relay cases | CX4-14 |
| Architecture canonical YAML versus R §3.3 | Nested Result object is open, while deployment requires every object closed | CX4-15 |

# 6. What could not be verified

- **Executable guarantees:** the repository contains scaffolding, not implementations of these protocols. No runtime safety claim was experimentally established.
- **Docker Desktop isolation and cleanup:** requires the named Linux/macOS sandbox spike, including the revised sweep-completion condition.
- **Capacity, latency and recovery targets:** no measured workload/hardware envelope establishes them.
- **Search deletion guarantees:** primary `pg_textsearch` documentation supports the selected ranking, filtering, preload and compaction mechanisms; it does not establish this design’s physical-erasure guarantee.
- **Complete integration behavior:** no executed n8n/Kestra workflow establishes the signing, inbox, acknowledgement and erasure-update protocol.
- **Every external assertion:** I independently checked the primary sources supporting the findings above and selected architectural claims; I did not revalidate every vendor-specific assertion in the documents.
- **Legal compliance:** this is an engineering review of the stated erasure boundary, not a legal determination.