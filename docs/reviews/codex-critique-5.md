## 1. Verdict

**Not ready to close review: 9 Major faults, 4 Minor faults, no Critical findings and no Simplify-High recommendations.**

Several round-4 changes are sound: broker-built HTTP effects remove caller-controlled effect bodies and headers; explicit recovery ownership closes stale-writer gaps; charge-at-settle budgets are coherent with serialized calls; and transport acknowledgement without processing acknowledgement works with a durable receiver inbox.

The remaining faults concentrate in erasure, recovery, cursor generations and logical import. These include flaws in round-4 fixes, not objections to already-accepted residuals.

**Evidence:** document statements and cited external behaviour were verified. Failure traces below are **[INFERENCE]** from those contracts; there is no implementation to execute.

Document abbreviations:

- **E:** `docs/design/execution.md`
- **P:** `docs/design/data-platform.md`
- **M:** `docs/design/memory.md`
- **R:** `docs/design/orchestration-and-operators.md`
- **T:** `docs/design/trust-and-egress.md`
- **O:** `docs/design/operations.md`

## 2. Findings

| ID | Severity | Area | Claim attacked / location | Concrete failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX5-01** | **Major** | Erasure / export | P §5.7 A.1, import step 7; P §5.4 | Erasure E-record N is appended, but its database change has not committed. Export records head N and snapshots the still-present content. Import replays only records **after** N, so that erasure is never applied and deleted content returns. | Replay all relevant ledger records idempotently, or establish an applied-through watermark consistent with the exported snapshot. A ledger head is not that watermark. |
| **CX5-02** | **Major** | Erasure / workspace | M MEM-9.3 drain step 3; MEM-9.4; E §6.8; P §6.1 | A Run copies subject data from an area into scratch without returning it as tool output, then parks with an oversized stash and retains its slot. Erasure permits the Run to park, skips scratch scanning, resets areas and deletes only **retained** scratch. The live Held scratch survives a reported-complete erasure and can repopulate stores after resume. | Include scratch belonging to every nonterminal Run in the erasure inventory. Wipe/cancel those Runs or sanitize their checkpoint before clearing the hold; cover Held scratch explicitly. |
| **CX5-03** | **Major** | Approval recovery | E §3.3, lines 435–450; §5.4, line 671; §6.2 | The Harness is down when the last approval resolves. The item becomes `resumable`, with an intentionally unresolved, approved `tool_use` and no started journal row. Registration calls that “needs repair”; recovery appends `interrupted`. Normal resume then either executes the approved call and produces a second result, or silently loses the approved operation. | Distinguish an unstarted parked continuation from an interrupted dispatched call. Recover only calls known to have started; preserve approved pending calls for §6.2 execution. |
| **CX5-04** | **Major** | Result erasure / receiver | R §4.3 steps 4 and 7; §4.7; §3.7 | A full Result delivery is in flight when erasure occurs. Its tombstone overtakes it. The receiver deletes the old inbox entry as instructed; the delayed full Result then arrives with a valid signature, creates a fresh pending entry and is processed using erased content. | Persist a per-Result tombstone/version independently of content and inbox payloads. Erasure must dominate older final events permanently; compare versions before deduplication or processing. |
| **CX5-05** | **Major** | Egress boundary | T §2.4, §3.10 and §5.4 HTTP adapter | An allowed generic HTTP upstream honours `X-HTTP-Method-Override` on GET. A tool sends a caller-built GET with an override to DELETE. The read adapter strips credentials but does not prohibit the override; the broker injects its credential and forwards a destructive operation without a Permit. | Use a closed request-header policy for reads too. Reject method-override headers and constrain upstream read semantics; do not limit canonicalization protections to nominal HTTP effects. |
| **CX5-06** | **Major** | Cursor generation / upgrade | P §0.3 “Cursor generation”, §5.3 and §5.10; R §4.6 | After upgrade and import, a client observes generation `1.2`. Restoring the retained pre-upgrade archive rolls the epoch back; restoring bumps it, and upgrading again resets the PostgreSQL timeline to 1 and bumps the epoch again. Generation `1.2` can recur with rewound Result sequences, accepting a stale cursor and skipping Results. | Give each dataset transition a fresh opaque generation, or use a counter outside restored state plus globally unique cluster lineage. A timeline number is unique only within its archive lineage. |
| **CX5-07** | **Major** | Logical import | P §5.7 import steps 1–6; §1.4 roles | `ao import --as agent_A2` creates A2 roles, but ordinary `pg_restore` restores ownership and ACL references to `agent_A_owner` and `agent_A`. On another platform those roles are absent and `--exit-on-error` aborts. On the source platform, target objects retain source ownership/grants and A2 cannot migrate or serve them correctly. | Suppress source ownership and ACL restoration, restore under the target owner, and rebuild the target grants explicitly. Specify this for both restore phases and sequence/default privileges. |
| **CX5-08** | **Major** | Platform erasure inventory | P §6.1 control-database row; §4.2 principal schema; R §10 audit; O §6.8 audit | A subject is an operator. Their `display_name`, named principal and source-address records remain in control/fleet audit data, although §6.1 excludes that database on the assertion that it contains only IDs, hashed keys and counters. Erasure reports completion while retaining personal data. | Inventory control-plane personal data. Define anonymization/redaction for principals and audit attributes, retaining opaque security identifiers where necessary. Include this in ledger replay. |
| **CX5-09** | **Major** | Runner sweep | E §1.6, line 184; acceptance S5 | The reaper runs as uid T, calls `kill(-1, SIGKILL)`, then enumerates uid-T processes until none remain. Linux excludes the caller from that kill, so the enumeration always finds the reaper itself. Every sweep times out and invokes the replacement/restart path, even when all tools died. | Exclude the known reaper from the completion predicate. Define S5 as absence of **tool** processes, not absence of every uid-T process. |
| **CX5-10** | Minor | Attempt schema | O §1.3, lines 132–150 | `attempts` has primary key `attempt_id` but is partitioned monthly. PostgreSQL rejects a partitioned primary key that omits the partition key. | Prefer an unpartitioned attempts table, or specify a valid composite key and migrate every reference/idempotency lookup consistently. |
| **CX5-11** | Minor | Area-label removal residue | E §2.2 versus T §1.2 and §1.4, especially line 159 | An operator Run binds an area but never reads it. E says binding does not affect Exposure; T says the Run becomes exposed at bind. Implementations following different documents produce different Result trust and Memory permissions. | Choose the current rule and remove the other contract. If E is authoritative, remove bound-area taint from T’s definition, threat table and saturation rule. |
| **CX5-12** | Minor | Deferred Memory features | `docs/adr/0011-memory-architecture.md` “Read path”; E §1.1 tool-placement table; O §1 and attempt kinds; `src/ao_harness/memory/__init__.py` | A developer following the current read-path/tool tables implements or exposes `reflect` in v1, although TD-19, the roadmap and M put it in Later Stage D. The scaffold still promises stages A–D. | Remove `reflect` from current v1 tool and budget enumerations, or mark each reference explicitly Later; update the scaffold description. |
| **CX5-13** | Minor | Approval-load acceptance | T §8.4 workload and approval target | At 200 actions/day, the proposed 2% protected-ref and 1% new-recipient traffic alone produces six mandatory approvals, exceeding the five/day target before cross-repository or injection cases are counted. A correct implementation cannot meet that proposed gate. | Reconcile the workload and threshold, or measure avoidable/repeated approvals separately from intentionally mandatory approvals. |

## 3. Simplifications

| ID | Rating | What to remove / merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX5-S1** | **Simplify-Medium** | Remove the logical-export ledger watermark optimization; replay the relevant ledger in full. **Location:** P §5.7. | Restore must reapply erasures/security changes; replay is already specified as idempotent, and the ledger is small. Also fixes CX5-01. | More work during rare imports. | Low: add an optimization later with a correctly defined snapshot-consistent applied watermark. |
| **CX5-S2** | **Simplify-Medium** | Replace the client-visible `(timeline, dataset_epoch)` generation with a fresh opaque dataset-generation ID. Retain timeline/major-version checks only for restore detection. **Location:** P §0.3, §5.3, §5.6, §5.10; R §4.6. | Stale cursors must be rejected after any dataset replacement. Also fixes CX5-06 without cross-lineage counter reasoning. | Negligible random-ID collision risk; every transition must rotate the ID. | Low. |
| **CX5-S3** | **Simplify-Medium** | Remove monthly partitioning from `attempts` initially. **Location:** O §1.3. | Durable attempt identity, settlement CAS, annual retention and daily rollups do not require partitions. It also preserves the simple global `attempt_id` key. | Batched retention deletes create vacuum work; measure before introducing partition complexity. | Medium: later partitioning requires a deliberate key/reference migration. |
| **CX5-S4** | **Simplify-Low** | Merge area provenance bookkeeping into existing run bindings and tool-journal records rather than maintaining a parallel `area_writes` lifecycle. **Location:** E §2.2 and §2.4. | Area identities, bindings and conservative writer history remain available; areas no longer have trust state and erasure resets them wholesale. | More joins for `ao area show`; document how crash-ended bindings are represented. | Low. |

## 4. Detailed Critical/Major findings

### CX5-01 — The exported ledger boundary is unsafe

The round-4 adjustment reads the ledger head **before** the snapshot and claims this captures an erasure whose commit follows the snapshot. It does the opposite:

1. Append E-record N.
2. Export reads head N.
3. Export snapshot still contains the subject.
4. Erasure commits.
5. Import replays records `> N`.

Record N is excluded despite its effects being absent from the snapshot. Earlier records can also remain unapplied, so merely replaying N inclusively is insufficient.

PostgreSQL’s [exported-snapshot contract](https://www.postgresql.org/docs/18/functions-admin.html#FUNCTIONS-SNAPSHOT-SYNCHRONIZATION) synchronizes database visibility; it does not make the external ledger head an applied-through watermark. Full idempotent replay is the simpler safe procedure.

### CX5-02 — Parked live scratch falls between the erasure mechanisms

The typed read set correctly covers governed reads. It cannot identify files copied entirely inside a runner.

That would be acceptable if workspace erasure removed every workspace copy. It does not: the erasure hold allows other Runs to **park**, while the erasure inventory resets areas and deletes **retained** scratch only. E §6.8 deliberately keeps oversized-stash Runs Held with live scratch intact.

A file can therefore survive without an exclusion being reported. This is not the explicitly accepted unreadable-blob residual. It is an omitted platform-owned storage class.

The fix must address Held scratch and stale stashes/bindings together; resetting only areas does not prevent later resurrection.

### CX5-03 — “Unresolved tool use” does not mean “interrupted tool”

Parking intentionally leaves gated `tool_use` entries unresolved until approval. The extended recovery predicate now treats that normal continuation as corruption whenever it becomes `resumable` before registration.

There must be durable evidence separating:

- approved but not dispatched;
- dispatched with known outcome;
- dispatched with unknown outcome.

Only the last two require recovery treatment. The synthetic `interrupted` result must not close an approved, unstarted continuation.

### CX5-04 — Tombstones need durable dominance, not just deletion

Removing processing acknowledgement is reasonable. The receiver contract remains responsible for durable local processing state.

The current erasure instruction deletes an inbox entry but does not preserve a durable “this Result is erased” decision. Delivery concurrency means deletion can precede receipt of an older full payload. Both events can be valid and arrive inside signature freshness limits.

The receiver needs a monotone per-Result state, such as `erased` plus the highest observed `result_seq`. Deleting content must never delete the tombstone or reopen admission of older content. This also needs to govern cursor reconciliation, where an erased representation retains the same Result ID.

### CX5-05 — Caller-controlled reads retain a method-override channel

The effect-path fix is good but incomplete. T §5.4 closes headers for effects while documenting only credential-header stripping for reads.

This is not hypothetical HTTP syntax: Express’s maintained [method-override middleware](https://expressjs.com/en/resources/middleware/method-override.html) permits configuring the original-method list to include GET, or all methods. With such an upstream, a nominal GET carrying the override can execute a write.

The broker’s stated action boundary must not depend on the caller avoiding an otherwise forwarded header. A closed read-header set is the boring fix. Broader unusual upstream semantics should require an explicit host configuration contract.

### CX5-06 — Timeline uniqueness does not survive archive-lineage changes

A concrete sequence:

1. PostgreSQL 18 archive: timeline 1, epoch 0.
2. Upgrade to 19: timeline 1, epoch 1.
3. Import the agent: timeline 1, epoch 2. Client stores cursor `1.2:900`.
4. Restore the retained PostgreSQL 18 backup: timeline 2, restored epoch bumped to 1.
5. Upgrade again: timeline 1, epoch bumped to 2.

The client’s old generation `1.2` now matches the new dataset, although its sequence may have rewound below 900.

PostgreSQL explicitly resets the new cluster to timeline 1 in [`pg_upgrade`](https://github.com/postgres/postgres/blob/REL_18_STABLE/src/bin/pg_upgrade/pg_upgrade.c#L824). [Timeline history](https://www.postgresql.org/docs/18/continuous-archiving.html#BACKUP-TIMELINES) distinguishes branches within an archive history; it is not a globally unique dataset identity.

### CX5-07 — Empty-database import still imports source identities

The new empty-database procedure avoids schema collisions. It does not handle role remapping for its explicitly supported renamed import.

PostgreSQL’s [`pg_restore`](https://www.postgresql.org/docs/18/app-pgrestore.html) restores ownership by default; `--no-owner` suppresses that, while `--no-acl` suppresses source privilege restoration. Neither is specified.

Creating target roles and issuing fresh credentials after restore does not rewrite ownership or ACLs already restored under source role names. Both pre-data/data and post-data restoration need controlled target ownership and explicit privilege reconstruction.

### CX5-08 — “Control database contains no content” is factually false

P’s principal schema contains `display_name`. R explicitly names people in audit events, and O records viewer source addresses. The requirements themselves identify approver identities as personal data.

Opaque principal identifiers can remain for security continuity without retaining display names and identifying attributes indefinitely. The design needs that distinction and an erasure path; excluding the whole control database is not justified by the actual schema.

### CX5-09 — The sweep completion predicate includes its own survivor

The reaper’s uid is T. Linux’s [`kill(-1, …)` behaviour](https://man7.org/linux/man-pages/man2/kill.2.html) excludes the calling process. Consequently, “enumerate uid T until none remain” cannot succeed while the reaper remains alive to send its acknowledgement.

This flaw defeats normal cleanup rather than allowing escaped tools: it fails closed into timeout/restart. That still prevents the specified healthy-slot lifecycle and S5 from passing. Explicitly exclude the reaper and test the absence of remaining tool processes.

## 5. Internal contradictions

These are actionable contradictions, not additional severity inflation:

- **Area Exposure:** E §2.2 explicitly excludes bind-time taint; T §1.4 explicitly requires it. **CX5-11.**
- **Pending approval recovery:** E §6.2 requires executing approved pending calls; E §3.3/§5.4 closes the same unresolved calls as interrupted after restart. **CX5-03.**
- **Erasure coverage:** M permits draining to parked state, but its workspace cleanup omits live parked scratch. **CX5-02.**
- **Control-plane data classification:** P §6.1 says IDs/hashes/counters only; its principal schema and audit contracts store identifying attributes. **CX5-08.**
- **Memory deferral:** TD-19 and the roadmap defer `reflect`, while current tool/read-path enumerations still include it. **CX5-12.**

I found no equivalent surviving v1 dependency requiring Relay, Results-by-reference, processing acknowledgement, pre-call reservation, or in-database hash chains. Their remaining explicit mentions principally document removal or Later work.

## 6. Could not verify

- **Runtime guarantees and acceptance results:** the repository is scaffolding and design documents, not an executable harness. No tests, builds, linters or benchmarks were run.
- **Numerical proposals:** capacity, latency, retrieval quality, approval volume and restore-time targets require the specified prototype workloads and recovery drills.
- **Deployment-dependent claims:** Docker Desktop volume isolation, hostile process cleanup timing, quota enforcement and provider output-bound behaviour still need their stated platform/provider tests.
- **Actual forward migrations:** no implemented migration set exists to demonstrate that migrating before restoring source post-data constraints is safe across schema versions. The import procedure should restore a complete source schema before ordinary forward migration unless it specifies and validates a different dependency protocol.

The explicit missing-base failure for bounded git bundles, post-RPO repeat risk, soft-quota overshoot and irreversibility of already-forwarded external effects were not promoted into new Major findings.