# Round 7 review (Fable): FB7

## 1. Verdict

**Not closed: 0 Critical, 1 Major, 24 Minor, 0 Simplify-High (2 Simplify-Medium, 7 Simplify-Low).**

The one Major is again in the erasure procedure, in the round-6 revoke-then-confirm step. "Revoked" is defined only for Memory-shaped items, while the delta pass also finds queued Trigger payloads, Results and blobs, and the hold clears before the confirmation. The other round-6 mechanisms hold; their faults are edges and unremoved text. Most of the round-6 contradiction table (fable-critique-6 §5) was not applied.

Abbreviations: E execution.md, T trust-and-egress.md, P data-platform.md, M memory.md, O operations.md, R orchestration-and-operators.md, A architecture.md, G GLOSSARY.md. `l.N` is a raw file line. Every failure trace is **[INFERENCE]** from the text; nothing is executable.

**Checked and correct:**

- **Runner reset on a new cursor generation** (E §1.4 l.144, §5.1, S6). I traced a fleet restore with the allocator rewound to 10 against a runner remembering 100, a second restore to an older point, a per-agent import and a major upgrade. Each ends with one accepted controller and a sweep before the reply. CX6-03 is closed, with one residual (FB7-13).
- **Restore tasks on non-`Bound` slots** (E §2.7, P §1.8, P §5.3 step 7). With the Harness alive through the restore, re-registration, the new-generation `hello`, the sweep to `Held`, the tasks, the acknowledgements and `ao recovery open` follow in order. The CX6-04 cycle is gone.
- **Claims refused in recovery mode** for a fleet restore (E §4.1, §5.1 step 4, P §5.6, P10). The import path is under-specified (FB7-12).
- **Extended lock order** (E §3.4 l.502). I traced claim, hold, cancel, answer, expiry, park, settlement, hydration, job commit and the terminal transaction and found no cycle. One pair outside the stated start rule can deadlock (FB7-14).
- **Hold clears at the last purge batch**, with `VACUUM` and `REINDEX` after it in the window-exempt `purge` slot. P §2.5, P §6.2, M MEM-2.4, MEM-9.5 and MEM-11.4 agree. FB6-05 is closed.
- **Run writes are `external`.** No remaining path lets a Harness-supplied value set a trust stamp (T §1.2, §1.4, M MEM-8.1 derivation paragraph). FB6-13 is closed; only stale sentences remain (FB7-17).
- **`ao inspect`** (O §6.8). One audited API, audit before content, terminal-safe output; no browser, cookie or login text is left in O or R.
- **Import of the same agent only.** P §5.7, P26, roadmap M0.5 item 6 and ADR-0018 agree.
- **No dangling use** of the document store, `declared_trust`, `part_trust`, correlated coalescing, Session partitioning, the attempts purge, `volume.delete` or the late-response path.
- **Arithmetic** re-computed and reproduced: P §0.4 growth and the 4.3 TB data volume, M MEM-11.2 sizes, O §1.12 ($0.348 worst case, $0.0105 mean call), E §4.8 drain rate, R §13 row counts.
- **External facts read today:**
  - The [pg_textsearch README](https://github.com/timescale/pg_textsearch) confirms PostgreSQL 17 to 19, the preload requirement, post-filter batch growth, compaction rewriting segments at least 50% dead, mutating functions needing index ownership, and partial indexes needing explicit naming.
  - [PostgreSQL 18 control data functions](https://www.postgresql.org/docs/18/functions-info.html#FUNCTIONS-INFO-CONTROLDATA): `pg_control_checkpoint()` returns `timeline_id`, and the page states no privilege restriction on it.
  - The PostgreSQL 19 release banner (19 November 2026) is on postgresql.org.

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB7-01 | **Major** | Erasure, delta hits | Delta hits are "revoked (tombstoned, hidden from every read)" and purged after a post-hold confirmation; the hold "does not wait" (M MEM-9.7 steps 3–5, l.750–752; P §6.2 steps 4–6; Glossary "Erasure hold"); gate S7 (M l.106) | Tombstones key only Session ranges and entities (M MEM-9.2, l.655). A delta hit in a queued Work-item payload, a Result or a blob has no revoked state. Queued items stay queued through a hold (E l.432) and intake stays open (M l.749). The hold clears, the agent claims the queued item that is a known hit, and the Run writes the subject into new entries and a Result after the last pass. Detail in §4 | Define "revoked" for every scan-class row of P §6.1: unclaimable payload, withheld Result with paused deliveries, 410 artefact. State when a delta-joined agent's hold ends. Or take FB7-S01 |
| FB7-02 | Minor | Erasure, ordering | "Access to erased data is revoked at once" (P §6.5, l.758). The confirmed first-scan hits "go through the cascade" only in step 4/5, after the delta passes (M l.751, P l.739) | During the hold and every delta pass, a held agent's confirmed Results are still served by `GET`, by list and by retrying deliveries; only recovery mode stops deliveries (P l.633). The orchestrator forwards one to agent D after D's last pass. The text calls that "new content" (M l.750), but the platform itself served it during the hold | Run the revoke phase of the confirmed set (M MEM-9.5 phase 1; erased Result form) in the hold transaction, before the first delta pass |
| FB7-03 | Minor | Erasure, cancel reasons | `erasure_hold` means the Run "read nothing erased, so retrying it is safe" (E §3.4 l.500, R §3.6) | The reason is fixed when the hold cancels the Run. The delta pass runs afterwards and may find that this Run's own entries or payload, written since the cutoff, are hits. Its Result already says `erasure_hold`, and R6 forbids amending it. The router resubmits its stored Trigger under a new ID and re-introduces the subject | Tell orchestrators to retry an `erasure_hold` item only after `ao.erasure.completed`, and only if its `result_id` is not listed. Or take FB7-S07 |
| FB7-04 | Minor | Erasure, Result | `effects_unknown: true` when a journal row is `started` or an `egress_log` row is `forwarded` (E §3.4 l.500, R §3.2) | Registration has already turned `started` into `unknown` on `recovering`, `resumable` and `blocked(unknown_effect)` items (E §3.3). The hold cancels such an item and the Result carries no flag, on exactly the items blocked for an unknown effect. The orchestrator retries and posts twice | Set the flag for journal rows in `started` or unresolved `unknown`, and `egress_log` rows in `forwarded` or `unknown`. Apply it to `operator_abandoned` too |
| FB7-05 | Minor | Erasure, blast radius | "An agent with a delta hit joins the affected set: it is held, its Runs are cancelled" (M l.750, P l.738) | One unreviewed token match on an otherwise clean agent cancels every running, parked and blocked Run there, including approvals parked for days. M MEM-9.2 itself says token hits give false positives on common names. FB6-01 removed unreviewed purging, not unreviewed cancellation | Run a delta preview just before the hold and show which agents would join in the step-1 review. Or take FB7-S01 |
| FB7-06 | Minor | Erasure, concurrency | `agent_state.erasure_hold bool` (E §3.1 l.361); "the hold clears when the last purge batch commits" | Two subject erasures overlap on agent A. Erasure 1's last purge batch clears the flag while erasure 2 is mid-delta, so claims resume under erasure 2's hold. `scope_key` "is the erasure scope" (E l.611) does not say whether erasures serialise | Allow one active erasure per platform and queue the rest (simplest). Otherwise make the hold a set of `erasure_id`s |
| FB7-07 | Minor | Erasure, ledger | An admin "may cancel an erasure during step 1" (M l.755). Replay "reopens an unfinalised request as a pending erasure" (P §5.4) | A cancelled erasure leaves a request E-record and no finalisation. Every later restore and import reopens it and asks the operator to re-enter selectors they may no longer have | Write a finalisation record with status `cancelled`; replay skips it |
| FB7-08 | Minor | Erasure, cutoff | The delta covers "content written since the cutoff" (M MEM-9.4, MEM-9.7; P §6.2 step 1) | Row times default to `now()`, the transaction start (M l.264). A transaction that starts just before the cutoff and commits after the scan cursor passed is in neither pass. In-place stores (Objective checklists, `human_requests`) have no stated "written since" rule | Define the delta per store by a commit-ordered sequence, or subtract the maximum transaction duration from the cutoff. State the rule for stores updated in place |
| FB7-09 | Minor | Erasure, areas | Area copies are reset on every agent after the last delta pass, each "when its slot is not `Bound`" (M l.750, E §2.7) | On a non-held agent a Run bound at that moment keeps reading the stale copy for up to `max_minutes` and writes what it reads into its Session. No pass follows. A parked Run's stash on a non-held agent is an unscanned tar that is imported later; FB6 flagged stash scanning as unstated and it still is | Run one last delta pass per agent after its area tasks are acknowledged. State whether the scan reads stash tars; if not, treat the agent as affected |
| FB7-10 | Minor | Erasure, hold length | "The hold has no human step and alerts after 15 minutes" (Glossary, P §2.7) | The hold now spans at least two platform-wide delta scans over everything written during a review of days, on 20 agents. The scan is "a heavy job" (M l.697) with no slot kind in P §2.5. If it shares `purge` (capacity 2), agents queue and the alert fires on every erasure | Name the scan's slot and exempt it from windows. Size the alert from the search spike. FB7-S01 moves the delta out of the hold |
| FB7-11 | Minor | Atomicity across databases | "In the same transaction" at three places that span `ao_control` and an agent database | (a) Task acknowledgement and `slot_areas` identity (E l.345). A crash between the two commits leaves the task done and the old identity recorded; the next bind reports `identity_mismatch` and blocks an item. (b) The hold's cancel and its `scratch.wipe` task (E l.498). A lost task leaves live scratch and nothing gating `done`. (c) An always-allow answer and the new egress-config version (T l.527; I infer the config's home is `ao_control` from P l.168). FB6 §5 listed (a); it is unchanged | Take FB7-S03 for (a) and (b). For (c), state the write order and make the answer retry idempotent |
| FB7-12 | Minor | Recovery mode, import | The claim refuses while `agent_state.mode = 'recovery'` (E §4.1). Fleet restore sets both flags (P l.581); import step 7 names only registry `state='recovery'` (P l.664) | The dump was taken from a live agent, so its `agent_state.mode` is `normal`. Following step 7 literally, the Harness claims the bundle's queued items before `ao recovery open`. P26 checks "ends in recovery mode", not claim refusal. `ao recovery open` must clear two flags in two databases with no stated order | Take FB7-S05. At least set `agent_state.mode` in import step 3 and add claim refusal to P26 |
| FB7-13 | Minor | Runner fencing | "A second Harness… the runner refuses its lower incarnation" (E §5.7 l.729, I1). A different generation "resets the controller state" (E l.144) | Tokens are opaque and unordered, so any `hello` whose generation differs wins. A lingering pre-restore Harness reconnects with its cached `(100, G1)` after the new one sent `(11, G2)`. The runner resets to G1, closes the legitimate controller and sweeps its tools. The data layer still fences the stale process, so this is availability only | Keep a list of retired generations in `/ctl` and refuse a `hello` that carries one. A restore never makes an old token current again |
| FB7-14 | Minor | Locking | The global order takes `work_items` rows in ascending ID, and "the claim, registration, the hold and the terminal transaction all start at `agent_state`" (E l.502) | Registration's bulk `UPDATE work_items … WHERE` (E l.454) locks rows in scan order. A purge batch outside a hold (delta confirmation, redaction, `--session`) locks every non-terminal row ascending and does not start at `agent_state` (M l.685). A Harness restart during such a batch can deadlock; Postgres aborts one side | Purge batches take `agent_state` in share mode first. Registration locks its rows with `ORDER BY id FOR UPDATE` before the update. Add the pair to the E §8 races |
| FB7-15 | Minor | Erasure fence | The fence marks Runs "that wrote a Session entry citing a revoked item" (M MEM-9.3). Extension reads are "staged" until the `tool_result` is accepted (M l.299). Masking uses the recorded span because the service "rendered the result" (M l.729) | A redaction revokes a blob after an Extension tool read it and before its `tool_result` is accepted. The Run is not fenced and the entry is then stored with the erased content. For Extension reads the service rendered nothing, so no span exists to mask | The fence also consults staged IDs, and accepting a `tool_result` re-checks staged IDs under `memory_epoch`. With no span, redact the whole entry |
| FB7-16 | Minor | Import during an erasure | Import "reopens" an unfinalised request as "a new erasure job per agent" (P §5.4, §5.7 step 8) | On a per-agent import `ao_control` is live, not rewound. If an erasure is in flight, the live `erasure_jobs` row holds agent A's scan state against a database that was just replaced, and replay opens a second job under the same `erasure_id` | Refuse `ao import` while an erasure is unfinalised, or restart that agent's child job from the scan |
| FB7-17 | Minor | Dangling: per-Run Exposure | "The Harness supplies no trust value that the platform uses" (T §1.2, T-I1) | Live text still says otherwise. See §5 for the list (P l.408 and l.410, R l.206, M l.588 and l.738, T l.849, `src/ao_harness/security/__init__.py:1`). An implementer following M l.588 lets the Harness stamp tool results | Delete or reword each |
| FB7-18 | Minor | Trigger rendering | A `text` part is "rendered in a delimited data block" (R l.188). Blocks "may contain instructions, which must not be followed" (T l.869). Instruction channels are the system prompt, operator messages and approved Objectives only (T l.883) | Every factory Trigger is `external`, so the `task` part of R §2.1 is, by these rules, data the model is told not to follow. Nothing says how a Work item's request reaches the model as a request | State the rendering: a designated request part shown as "the request for this Work item, from an external source", distinct from quoted data. Name it in T §7.4 with its limits |
| FB7-19 | Minor | Approval metric | `effect_uncovered` is "avoidable" (T §8.1); the gate is "≤ 5 avoidable approvals per agent-day" (T l.953). A push to `main` is "approval, rule 5" (T l.607). Architecture counts "protected refs" as mandatory (A l.101) | A protected-ref push carries reason `effect_uncovered`, so it counts as avoidable, though no operator will always-allow it. The injection trace is 3% of 200 Runs: if those park, that is 6 a day and the gate fails by construction | Give uncovered asks outside every declared routine shape their own reason code and count them as mandatory |
| FB7-20 | Minor | Capacity | Broker limits of 2 GiB downloaded per Run and 20 GiB per agent per day (T l.780). Areas of 10 to 20 GiB filled by "whichever Run first needs" them (E §2.1; A example) | A clone above 2 GiB cannot finish inside one Run and `git clone` does not resume. After any subject erasure, every slot of every agent re-clones at once, against the daily cap | Reconcile the proposals in the M0.5 capacity model. Exempt or raise the cap for area population, or seed areas by an operator task |
| FB7-21 | Minor | Schedule guard | `failed_runs_pause_after` counts failed Outcomes "whatever the cause" (O l.303) | `erasure_hold` (documented as retry-safe), operator cancels, queue-TTL expiries and provider 429 exhaustion all count. A short provider outage suspends every frequent schedule on every agent, each needing a manual `ao schedule resume`. `turns_without_tools` (A l.147) is defined nowhere, and O §8.2 omits `no_progress` | Count only reasons attributable to the Run. Define or delete `turns_without_tools` |
| FB7-22 | Minor | `ao inspect`, erasure | `request_manifest` is "references… plus the parameters" (O l.899). `attempt_payloads` is classed content-free (P §6.1) | The situation block changes on every call and contains checklist text. No spec says where it is stored. Inline in the manifest, the content-free class is wrong and erasure misses it. Not stored, the re-hash can never match and "exactly what was sent" fails | Store it as a blob or Session entry referenced by the manifest, and say so in O §6.8 and M MEM-3 |
| FB7-23 | Minor | Erasure boundary | "A task is done only on acknowledgement" (P §1.8). Erasure is `done` after all acknowledgements | The acknowledgement and the new identity are reported by the Harness, which T §0.3 treats as untrusted (A2). A buggy Harness is caught at the next bind. A compromised one can acknowledge without resetting and report `done` | State this in P §6.5 as a boundary of the guarantee |
| FB7-24 | Minor | Control-plane personal data | Personal data is "limited to `display_name` and `contact`… and `source`" (P §4.2, l.452) | O §3.6a (l.479–485) defines the same tables differently, with `idp_subject`, outside the inventory. Denials are written into the Session as "denied by `<approver>`" (E l.784, R l.984), so an operator's name reaches the model provider and survives pseudonymisation unless the scan matches it | Keep one schema, in P §4.2. Write "denied by an operator" in the entry and keep the principal ID in audit |
| FB7-25 | Minor | Consistency (M0.5 exit criterion 1) | "The ADRs, GLOSSARY… agree with the six specs" (roadmap l.23) | Thirteen contradictions listed in earlier rounds are still in the text (§5, first table), and round-6 removals left eight more (§5, second table) | Apply both tables as one pass with a single owner |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB7-S01 | Medium (visible) | The delta pass under the hold: agents joining on unreviewed hits, the revoked-but-unconfirmed state and the post-hold confirmation. Replace with a loop of scan with no hold, review, hold the agents with confirmed hits, revoke and purge, release, until a scan finds nothing. Later passes scan only content since the previous cutoff | R29 at `done`. "Replay never deletes what an operator did not confirm" becomes literally true. The operator still acts twice, as now. Removes FB7-01 and FB7-05, and most of FB7-03 and FB7-10 | Content written after a scan stays readable until the next review, so a busy factory may need a third pass | Medium |
| FB7-S02 | Medium (visible wire) | Uncorrelated external Triggers in v1: `dedup_key` and its 24 h window, `coalesce.window`, `coalesced`, `trigger.count`, the `delivery` field with `steer`, `follow` and the `merged` state, and the dedup exemptions behind parked heads (E §6.5). Make `correlation_id` required; revisit steering with keyed threads in M8 | One Result per logical operation. O1 already requires an ID from the orchestrator, and `ao run` always sets one | A fire-and-forget script must mint an ID. No steering before M8 | Low to medium; the fields are additive |
| FB7-S03 | Low | `slot_tasks` in `ao_control`. Move it to the agent database beside `slot_areas`; keep only the volume inventory in `ao_control` | P27 and S16. Task creation and acknowledgement become one transaction (FB7-11 a, b) | The platform-wide task list becomes a fan-out over 20 databases | Low |
| FB7-S04 | Low | The run directory in `ao_control` (O l.905, l.930; not in P §0.3). `ao inspect` takes `--agent` or fans out, as `ao inbox` does | Audited, scoped inspection | One more flag when pasting a Run ID | Low |
| FB7-S05 | Low | Three recovery flags: `agents.state='recovery'`, `agent_state.mode` and the Harness `startup_complete`. Keep `agent_state.mode` as the authority | P §5.6. Closes FB7-12 | None found | Low |
| FB7-S06 | Low | `trust_ceiling` beside `trust_ingress`, and the per-credential ceiling field. They are always equal, and the value is a function of the credential kind | R9, T-I6 | A future credential kind with its own ceiling needs the field back | Low |
| FB7-S07 | Low (visible wire) | The `erased_input` and `erasure_hold` split. One reason, `effects_unknown`, and the rule in FB7-03 | An orchestrator still knows when a retry is safe, from the completion event | One more step in the router | Low |
| FB7-S08 | Low | Settings with no effect or no definition: `egress.always_allow_forbidden` (emptying it changes nothing while `destructive: always` holds, T §2.3); `forbid_self_approval` (R l.777); `source_cidrs` (R l.810, defined nowhere); `runtime.sessions`, `blobs` and `queues`, each with one legal value (P l.520); `default_write_scope` in `grants.yaml` duplicating `memory.write_scope` | Unchanged behaviour | None | Low |
| FB7-S09 | Low | "New credentials" on import of a live agent (P l.664). The registry, service credentials, grants and networks are already in `ao_control` | P §5.7. The orchestrator keeps its credential | A retired agent still needs fresh ones | Low |

## 4. Detail: Major finding

There is no Simplify-High item.

### FB7-01: a delta hit outside Memory has no revoked state, and the hold ends before anyone confirms it

**Verified in the text:**

- Delta hits are "revoked under the hold (tombstoned, hidden from every read) and not purged"; "the hold does not wait for this confirmation" (M l.750–752; P l.738–740).
- The scan covers every store in the P §6.1 inventory, including `work_items` payloads (l.714), `results`, `human_requests.view`, the idempotency store and blobs.
- `memory_tombstones` can express a Session-entry range or an entity (M l.655). Hydration and the retrieval channels read it. Nothing defines a tombstone, or any hidden state, for a queued payload, a Result or an artefact.
- A queued item ends only when its payload "is erased"; "other queued items stay queued through a hold" (E l.432). The claim transaction checks the incarnation, the hold, recovery mode, `not_before` and probation, and nothing about the payload (E §4.1).
- Intake on a held agent "keeps accepting" (M l.749). Deliveries stop only in recovery mode (P l.633).
- An agent that joins through a delta hit has no confirmed step-1 items, so "its last purge batch" does not exist. P15 nevertheless says its hold clears there.

**Trace.** This is P15's own scenario with one timing change.

1. First scan at 10:00 Monday. A has hits; C has none. Review ends Tuesday.
2. A is held. During the hold n8n retries the delivery of one of A's older Results and forwards its `summary` to C as a Trigger. C has all four slots busy, so the item is queued.
3. The delta pass finds the hit in C's `work_items` payload. C joins the set, its Runs are cancelled, and the hit is "revoked".
4. A further pass adds no agent. C has nothing to purge, so its hold clears.
5. C claims the queued item. The model reads the subject text and writes it into Session entries, a Run note and a Result, which n8n forwards on.
6. On Wednesday the operator confirms the delta hit. The payload is erased. The cascade edges (M MEM-9.5) do not run from a payload to the entries a Run derived from it.
7. Finalisation. The erasure reports `done` with the subject in C's Session and Result, written after the cutoff and after the last pass.

**Why the stated residual does not cover it.** "Content the orchestrator submits after the last pass is new content" (M l.750). Here the content was submitted before the last pass, found by it, and then processed by the platform itself.

**The same gap for a Result.** If C had already run the item, its Result is the delta hit. A Result has two wire forms, full and erased (R §3.2):

- Serving the full form during the confirmation hands the subject to the orchestrator again.
- Serving the erased form sends `ao.result.erased`, on which receivers delete their copies, so a rejected hit cannot be undone. That was FB6-01's objection.

**Severity.** Major under this round's rule, as a broken stated guarantee: R29, gate S7, and "hidden from every read". P15 cannot be implemented without inventing semantics for the non-Memory rows. Confidence is high on the gap and moderate on the rating. The repair is small in design terms, but it touches the claim path and every read path of the scan-class stores.

**Fix, either of:**

- **Define the state.** For each scan-class row in P §6.1, say what revoked means:
  - a payload makes its item unclaimable; on confirmation it fails `erased_input`, on rejection it becomes claimable;
  - a Result is served as pending-withheld and its deliveries pause;
  - an artefact reads 410;
  - a request view is masked.
  
  Also say that a delta-joined agent's hold clears once its hits are revoked, lifting a rejected hit restores `lifecycle` and re-embeds, and an alert fires while a delta confirmation is outstanding.
- **Remove the state** (FB7-S01). No delta runs under the hold. Each pass is reviewed before anything is revoked.

I recommend the second. Five of last round's seven Majors and this round's one are in this procedure, and the second option deletes the part they attack.

## 5. Internal contradictions

**Listed in earlier rounds and still present:**

| Locations | Contradiction |
|---|---|
| G l.120, A l.101; T §3.9, R §8.2 | "An approver can add an effect shape" with always allow; always allow needs `admin` |
| Roadmap l.31; T §0.3 | Adversaries "A1 to A6"; the table ends at A5 |
| T l.933 | `ao_operator_reviews_total{kind}` survives the removal of operator-review requests |
| R l.899, G, A; R §8.5, §12 | `always_allow` in prose, `allow_always` on the wire. R l.899 offers `always_allow` for skill and Objective approvals and says in the same sentence that it is not offered |
| O l.498; R §8.3 | "Separate credentials for intake and for result retrieval"; the example credential holds both rights |
| O l.485; P §3.1 | `service_credentials.agent_scope text[]`; a service credential is bound to exactly one agent |
| P l.459; R §8.1, §17 | "Operator authentication is pluggable (an identity-provider JWT…)"; SSO is Later |
| R l.89, C26; C28a (l.1277) | `grants.yaml` validation is M3; C28a (M2) relies on rule V2 |
| T §2.4 | The closed read header set is defined; nothing says a `GET` or `HEAD` body is dropped |
| P l.222; E §3.4 | Erasure is `done` when every inventory volume is "covered by" a task; `scratch.wipe` exists only for slots a cancelled Run held, so other scratch volumes are never covered |
| E l.345; P §1.8 | Acknowledgement and identity "in the same transaction"; two databases (FB7-11) |
| M l.784, TD-17; E §3.3, TD-13 | Jobs "expire at the lease"; there is no wall-clock lease (fable-critique-4) |
| O l.467; P l.468, §5.4, O §7 | Revocation commits, then ledgers "before it returns"; the ledger is written first |

**Left by round-6 and earlier removals:**

| Locations | Contradiction |
|---|---|
| R l.574, C25 (l.1274); P §5.10, P25, ADR-0019 | The generation is minted "by the Postgres major-upgrade procedure"; an upgrade mints nothing |
| P l.408 | Runtime-submitted work is "capped at the trust of the Run it originates from"; no Run has a trust |
| P l.410, R l.206; M MEM-7.1 | "Memory takes `trust_ceiling`" and "caps Fact trust at it"; the MEM-7.1 envelope has no such field and Fact trust is fixed |
| M l.588; T §1.2 | Tool-result trust stamped "by the Harness… under the operator-configured per-tool result trust"; the data service stamps `external` |
| M l.738 | Rebuilt items start "with the trust derived from their sources"; trust is not derived |
| T l.849 | memory.md "isolates this in `visibility_policy(provenance, reader_run)`"; memory.md has no such function |
| R l.34, l.984 | The boundary rules include "the minimum"; a comment enters "at the trust cap". Both are from the dropped model |
| `src/ao_harness/security/__init__.py:1` | The module docstring lists "Exposure" |
| R l.1033; E §6.4 | A question exit "refused when no one can be asked"; no such row exists since addressees went |
| T l.352; R §2.2, §17 | A Trigger may name `{id, url}` under a `url_prefix`; a Trigger never supplies a URL and `url_prefix` is Later |
| R §0.2 row 7, §8.2, O §3.6a item 4 | Always allow is "a direct call"; with the Relay gone there is no indirect one |

**New this round:**

| Locations | Contradiction |
|---|---|
| P l.585; E l.714 | Restore blocks items "running, resumable, parked or blocked"; execution adds `recovering`. Neither names `cancelling` or says whether Harness maintenance items are blocked |
| R l.474; P l.748 | `erasure.completed` lists `{agent, result_id, artefact_ids[]}`; the payload is `{event, erasure_id, at, agents_reached[], status}` |
| T l.632, l.969; P l.375 | `GET /v1/broker/config`; `GET /v1/egress-config` |
| E l.641; l.642 | The Harness sends the generation "in every `hello`"; step 2 shows `hello{incarnation_id}` |
| E §0 build order; E l.144 | M1 carries every field so that "later milestones add… not new fields"; `cursor_generation` in `hello` is not listed for M1 |
| M MEM-9.7 step 1; P §6.2 step 2 | The operator reviews "the hits of all agents in one review"; "per agent" |
| O §3.6a; P §4.2 | `operator_principals`, `principal_grants`; `principals`, `principal_roles` (FB7-24) |
| TD M-2; T §1.4, G | `ao memory` has `list`, `show`, `edit`, `promote`, `forget`; operator trust comes from `ao memory add` |
| data-store-requirements l.64, l.169 | An answer "queues the resuming Work item"; R24 asks for conformance tests "against every storage backend". There is no new Work item and one backend |
| examples/README l.9; TD M-7, ADR-0019 | The factory example ships "with a Kestra variant"; Kestra is documented and untested |

## 6. What could not be verified

- **Nothing was executed.** The repository holds documents and empty packages.
- **Scan match semantics.** "Normalised exact and token match" is still undefined, so I cannot estimate the false-positive rate behind FB7-05.
- **Hold duration (FB7-10)** depends on scan throughput over blobs and Session text, which is the M0.5 search and capacity work.
- **The deadlock in FB7-14** needs the E §8 race tests on real Postgres, with registration and a purge batch in their final statement order.
- **Where the egress configuration lives (FB7-11 c)** is inferred from P §1.4 step 8; no schema states the database.
- **`pg_control_checkpoint()` privileges.** The documentation page states no restriction; I did not check the default ACL in the PostgreSQL source.
- **Not re-checked this round:**
  - Docker gateway mode `isolated` (verified in round 6), the Compose secrets-directory behaviour (P24) and Docker Desktop.
  - Anthropic and OpenAI pricing, tokenizer and SDK claims.
  - pgvector 1.0 defaults.
  - n8n and Kestra behaviour, and CloudNativePG image-volume extensions.
  - git's `receive-pack` probe.
  - The PGDG packaging date of `pg_textsearch`.
- **Skipped on purpose:** `docs/vision.md` and the research files other than `data-store-requirements.md`; they are not in the authoritative list.