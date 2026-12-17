## 1. Verdict

**Not ready to close: 0 Critical, 2 Major, 2 Minor. No Simplify-High items.**

The Majors are an import procedure that cannot restore ordinary retained attempts, and credential rotation that breaks ownership-based workflow recovery.

**Correct as written:**

- Every erasure kind now uses the same hold-and-cancel mechanism.
- The fixed wait set covers pre-reset scratch, including Held slots. The upstream-refill exclusion is explicit; I do not re-raise that accepted boundary.
- Cancelled-erasure finalisations retain and replay completed deletions.
- Reapplying current policy before recovery opens is the right security rule.
- Restore detection records the timeline baseline only after setting every agent’s recovery state.
- Key removals, principal disables and role reductions have explicit S-records.
- Population has its own pool, counts against slot capacity and no longer excludes itself.
- Searches found no live dependency on read-intersection fencing, stored operator-login sessions, runtime schedule tools, Extension-registered schedules or the broker read-decision cache.

**Evidence:** document contracts were verified against the repository. Failure scenarios below are **[INFERENCE]**, not observed implementation failures. No files were modified and no tests, builds or benchmarks were run.

Abbreviations: **P** = `docs/design/data-platform.md`; **O** = `docs/design/operations.md`; **R** = `docs/design/orchestration-and-operators.md`; **E** = `docs/design/execution.md`; **M** = `docs/design/memory.md`.

## 2. Findings table

| ID | Severity | Area | Claim attacked / exact location | Failure scenario [INFERENCE] | Suggested fix |
|---|---|---|---|---|---|
| **CX9-01** | **Major** | Logical import | P **§5.7 Import, step 2**, line **663**; O **§1.3**, line **141** | Import omits all price-version data but restores attempts whose `price_version` references those rows. The post-data pass recreates the foreign key and fails before step 9 can load current policy. An ordinary bundle containing a completed model call is sufficient. | Restore historical immutable price versions as historical data, preserving their identities. Separately select the current deploy-loaded version. Do not activate imported policy merely because its historical rows exist. |
| **CX9-02** | **Major** | Credential rotation / workflow ownership | R **§2.5**, line **221**; **§3.5**, line **406**; **§8.1**, line **774**; O **§3.6**, line **458** | Service credential A submits work using the shipped `results.read:own` configuration. Required rotation creates credential B. B is a different submitter: retries receive 403 and Result reads receive 404, including for work parked across rotation. The router cannot perform its documented restart/reconciliation recovery with its replacement credential. | Bind logical ownership to a stable integration principal and agent, not the replaceable secret record. Keep the issuing credential ID for audit. Rotation must preserve ownership without granting `results.read:agent`. |
| **CX9-03** | Minor | Erasure cutoff | P **§2.5**, line **321**, and **§6.2 step 2**, line **744**; M **MEM-9.4**, line **699** | A transaction starts before the overlap window, enters commit within `max_txn_seconds`, then experiences a WAL-flush stall exceeding `commit_slack_seconds`. Its row becomes visible after the scanner passed and is too old for the next delta. Adding a configurable allowance does not establish a bound. | Detect outstanding transactions older than the overlap boundary and retain/rewind that boundary until they finish, or perform a final complete scan. Otherwise explicitly qualify completeness for flush stalls beyond the allowance. |
| **CX9-04** | Minor | Stateless-login acceptance | `docs/roadmap.md` **M1 acceptance scenario 5**, line **55**, versus R **§8.1 Sign-in**, line **770** | M1 requires a replayed challenge to be refused. The stateless protocol explicitly permits replay of a signed answer throughout its 60-second validity. A correct implementation therefore fails the milestone’s acceptance condition. | Make the acceptance scenario reject altered, expired and wrong-platform/listener challenges, while explicitly accepting replay within the documented validity window. |

## 3. Simplifications table

| ID | Rating | What to remove or merge — location | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| **CX9-S1** | **Simplify-Medium** | Remove the persistent per-item `erasure_fenced` boolean and its separate authorization predicate: E **§3.1**, line **384**, **§3.4**, lines **493–512**; M **MEM-9.3**. Derive the diagnostic from the terminal reason instead. | Every affected Run loses ownership, its binding closes and it becomes terminal in the same hold transaction. Existing epoch, ownership and allowed-state checks already reject all subsequent Run writes and permits. The agent hold still prevents claims. | No additional authorization risk under the specified atomic terminal transition. Preserve the existing `erasure_fenced` error by deriving it from terminal reason `erased`. | Low: an additive marker if a future design permits fenced Runs to remain non-terminal. |
| **CX9-S2** | **Simplify-Low** | Merge `metadata` and `reference` telemetry profiles: O **§6.5**, lines **825–833**; technical-decisions **TD-20**. Always include the opaque entry and journal references. | Content never leaves through telemetry; `ao inspect` remains authenticated and audited. Both profiles already export Run/Session identifiers and inspect references. | Slightly more metadata and identifier correlation in the collector. | Low: restore an exporter allowlist switch if an actual deployment requires fewer identifiers. |

## 4. Detailed Major findings

### CX9-01 — Excluding historical price rows makes import fail

**Verified contracts:**

1. O §1.3 declares:
   ```sql
   price_version int references price_versions
   ```
2. Attempts are retained with their Sessions.
3. P §5.7 step 2 omits **price-version table data**, restores other data and then runs the **post-data** pass.
4. Current prices are loaded only in step 9.

PostgreSQL documents that post-data includes constraints, and adding a foreign key normally validates existing rows:

- [pg_restore — sections and selective restoration](https://www.postgresql.org/docs/18/app-pgrestore.html)
- [ALTER TABLE — ADD constraint validation](https://www.postgresql.org/docs/18/sql-altertable.html)

**Concrete trace:**

- The bundle contains attempt A referencing price version 7.
- Import restores A but leaves `price_versions` empty.
- The post-data pass adds A’s foreign key.
- Validation finds no version 7.
- `--exit-on-error` aborts import, leaving the agent `importing`.

Loading today’s price file earlier is not enough: it need not reproduce version 7, and replacing that historical version would destroy the attempt’s pinned accounting meaning.

**Recommended repair:** distinguish **historical immutable records** from **current policy selection**. Preserve imported historical price rows and their references; load current operator policy separately and make only that version current. The round-8 security correction remains intact.

### CX9-02 — Rotating a secret changes the logical owner

**Verified contracts:**

- R §2.5 binds correlations to the service **credential**, not its stable principal.
- R §3.5 defines `submitter_id` as that credential.
- The shipped grants example uses `results.read:own`.
- Service credentials must rotate at least every 90 days.
- O §3.6 rotation creates replacement credential B and eventually revokes A.
- R §7.2 requires the router to retry uncertain submissions, resume pending inbox entries and reconcile Results.

**Concrete trace:**

1. A submits C; C parks awaiting an operator.
2. A rotates to B with the same agent, source and rights.
3. The router restarts and retries C using B.
4. C exists, but B is not its submitter: R §2.5 returns 403.
5. After C completes, B cannot recover it by Result lookup because `results.read:own` excludes A’s submissions.

The overlap merely postpones the failure. Keeping revoked secrets or broadening B to agent-wide reads contradicts the intended rotation and least-privilege paths.

**Recommended repair:** use the existing service-principal concept as the stable ownership identity. Keep authentication/revocation bound to each credential record, but bind correlation access, own-work cancellation and own-Result reads to the stable integration principal within its agent. Add the rotation-across-park and router-restart cases to the contract tests.

## 5. Internal contradictions

| Locations | Contradiction |
|---|---|
| P **§5.7 step 2** versus O **§1.3** | Import removes referenced historical price rows while restoring their referencing attempts — **CX9-01**. |
| R **§2.5 / §3.5** versus O **§3.6** and R **§7.2** | Replaceable credential identity owns permanent workflow bindings, but rotation is required and restart recovery assumes those bindings remain accessible — **CX9-02**. |
| Roadmap **M1 acceptance 5** versus R **§8.1** | Signed-answer replay is both forbidden and explicitly permitted — **CX9-04**. |

The cutoff issue is an unsupported completeness bound rather than a direct textual contradiction.

## 6. What could not be verified

- **Runtime behavior:** the repository remains design documents and package scaffolding. None of the proposed protocols has implementation evidence here.
- **Measurements:** capacity, population bandwidth, scan/REINDEX duration, memory quality and restore-time targets still require their named spikes and drills.
- **Deployment behavior:** Docker Desktop isolation, PID-exhaustion cleanup, runtime network attachment and secret-directory rescanning were not exercised.
- **Authentication:** the cross-platform relay claim needs an explicit CLI rule binding the challenge’s platform ID to a previously trusted destination identity; merely signing a server-supplied ID does not independently establish that binding.
- **Third-party breadth:** provider pricing, extension packaging and every git/npm/pip behavior were not independently revalidated.

Primary-source checks confirmed PostgreSQL foreign-key/restore behavior, row-lock conflicts, Docker isolated-gateway semantics, Standard Webhooks signing, JCS constraints and n8n’s documented webhook primitives. PostgreSQL 18’s [commit implementation](https://raw.githubusercontent.com/postgres/postgres/REL_18_STABLE/src/backend/access/transam/xact.c) also confirms that transaction timeout is disabled before `RecordTransactionCommit()`, which performs WAL flushing; the round-8 caveat therefore still applies on 18.