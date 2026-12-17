## 1. Verdict

**Not ready to close: 5 Major faults, 4 Minor faults. No Critical faults and no Simplify-High items.**

The round-5 changes generally improve the design. In particular:

- Fresh opaque cursor generations remove the earlier generation-collision problem.
- `--no-owner --no-acl` plus explicit target grants correctly handles source-role removal.
- Explicit `read_paths` and closed read headers close the previously reported HTTP-read bypass.
- Recovery now correctly preserves approved but unstarted calls.
- Recording governed reads in Session entries gives the erasure cascade durable evidence after a Run finishes.

The remaining Majors concern incomplete erasure coverage and restore/import procedures that cannot satisfy their stated guarantees.

**Evidence convention:** document statements below were verified against the repository. Failure scenarios are **[INFERENCE]** from those contracts, not observed runtime failures.

Abbreviations: **E** execution.md; **P** data-platform.md; **M** memory.md; **O** operations.md; **R** orchestration-and-operators.md; **T** trust-and-egress.md, all under `docs/design/`.

## 2. Findings

| ID | Severity | Area | Claim attacked / location | Concrete failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX6-01** | **Major** | Erasure coverage | M **MEM-9.4**, **MEM-9.7 step 1**; P **§6.1–§6.2**: only agents where the subject index or scan finds the subject are affected; workspaces are not scanned | An agent clones a repository containing the subject’s data into an area. No Session output mentions it. Its database scan finds nothing, so the agent is classified unaffected and its area is never reset. Erasure reports completion while retaining the data. | Conservatively include agents with unscanned workspace content in workspace cleanup, or provide a sound way to prove their copies do not contain the subject. Database absence cannot establish workspace absence. |
| **CX6-02** | **Major** | Erasure concurrency | M **MEM-9.7 steps 1–3**; P **§6.2 steps 2–4**: determine affected agents before the hold; delta-rescan only those agents | B’s scan finishes clean. During operator review, A’s still-running Run produces subject data which the orchestrator submits to B. B stores it before finalisation but remains “unaffected”; only A is held and rescanned. The copy in B survives. | Establish an explicit platform-wide cutoff and cover deltas from **every** agent before declaring one unaffected. Fence or track publications crossing that cutoff, including agents newly registered during the operation. |
| **CX6-03** | **Major** | Restore / runner identity | E **§1.4 `hello`**, **§3.3**, **§5.1**; P **§5.3**, **§5.7** | A surviving runner’s control volume holds `max_incarnation=100`. PITR restores the database’s incarnation allocator to 10. The replacement Harness registers as 11; every runner refuses its `hello`. The Harness therefore cannot execute or acknowledge the mandatory reset tasks, and recovery cannot open. | Make runner controller identity restore-aware. Either include an operator-authorised deployment lineage in the protocol or explicitly replace/reset controller state after stopping old controllers during restore/import. |
| **CX6-04** | **Major** | Restore / slot tasks | E **§2.7**, acceptance **S16**; P **§5.3 step 7**, **§5.6 Open** | Restore blocks an unfinished Run while its runner is Held. Slot-task handling waits for that Run to end. The operator chooses release, but recovery cannot open until reset tasks are acknowledged, and the Run cannot execute until recovery opens. Abandoning valid work becomes the escape hatch. | Authorise restore tasks to reset Held slots after revoking their old bindings, without requiring their blocked Runs to terminate. Preserve the documented fresh-scratch resume path. |
| **CX6-05** | **Major** | Portable import / ledger | P **§5.7 A.3**, **Import step 8**, **P26**; **§5.4**, **§5.9** | Export A, subsequently erase a subject on the source platform, then import the old bundle on another platform or under another agent name. The bundle contains neither the source ledger nor a protocol for obtaining its current records. Replaying the destination agent’s ledger cannot reapply the source erasure. Source-keyed HMAC tombstones also lack a specified key-migration procedure. | Specify source lineage and authenticated transfer of the relevant, current source ledger, with agent-name mapping and HMAC-key handling. Refuse recovery-open when that evidence is unavailable. Keep full replay; fix which ledger it replays. |
| **CX6-06** | Minor | Control-plane erasure | P **§4.2 Personal data**, **§6.1** versus R **§10 Actor example** and “erasure never needs to rewrite audit rows” | P pseudonymises principal fields and clears event `source`, but R’s fleet audit actor copies `"principal": "alice"` and nested `source_ip`. Following that exemplar leaves identifying audit data outside the listed cleanup. | Use opaque principal IDs in audit records and one governed address field. Include existing nested identifying attributes in pseudonymisation; correct the claim that audit never needs rewriting. |
| **CX6-07** | Minor | Semantic availability | M **MEM-4.3**, **MEM-5** | The model becomes `degraded` when embedding backlog crosses its threshold. MEM-5 says it keeps serving, but MEM-4.3 rejects any model not `ready`, and MEM-5 repeats “not ready is never queried.” A backlog unnecessarily disables usable vectors. | Permit queries in `ready` and `degraded`, reporting coverage; reserve refusal for registration/backfill states. |
| **CX6-08** | Minor | Viewer retention | O **§1.3 attempts retention** versus **§6.8 `attempt_payloads` and Retention** | The annual attempts purge encounters payload rows whose retention follows indefinitely retained Sessions. The foreign key prevents deletion; cascading instead destroys the viewer records that §6.8 promises to retain. | Separate retained call identity/viewer metadata from expiring accounting detail, or explicitly retain referenced attempts. Specify the foreign-key and purge behaviour consistently. |
| **CX6-09** | Minor | Removed Human-request categories | `docs/architecture.md`, **Decisions → Budgets**; O **§1.7 unknown-outcome breaker**; E **§6.1–§6.3**; R **§9.1** | Repeated schedule failures “raise a Human request” without a gated tool call or question. Separately, the provider breaker parks model-dependent work without creating a request whose resolution could resume it. Neither fits the retained two-kind lifecycle. | Emit an operator-alert event for schedule suspension. For a temporary provider breaker, use a resumable/retry-delayed state rather than a Parked run awaiting a Human request. |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX6-S1** | **Simplify-Medium** | Defer monthly Session partitioning and its ahead-of-time partition creation/alerts. **Location:** O **§2.5**, technical-decisions **TD-12**. | Durable append, ordered Session reads, compression and indefinite hot retention do not require partitions. The similarly growing `session_chunks` table is already unpartitioned. | Larger-table maintenance must be measured; future archival migration becomes more involved. | Medium: operator-run migration into a partitioned layout. |
| **CX6-S2** | **Simplify-Medium** | Remove delta-compressed request manifests (`base_attempt_id`, `keep_prefix`, periodic full manifests). Store complete lists of references per attempt. **Location:** O **§6.8 Manifest, not copies**. | Exact viewer reconstruction, redaction and content deduplication still hold: manifests contain references, not copied messages. | Additional manifest bytes; measure against the agent quota. | Low: introduce manifest compression later behind the viewer’s storage implementation. |
| **CX6-S3** | **Simplify-Low** | Replace the eight-element Exposure-source list and overflow machinery with one first-external-source witness. **Location:** T **§1.4**, **§4.4**, **§9.3**. | With two trust levels and updates only on a level drop, a Run has at most one downward transition. The full read history remains in Session entries. | Approvers receive one representative cause, not a misleadingly partial list. | Low: restore a list if more trust levels or a genuinely multi-source summary is introduced. |

## 4. Detailed Major findings

### CX6-01 — “Unaffected” cannot be inferred from stores that exclude workspaces

The reset strategy is sound **when the agent is selected**. The selection predicate is not.

M MEM-9.4 expressly skips areas and scratch. MEM-9.7 then selects agents solely from the subject index or that scan. Neither observes repository files that a tool fetched but never printed.

This is a flaw in the round-5 restriction to affected agents, not a request to restore per-file workspace scanning. Resetting every potentially affected workspace remains the simpler solution.

### CX6-02 — The first scan cannot permanently classify a live agent

The review interval is deliberately unbounded and Runs continue throughout it. Therefore a clean scan is only evidence about an earlier state.

A concrete sequence:

1. B’s scan reports no subject.
2. A continues processing the subject while the operator reviews candidates.
3. A’s Result reaches B through the supported orchestrator path.
4. The operator confirms.
5. Only initially affected A receives the hold and delta rescan.
6. B retains its newly received copy.

The accepted exclusion for **orchestrator-held** data does not exclude B’s platform-owned copy. Nor is this an irreversibility residual for an already-forwarded effect.

### CX6-03 — Database-generated monotonicity ends at the database restore boundary

`max_incarnation` survives outside the restored database, on `/ctl`. The incarnation allocator does not.

Opaque **Result** generations correctly solve client cursor reuse, but the runner protocol does not carry that generation or another restore lineage. Resetting scratch and areas cannot repair controller authentication because a successful `hello` is a prerequisite for performing those resets.

The restore drill needs a surviving runner whose remembered incarnation exceeds the restored allocator—not merely fresh runner containers.

### CX6-04 — A Held slot needs a restore override, not normal cleanup scheduling

The new acknowledgement mechanism fixes the earlier absence of a slot-side executor. Its waiting rule creates a dependency cycle:

```text
resume blocked Run
    requires recovery open
    requires task acknowledgement
    requires Held Run to end
```

P §5.6 explicitly permits leaving items blocked or releasing them; it does not require abandoning all Held Runs. E §5.5 also promises fresh-scratch resumption after restore.

The reset procedure should first revoke the old binding and establish that its processes are stopped, then reset and acknowledge the slot independently of the blocked Work item’s terminal state.

### CX6-05 — Full replay is correct, but the portable source is missing

This is **not** the resolved ledger-watermark fault. Replaying the whole relevant ledger is preferable.

However, P §5.7 explicitly supports planned moves, renamed imports and P26’s bundle “of another platform.” Its bundle inventory excludes the ledger. Nothing specifies:

- obtaining source records added after export;
- mapping source agent identity to the imported agent;
- preserving or translating source HMAC-key domains;
- refusing open when the source’s security history is unavailable.

A dump and its recorded source-cluster ID cannot supply those records. PostgreSQL also documents that [`pg_dump` exports one database, not cluster-global objects](https://www.postgresql.org/docs/18/app-pgdump.html); this design’s ledger is further outside every database.

## 5. Internal contradictions

The actionable contradictions are included above, rather than counted twice:

- **Erasure completeness versus affected-agent discovery:** CX6-01 and CX6-02.
- **Persistent runner controller identity versus database rewind:** CX6-03.
- **Held-task waiting versus recovery-open prerequisites:** CX6-04.
- **Portable import versus destination-only security history:** CX6-05.
- **Content-free audit assertions versus identifying actor fields:** CX6-06.
- **Degraded semantic service versus ready-only admission:** CX6-07.
- **Session-lifetime viewer records versus annual parent deletion:** CX6-08.
- **Only approvals/questions versus non-request operational waits:** CX6-09.

The removed direct-human delivery, signed artefact links, scratch retention, `user` trust and viewer approvals otherwise have coherent v1 replacements. I did not find another load-bearing v1 dependency requiring their return.

## 6. What could not be verified

- **Execution:** the repository contains documentation and package scaffolding, not implementations of these protocols. No tests, builds, linters or benchmarks were run; no files were modified.
- **Measurements:** capacity, restore duration, scan/REINDEX duration, retrieval quality and approval-volume targets remain unmeasured.
- **Deployment behaviour:** Docker Desktop isolation, full-PID-cgroup cleanup, runtime network attachment and live secrets-directory rescanning still require their specified spikes.
- **Portable ledger transfer:** no implementation or additional documented procedure establishes how it works.

Primary-source checks confirmed the relevant [PostgreSQL ownership/ACL restore options](https://www.postgresql.org/docs/18/app-pgrestore.html), [row-lock semantics](https://www.postgresql.org/docs/18/explicit-locking.html), [Docker isolated gateway behaviour](https://docs.docker.com/engine/network/port-publishing/), [Linux reaper self-exclusion](https://man7.org/linux/man-pages/man2/kill.2.html), [Standard Webhooks signing](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md), and the documented pgvector/pg_textsearch capabilities. These checks validate those external building blocks, not the unimplemented end-to-end guarantees.