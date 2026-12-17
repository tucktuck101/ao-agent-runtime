# Round 6 review (Fable): FB6

## 1. Verdict

**Not closed: 0 Critical, 2 Major, 18 Minor, 0 Simplify-High (4 Simplify-Medium, 8 Simplify-Low).**

Both Majors are in the round-5 erasure rewrite, at the delta rescan: it deletes hits nobody reviewed, and it never runs on agents that had no hit in the first scan. The other round-5 mechanisms hold. Their faults are edge contradictions and dependencies left by removals.

Checked and correct:

- **Import with `--no-owner --no-acl`** (P §5.7). The three-pass order, the `-L` omissions and the explicit grants are coherent. I checked the PostgreSQL source: `CREATE EXTENSION IF NOT EXISTS` returns on the existence test before any privilege check, so the pre-data pass works as a non-superuser when `ao_admin` created the extensions.
- **E-record lifecycle** (P §5.4). Request and finalisation records close FB5-01 and CX5-01 for erasures in flight at export time.
- **Opaque cursor generation** (P §0.3, R §4.3, §4.6). I traced double restores, an import, and a restore that rewinds past an erasure. The equality rule and the per-`result_id` highest-`result_seq` record give the right answer in each.
- **`read_paths` and the closed read header set** (T §2.4, §5.4, T27) close FB5-03 and CX5-05. Typed placeholder substitution (T §3.10) closes FB5-19.
- **Lock order** `agent_state` → `work_items` → `memory_epoch` → `result_seq` is deadlock-free for the transactions it names (claim, registration, hold, terminal, hydration, job commit). It omits one table (FB6-12).
- **Recovery fixes**: reaper self-exclusion (E §1.6), approved-but-unstarted calls (E §3.3, §5.4), and one open attempt per scope (O §1.5).
- **Arithmetic**: the $0.348 worst case (O §1.12), about 14 mandatory approvals a day (T §8.1), the workspace cap (E §2.6), Memory sizes (MEM-11.2) and the connection table (P §2.1) all reproduce.
- **Residue**: the roadmap's retired-term list finds no live use of `run_reads`, `exposure_marks`, `area_writes`, `dataset_epoch`, `ledger_seq`, signed links, scratch retention or `gate_below`.
- **External facts verified today**:
  - `pg_textsearch` README: PostgreSQL 17 to 19, preload required, post-filter batch growth, compaction rewrites segments at least 50% dead, mutating functions need index ownership.
  - Docker Engine 28 release notes: gateway mode `isolated` is accepted on an `internal` network, which then "does not have an address on the Docker host". T §11 had this tagged as not re-read.

Abbreviations: E execution.md, T trust-and-egress.md, P data-platform.md, M memory.md, O operations.md, R orchestration-and-operators.md. Line numbers are raw file lines. Failure traces are **[INFERENCE]** from the text; nothing is executable.

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB6-01 | **Major** | Erasure, delta rescan | Delta hits "go through the cascade without a second review" (M MEM-9.7 step 3, l.764; P §6.2 step 4). Against: the scan "deletes only the confirmed ones" (M MEM-9.4, l.711); "replay never deletes what an operator did not confirm" (P §5.4, l.580) | Review takes two days. A token of the confirmed alias set matches an unrelated Trigger written in that window. Under the hold it is purged: Session entries redacted, the Result erased, and an `ao.result.erased` tombstone tells the orchestrator to delete its copy too. No person saw the hit | Revoke delta hits under the hold (tombstone, hidden) but purge them only after a post-hold confirmation; a rejection lifts the tombstone. State whether finalisation keys include delta hits |
| FB6-02 | **Major** | Erasure, cross-agent reach | "Complete inside the platform… across every agent" (P §6, R29); gate S7 (M l.108). The delta rescan runs "under the hold", so only on agents affected at the first scan (M MEM-9.4, MEM-9.7; P §6.2 steps 3–4; P15) | `reviewer` is scanned Monday 10:05 with no hits. At 10:20 n8n forwards a `coder` Result naming the subject. The operator confirms on Tuesday. `coder` is purged; `reviewer` is never rescanned and the erasure reports `done` | After the affected agents are held, run the delta pass on every agent. An agent with a delta hit joins the affected set. Extend P15 and S7 to the unaffected agent C |
| FB6-03 | Minor | Recovery mode | "Left only by an operator act"; "Run claims: None" (P §5.6). Against: Harness start-up step 4 sets `agent_state.mode = 'normal'` (E §5.1, l.636), and the claim transaction checks only the incarnation and `erasure_hold` (E §4.1, l.551) | Round 5 left `queued` items queued through a restore, so the claim-time check is now load-bearing. After a restore each Harness re-registers, runs step 4 and claims queued items before `ao recovery open` | Make the claim refuse while `mode = 'recovery'`. Rename the start-up flag; only `ao recovery open` clears recovery |
| FB6-04 | Minor | Slot tasks | "A task for a `Held` slot waits for its Run to end" (E §2.7, l.345; S16). Against: `scratch.wipe` makes "a `Held` slot… `idle`" (E §1.4 l.151, §1.5 l.170, S11) | After a restore the slots are `Held` for items now `blocked(restore_review)`. `ao recovery open` needs every task acknowledged (P §5.6, l.618), yet the tasks wait for Runs that end only if abandoned. `release` and `leave` become impossible | Tasks created by restore, import and erasure run on any slot that is not `Bound`. Restore clears `slot_id` on the items it blocks. Reconcile S11 with S16 |
| FB6-05 | Minor | Erasure hold length | "A short hold" (P §0.1, M MEM-0). The hold spans purge, `VACUUM`, BM25 `REINDEX` and every `area.reset` acknowledgement (M MEM-9.7 step 4, l.765) | `REINDEX` of a year of `chunks_bm25` waits on a heavy slot. P §2.5 (l.317) puts it in `index_build` (capacity 1, quiet-hours window by default, l.324); M MEM-2.4 and MEM-11.4 put it in `purge` (capacity 2). Twenty affected agents queue, so the 15-minute alert fires routinely | Clear the hold when the last purge batch commits. Run `VACUUM` and `REINDEX` afterwards, still gating `done`. Slot gating already covers areas. Name one slot and exempt it from windows |
| FB6-06 | Minor | Import, whole-ledger replay | Import replays "every E and S record", retirements included (P §5.7 step 8, §5.9 l.658); import may reuse "the same name after the old database was retired" (step 1); P26 covers "a new name from a bundle of another platform" | (a) Re-importing a retired agent replays its own retirement. (b) With `--as agent_A2` nothing maps ledger records for A to A2. (c) Another platform's ledger and HMAC key are absent, so its later erasures are not applied. (d) A reopened request has only HMAC tokens, not the alias text the scan matches | Apply replay in sequence order, latest state per key, and write an import S-record that supersedes retirement. Carry the source agent ID in the bundle. Refuse cross-platform bundles or take FB6-S02. Say the reopened scan matches by HMAC token |
| FB6-07 | Minor | Erasure replay, stashes | "Erasures are re-applied after a restore" (P §5.9, §6.5). The hold deletes stashes (E §3.4), but replay applies content keys only | A restored parked Run's stash blob comes back from the blob copy, pinned "until the Run is terminal" (E §6.8). It is an unscanned tar that may hold subject files; replay never touches it. A stash of a finished Run also waits for blob GC (E §2.5) | Restore and import delete every stash blob; E §5.5 already says unblocking starts a fresh scratch. Delete a stash when it is unpinned, not at GC |
| FB6-08 | Minor | Read recording | Every governed read is written into `origin.items` "by the data service in the serving transaction, never by the Harness" (M MEM-3 l.301, MEM-8.1) | This works for `recall`, where the service writes the whole `tool_result`. An Extension tool reading `GET /v1/docs/…` or a blob has no `tool_result` yet, and I8 forbids a separate entry. The read is unrecorded, so a later redaction misses the copy | Document, blob and Session-entry reads take `(run_id, epoch, tool_use_id)`. The service stages the IDs and stamps them when it accepts that call's `tool_result`. State where checklist reads in the situation block are recorded |
| FB6-09 | Minor | Cascade | The purge redacts "the Session entries that cite a deleted item… exactly as a redaction" (M MEM-9.5, l.743), which replaces the whole entry (MEM-9.1) | A pinned operator Fact names the subject. It is cited by the briefing entry of every Run since it was pinned, about 45,000 entries after 90 days at 500 Runs a day. Each is redacted whole, though each lists up to 50 items | Mask only the erased item's span inside a read-result entry; the service rendered it and knows the boundaries |
| FB6-10 | Minor | Erasure fence | S6: no Run served an erased item completes a write (M l.107). The fence is set only in the revoke transaction (M MEM-9.3 l.705, MEM-9.5) | On a redaction or `--session` erasure, the purge reaches second-order items (a Fact drawn from a recall result that cited the revoked Fact). A live Run served that item is never fenced | Apply the fence step in each purge batch, or compute the closure at revoke |
| FB6-11 | Minor | Hold, Result semantics | Every correlated item of an affected agent ends `failed` / `erased_input` (E §3.4, R §3.1) | (a) A `queued` item whose payload is erased has no defined fate. (b) A Run cancelled mid-`slack_post` gets a plain `failed`; the orchestrator retries and posts twice. (c) `erased_input` also marks Runs that never saw the subject. (d) Uncorrelated items have no erasure cancel reason | Fail queued items with an erased payload. Add `erasure_hold` (retry-safe) beside `erased_input`. Flag unknown effects on the Result |
| FB6-12 | Minor | Locking | "One global lock order" (E §3.4, l.497) | `human_requests` is not in it. Answer and expiry lock the request row, then the Work item (E §6.3, R §9.4). Cancel and the hold lock them in reverse. They deadlock; Postgres aborts one after a second | Answer and expiry lock the `work_items` row first. Add `human_requests`, `session_locks` and `budget_scopes` to the order and to the E §8 races |
| FB6-13 | Minor | Memory trust | T-I1 (T l.174); "a Run with `exposed` level writes `external` Facts" (T §7.4, l.891). Against: `trust(item) = min(sources, ceiling)` via the Harness-reported `context_head_seq` (M MEM-8.1, l.612; T §1.2 l.129) | A compromised Harness under-reports the pointer on an operator-triggered Run that read a hostile file. The Fact is stamped `operator`, renders unquoted in later briefings and may supersede operator Facts | Clamp Run-written item trust by the Run's Exposure at write. The pointer then decides nothing (FB6-S01) |
| FB6-14 | Minor | Human requests, dangling | "Exactly two kinds" (Glossary). Against: the no-progress guard "raises a Human request" (architecture.md l.100, `budgets.no_progress` l.147), and `done_when: { human: true }` | A paused schedule has no Run and no `tool_use_id`, so neither kind fits. O §1 does not specify the guard. Nothing maps the human `done_when` check. T §3.10 item 5 (l.561) says a tool with no canonical operation cannot be approved, while R §9.1 approves Objective proposals and skill installs | Make the guard an operator alert with an `ao` resume command and give it an owning section. Map `done_when: human`. Limit T §3.10 item 5 to egress tools |
| FB6-15 | Minor | Operator notification | Exhausted deliveries and expiries alert "through the `events` callbacks" (R §4.4, §4.9 l.608, §9.6) | With direct delivery gone, the alert that n8n is down goes to n8n. An agent with no `events` callback opens approvals nobody is told about. V5 keys on static policy and misses the default case (rule 5 with empty `auto_effects`) | State that the rendered Prometheus rules are the primary operator path. Warn at deploy when an agent can raise approvals but has no `events` callback or approver. Alert on an open approval whose `opened` event is undelivered |
| FB6-16 | Minor | Viewer | "The browser session cookie is `HttpOnly`…" (O §6.8, l.896); "the viewer's browser-session limit" (O §3.6a, l.487) | No document says how a browser gets that cookie. `ao login` issues a CLI token. R §17 defers "a login and CSRF design" with the approval page, but the read-only viewer and the trace links need a login too | Give the viewer login an owner and a milestone, or take FB6-S03 |
| FB6-17 | Minor | `git_push` | `argv: ["git","push","{repository}",…]` (T §3.6, l.481); the park-time bundle is made "in the slot" (E §6.8, l.834) | The round-5 fix covers the resume push only. The tool has no working-directory argument and tools start in `/scratch/work`. An auto-allowed push and the `git bundle` cannot find a clone under `/areas/repos/main` | Add a `cwd` argument limited to an area or scratch path, inside `args_hash` and outside the canonical operation |
| FB6-18 | Minor | Residue of `user` removal | Exposure keeps "up to 8 source references" (T §1.4, l.156); a Result up to 6 plus `more` (R §3.2) | With two levels the level drops once and nothing is appended after it. The list holds at most one item, usually "area bound". The `viewer` right to "answer a `question` addressed to oneself" (R §8.2, l.803) is unreachable, since only `admin` runs `ao run` | Take FB6-S01 and FB6-S04, or cut the list to one source and drop the dead right |
| FB6-19 | Minor | Erasure inventory | The scan covers "Session entries, blobs, Memory items, documents, Results" (M MEM-9.4). P §6.1 and E §10.3 list different stores | `human_requests.view` copies tool arguments and is "immutable" (R §9.2), yet R §10 says redaction reaches it. It, `egress_log` paths and the idempotency store have no handler. The registry test covers Memory tables only (M MEM-9.5) | Keep one table-by-table inventory in P §6.1. Extend the conformance test to every table with a text or `jsonb` column. Let the view be redacted |
| FB6-20 | Minor | Ownership | The `runtime:` half of `grants.yaml` "is owned by data-platform.md" (R §8.3, l.811, l.816) | P defines no schema for it, nor for the "operator-owned mapping" that names subject scopes (M MEM-7.1). M3 validates a file whose runtime half nobody specifies | Add the schema to P §4, or move it to R §8.3 |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB6-S01 | Medium (visible) | Exposure as a per-Run variable: the level and sources, the lowering hooks in Memory hydration, broker completion and `bind`, the monotone guard, Result `trust.basis` and the exposure summary, source-derived trust for Run writes. Fixed rule: everything a Run writes is `external`; `operator` items come only from the operator surface | ADR-0016: labelling, quoting and sink gating, none of which reads Exposure. An orchestrated Run starts `external` and a Run that binds an area becomes `external` at bind. Closes FB6-13 and FB6-18 | An operator-started Run with no areas can no longer write `operator` Facts or forget one. Result `trust.level` becomes constant | Low to medium |
| FB6-S02 | Medium (visible) | `ao import --as` and bundles from another platform, with their P26 clause | R20: per-agent restore on the same platform under the same name. Closes FB6-06 (b) and (c) | No planned move between platforms and no rename | Medium |
| FB6-S03 | Medium (visible) | The HTML viewer page in v1: browser login, cookie session, CSP and hostile-content rendering. Keep `ao inspect` over the same audited API; spans carry an inspect reference | Round-2 decision 11: per-operator, audited access to exactly what was sent. Closes FB6-16 | No clickable link from a trace backend | Medium; it returns with the approval page |
| FB6-S04 | Medium (visible) | The document store (M8) to Later. No factory flow in R §7.4 uses it, and its read recording is not buildable as written (FB6-08) | The Software Factory use case; the Objective checklist keeps its own versioned JSON | `examples/custom-logic` has no structured state store | Medium |
| FB6-S05 | Low (visible) | The question addressee model: `addressee`, `when_no_addressee`, `max_open_per_addressee`. Any `approver` or `admin` answers | R8: an answer is data. The addressee is always an `admin` | No per-person cap; use a per-agent cap | Low |
| FB6-S06 | Low (visible wire) | `declared_trust` on Triggers and parts, and `part_trust[]`. The ceiling is the stamp | R9. A `service` credential is always `external`, and `ao run` has no flag for it | An admin cannot lower one part's trust | Low; an additive field |
| FB6-S07 | Low | Minting a cursor generation in `ao upgrade finish` (P §5.10) | Stale cursors are refused after a rewind. An upgrade rewinds nothing, and a later restore mints anyway | None found | Low |
| FB6-S08 | Low | The `volume.delete` task kind (its creator executes and acknowledges it). Move `slot_tasks` into the agent database | Erasure completeness through the volume inventory. The acknowledgement and the new identity then commit together | None | Low |
| FB6-S09 | Low | `settled_actual` and the late-response path (O §1.4). O §1.9 says a late response "never reaches anyone" | "Unknown spend stays charged" | None until reconciliation, which is Later | Low |
| FB6-S10 | Low | Delta-encoded request manifests in M1 (O §6.8). Full manifests cost roughly 16 MB a day per agent **[INFERENCE]** | The viewer's "exactly what was sent" | More bytes | Low |
| FB6-S11 | Low | The `tablespace-quota` profile and P11 in v1; its Kubernetes form is already Later | R30 through the service quota | No hard per-agent disk stop on Compose | Low |
| FB6-S12 | Low | `coalesce: same_correlation` and `max_coalesced`. This is FB5-S11, which has no recorded decision in the ledger | One Result per correlation ID | A different fingerprint is always `409` | Low |

## 4. Detail: Major findings

There is no Simplify-High item.

### FB6-01: the delta rescan deletes what nobody reviewed

**Verified in the text:**

- M MEM-9.7 step 3: delta hits that match the confirmed alias set go through the cascade "without a second review".
- M MEM-9.4 says the scan "lists hits for operator review, and deletes only the confirmed ones".
- M MEM-9.2 gives the reason for review: a token hit "does not drop the Fact automatically (common names would cause false positives)".
- The delta spans the whole review, which has no time bound.
- The cascade is irreversible in the live store. R §3.7 sends an `ao.result.erased` tombstone on which receivers delete their copies, so a false positive spreads to stores that backups cannot restore.

**Replay is inconsistent either way.** P §5.4 says the finalisation record carries "confirmed content keys" and that replay "never deletes what an operator did not confirm".

- If the keys leave out delta hits, a restore to a point between the first scan and finalisation brings back subject content the original erasure removed.
- If they include delta hits, the sentence is false.

**Mitigation that exists.** The operator confirms the alias set in step 1 and can prune a noisy alias. That lowers the rate; it does not remove unreviewed deletion of content written after the review.

**Confidence.** Moderate on Major. If the maintainer accepts alias-level confirmation as the unit of review, this becomes a Minor with a documented residual, and the replay sentence still needs fixing.

**Fix.** Keep the hold free of a human step:

1. Revoke delta hits under the hold. Access ends at once.
2. Clear the hold.
3. Show the delta hits for a short confirmation. Confirm purges; reject lifts the tombstone.
4. Report the erasure `complete` only after that confirmation.

### FB6-02: agents with no first-scan hit are never rescanned

**Verified in the text:**

- "Affected" is fixed at the first scan (P §6.2 step 2; M MEM-9.7 step 1).
- The second pass runs "under the hold" (M MEM-9.4), and the hold applies to affected agents only.
- P15 tests the delta on agent A only; C is asserted untouched.

**Why it matters.** P §6.1 itself says content crosses agents only through the orchestrator, with "no platform record" linking the copies. The factory's main flow is exactly that: a Result forwarded to the next agent within seconds. So the window for a copy to reach an unaffected agent is the whole review period.

**The stated defence does not hold.** M MEM-9.7 step 2 keeps intake open because "new Triggers are new content, not copies of scanned content". A forwarded Result is a copy of scanned content.

**The cut-off is inconsistent.** Affected agents are covered up to the hold. Unaffected agents are covered up to their first scan pass, including content a Run appended behind the scan cursor.

**Fix.** Hold the affected agents, then run the delta pass on all agents. A new hit puts that agent in the affected set. State the remaining boundary: content the orchestrator submits after that pass is new content.

Taken with FB6-01, the procedure becomes: scan all, review, hold confirmed agents, delta on all with revoke only, finalise, then confirm the delta hits.

## 5. Internal contradictions

| Locations | Contradiction |
|---|---|
| E §5.1 step 4; P §5.6 | The Harness sets `mode = 'normal'`; recovery mode ends only by `ao recovery open` (FB6-03) |
| E §2.7, S16; E §1.4, §1.5, S11 | A slot task waits on a `Held` slot; `scratch.wipe` idles a `Held` slot (FB6-04) |
| P §2.5; M MEM-2.4, MEM-11.4 | `REINDEX` runs in `index_build`; in `purge` (FB6-05) |
| M MEM-9.4, P §5.4; M MEM-9.7 step 3 | Only confirmed hits are deleted; delta hits are deleted unreviewed (FB6-01) |
| M MEM-8.1; T §7.4, T-I1 | Fact trust from sources and a Harness pointer; from the Run's Exposure (FB6-13) |
| P §1.8; E §3.4 | Erasure is `done` when "every volume in the inventory is covered" by a task; `scratch.wipe` is created only for slots a Run held |
| E §2.7; P §1.8 | The acknowledgement records the new identity "in the same transaction"; `slot_tasks` is in `ao_control` and `slot_areas` in the agent database |
| R §3.6 (l.459) | "An erasure whose read set it intersects": stale, since the hold now cancels every Run |
| R §9.1, §12; Glossary, architecture.md | The decision value is `allow_always` on the wire and `always_allow` in prose, both within R §9.1 |
| Glossary "Effect class", architecture.md; T §3.9, R §8.2 | "An approver can add an effect shape"; always allow needs `admin` |
| O §3.6a item 7; R §8.3 | "Separate credentials for intake and for result retrieval"; one credential holds both. `service_credentials.agent_scope text[]` against "bound to exactly one agent" |
| P §4.2 (l.468); R §8.1, §17 | "Operator authentication is pluggable (an identity-provider JWT…)"; SSO is Later |
| R §0.6, C26; C28a | `grants.yaml` validation is M3; C28a (M2) relies on rule V2 |
| Roadmap M0.5 item 9; T §0.3 | Adversaries "A1 to A6"; the table ends at A5 |
| T §8.3 | `ao_operator_reviews_total{kind}` survives the removal of operator-review requests |
| `examples/README.md`; P §3.3, TD M-7 | An Extension adds "an outbound delivery format"; Extensions register none |
| T §2.4 | The closed read header set is defined, but nothing says a `GET` or `HEAD` body is dropped |

## 6. What could not be verified

- **Nothing was executed.** The repository holds documents and empty packages. Every failure trace above is derived from the text.
- **The deadlock in FB6-12** needs the E §8 race tests on real Postgres with the answer and expiry statements in their final order.
- **Hold duration (FB6-05)** depends on `REINDEX` time at a year of chunk volume, which is M0.5 search-spike item 2.
- **Scan match semantics.** "Normalised exact and token match" is not defined precisely enough to estimate the false-positive rate in FB6-01.
- **Stash scanning.** Whether the complete scan reads a stash tar or lists it as unreadable is not stated (FB6-07).
- **Full-manifest size in FB6-S10** is my own estimate, not a figure from the specs.
- **Not re-checked this round:**
  - Anthropic and OpenAI pricing, tokenizer and SDK claims.
  - pgvector 1.0 defaults and the PostgreSQL 19 release date.
  - n8n and Kestra behaviour, CloudNativePG, Docker Desktop.
  - The Compose secrets-directory behaviour (P24).
  - git's `receive-pack` probe.