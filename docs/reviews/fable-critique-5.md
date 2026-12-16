# Round 5 review (Fable): FB5

## 1. Verdict

**Not closed: 0 Critical, 3 Major, 18 Minor, 1 Simplify-High.** The round-4 mechanisms mostly hold. The Major faults sit at their edges: the export ledger boundary, the slot-side half of erasure and restore, and the read path that broker-built effects left caller-built.

Checked and correct:

- **Broker-built effect requests.** On the effect path the caller supplies only a tool name and arguments; method, URL, body and headers come from the canonical operation, and the digest is recomputed at send (T §3.10, §5.6). This closes CX4-01 for effects. Creating a Human request no longer needs the broker.
- **Extended recovery claim.** Registration, the write guard, crash counting and the failure table agree (E §3.3, §3.4, §5.2, §5.7, ADR-0007).
- **Charge at settle.** The one-call bound follows from "open only while spent < limit" plus worst-case settlement at takeover (O §1.5, §1.9), provided calls are serial (FB5-16).
- **Delivery without acknowledgement.** `result_seq` is taken under a row lock held to commit, so list order equals commit order and reconciliation cannot skip a Result. The 2xx, 410 and signature rules match the Standard Webhooks spec (verified).
- **Cursor generation.** Forcing a `CHECKPOINT` before reading `timeline_id` is right, and the major-upgrade procedure fails closed (P §5.3, §5.10).
- **External facts verified today:**
  - `pg_textsearch`: preload required, PostgreSQL 17 to 19, post-filter behaviour.
  - pgvector 1.0.0: iterative scans on by default, 2,000 and 4,000 dimension limits.
  - PostgreSQL 19 was released on 2026-11-19.
  - Docker Engine 28 added `isolated` gateway mode for internal networks.
  - The Idempotency-Key draft is at -09.

Abbreviations: E execution.md, T trust-and-egress.md, P data-platform.md, M memory.md, O operations.md, R orchestration-and-operators.md. Line numbers are raw file lines.

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB5-01 | **Major** | Export, import, ledger | Reading `ledger_seq` first means an erasure "is replayed rather than missed" (P §5.7 A.1, l.605); import replays records "after the bundle's `ledger_seq`" (l.619); P26 asserts one before it "is not re-applied" (l.745) | The E-record is written at request (P §6.2 step 1, l.671), but the deletion commits after scan and operator review. A nightly `ao export` during that window carries un-erased data and a `ledger_seq` past the E-record. A later import resurrects the subject and replays nothing | Import replays every E and S record for the agent, as route B already does (FB5-S03). Define the E-record lifecycle once. Fix P26 |
| FB5-02 | **Major** | Erasure and restore, slot side | Erasure "resets every area copy… and deletes all of its retained scratch" (P §6.1, §6.2 step 3 l.673; E §10.3); restore resets every area and wipes scratch (P §5.3 step 7; E §5.5) | Only the Harness can reach a supervisor (E §1.4, §1.7), yet these steps belong to data-service procedures and no instruction path exists. Volumes of removed slots, removed areas and retired agents are never reset, and their retained scratch never expires | Per-slot desired-state tasks that the Harness executes and acknowledges. `ao deploy` and `ao agent retire` wipe and delete volumes they orphan. Erasure checks the volume inventory before reporting `done` |
| FB5-03 | **Major** | Sink gating, read path | "The broker assigns the request class… not from the caller"; `GET` and `HEAD` are reads "built by the caller" (T §2.4 l.316); rule 2 passes reads (T §2.5 l.336); the adapter strips only three headers and injects the credential (T §5.4 l.691) | Slack accepts arguments as GET query parameters (verified). An operator adds `read: true` on `/conversations.` to let the agent read history. Injected `curl` then issues GETs to write methods under that prefix with the bot token: no approval, no permit | Reads on `http` and `http-json` hosts need an explicit `read_paths` allowlist. Apply the closed header set to reads. Add a test with a stub that mutates on GET |
| FB5-04 | Minor | Erasure hold | The hold stops claims "until that agent's erasure is final" (M MEM-9.3 l.720; E §3.4 l.489), on "every agent on the platform" (M MEM-9.7) | One `ao delete --subject` stops claims on all 20 agents through a full scan and human review, with no bound or alert. Queued items expire by TTL and intake fills to `Q_cap`. Every area on the platform is then reset | Scan and review before the hold; under the hold scan only the delta, then cascade. Add a hold-age alert and maximum. Define "affected agent" |
| FB5-05 | Minor | Deployability | Adding an agent "never restarts a shared service; one agent's deploy cannot reset another agent's model streams or tokens" (P §1.3 l.151; P24) | Each agent adds Postgres role passwords held by `data-service` (P §4.4 l.473) and often broker secrets. Compose mounts one file per secret and rotation says "recreate" (O §3.3 l.415, §3.4 l.430). Recreating the broker drops every provider stream | Mount one secrets directory per shared service and load new files on registry rescan. Extend P24 to an agent with new secrets |
| FB5-06 | Minor | Locking | "Lock order… the `work_items` row first, then `memory_epoch`" (E §3.4 l.489; M MEM-9.3) | `agent_state` is outside the order but is locked by the claim, the terminal transaction (`result_seq`, R §3.5 l.438) and the hold. The hold locks `agent_state` then `work_items`; a completing Run locks them in reverse. They deadlock | Move `result_seq` to its own row taken last, or put `agent_state` first everywhere. Add the race to the E §8 list |
| FB5-07 | Minor | Logical import | "Run `ao-data migrate` forward…, then `pg_restore --section=post-data`" (P §5.7 step 4, l.616); `--as agent_A2` | Migrations run on tables without keys or unique indexes, so a foreign key or `ON CONFLICT` backfill fails. With `--as`, the dump's owner and grant statements name roles that do not exist and `--exit-on-error` aborts | Order: pre-data, data, post-data, fresh `platform_meta`, migrate. Use `--no-owner --no-acl`. Exclude extension comments in the `-L` list |
| FB5-08 | Minor | Parking, git bundle | The bundle is fetched "into the slot's copy of the repository the call names" (E §6.8 l.827) | The call names a URL, not an area or path, and `git_push` has no working-directory argument (T §3.6). A resume slot with an empty or stale copy fails the approved push, and the approval's fate is unstated | Push from a scratch-local bare repository built from the bundle plus prerequisites fetched from the remote. Record prerequisites in the stash; state the approval's fate |
| FB5-09 | Minor | Erasure reach | The read set is deleted "when the Run reaches a terminal state" (M MEM-3); cascade edges are in M MEM-9.5 | An entity-linked Fact without the alias in its text is erased. Its verbatim copies in finished Runs' `recall` results remain in Session entries and `session_chunks`, searchable and re-extractable | Add the cascade edge Fact → Session entries with `origin.kind = memory_read`, or take FB5-S02 |
| FB5-10 | Minor | Erasure reach | "Workspace areas and scratch are not scanned"; erasure resets areas and deletes retained scratch (M MEM-9.4; P §6.1) | Stash blobs and live scratch of non-fenced parked, blocked and resumable Runs are neither reset nor readable by the scan. "Erasure overrides their pin" (E §10.3) does not say whose | State the rule: cancel those Runs, or accept the residual and list their stashes in the coverage report |
| FB5-11 | Minor | Approvals, viewer | "A signed-in principal decides there" (R §9.3 l.1005) | O §6.8 says the viewer "approves nothing" and has no scripts (l.899). No document says how a browser session is created. The viewer is M7; the event link is M4 | Take FB5-S05, or give the approval page an owner, a login flow, CSRF rules and a milestone |
| FB5-12 | Minor | Channels | Human deliveries follow "the Channel's notification policy" (R §3.5, §4.10 l.611); S5 goes to "operator-configured approver destinations" (T §2.1 l.193) | No document owns Channel configuration, the policy, digests or the send tool. The closed `agent.yaml` has no key and `grants.yaml` has only callbacks. M2's terminal transaction inserts `notification` rows chosen by a policy that does not exist | Take FB5-S01, or name an owning section and schema before M2 |
| FB5-13 | Minor | Human requests | Operator-review subtypes "are `approval` kind" (R §9.1; E §5.3) | The table requires `args_hash` and `effect_class` for every approval (R §9.2 l.944). `poison_review`, `restore_review` and `workspace_review` have no tool call, and their decisions are not `allow_once` or `deny` | Take FB5-S06, or relax the CHECK and define a second decision vocabulary |
| FB5-14 | Minor | Deletion, BM25 | The deletion job "requests compaction… (`bm25_compact`), and completes only afterwards, so dead terms leave the index" (M MEM-2.4, l.205) | The extension's mutating functions "require index ownership" (verified); the runtime role "owns nothing" (P §4.5; TD-10). Compaction rewrites only segments at least 50% dead (verified), so terms can survive | Run the step as the owner role under the `purge` slot. Plan `REINDEX` as erasure's completion step unless the M0.5 spike shows otherwise |
| FB5-15 | Minor | State machine | Registration re-claims every `running` or `recovering` item not owned by the new incarnation (E §3.3, l.446) | A data-service-executed `erasure` job, said to be "unaffected by the Harness's incarnation" (E §4.7), matches that predicate. Separately, restore blocks `queued` items (P §5.3 step 7) but E §3.2 has no `queued` ↔ `blocked` edge | Exclude data-service-executed kinds from the predicate. Add the two edges, or keep `queued` items queued |
| FB5-16 | Minor | Budget | "Calls within a Run are serial" (O §1.1, §1.5); one call's worst case is $0.232 (O §1.12, l.289) | Nothing enforces serial calls; two concurrent `recall` embeddings open two attempts. The table takes the mean from §1.2's prices but the worst case from other prices; at §1.2's prices it is about $0.348, not $0.232 | Refuse a second open attempt per scope, or state the bound as N calls. Use one price set |
| FB5-17 | Minor | Workspace caps | The claim is refused over `workspace.max_bytes`; the item stays queued `workspace_full` (E §2.6) | The canonical `agent.yaml` allows 4 × 25 GiB of areas under an 80 GiB cap (architecture.md). The agent stalls before any copy reaches its own quota, with no remedy. The default is 120 GiB in E §7 (l.859) and 80 GiB elsewhere (FB4 raised this in its contradictions list (fable-critique-4.md l.131); still unapplied) | Validate the sum at deploy. Reset the largest copy on `workspace_full`. One default |
| FB5-18 | Minor | Cursor generation | The pair `(timeline, dataset_epoch)` distinguishes every rewind (P §0.3) | A restore rolls `dataset_epoch` back and `pg_upgrade` resets the timeline to 1, so the pair can repeat. A later failover also bumps the timeline and would put the fleet in recovery mode. The upgrade stops the data service without draining Harnesses | Take FB5-S04. Record the failover conflict against the Kubernetes item. Add a drain step to P §5.10 |
| FB5-19 | Minor | Canonical operation | "Pure templating" (T §3.10); a closed header set of four headers | Structural substitution is not stated; string interpolation into JSON lets a quote duplicate a key. GitHub requires `User-Agent` (verified), which is not in the set. The broker has no stated source for declarations or egress config | State that placeholders substitute whole typed values. Add operator-declared static headers per host. Add the config fetch to the internal route set |
| FB5-20 | Minor | Roadmap | M4 delivers "effect tools" and C24 (roadmap); T §9.2 puts push adapters and runner-command tools in M5 | C24 needs an approval raised by `coder`, which needs an effect tool the trust spec delivers a milestone later. C3, C10 and C11 are tagged M1 but need coalescing (M3), purge and cancel (M2) | Move one approvable effect tool to M4 in T §9.2. Split or retag the three tests |
| FB5-21 | Minor | Residue | M0.5 exit criterion 1 (roadmap) | Live text still carries removed concepts; the list is in §5 | Apply §5 |

## 3. Simplifications

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB5-S01 | **High** (visible) | Direct human Channel delivery: `notification` rows, the notification policy, digests and quiet hours, `delivery_gate`, delivery templates, the Channel send tool, sinks S3 and S5 | The orchestrator already receives every Result and event and already owns Slack and email. R3 becomes trivially true | An agent without an orchestrator reaches people only through effect tools or `ao results` | Medium; an additive delivery kind |
| FB5-S02 | Medium | `run_reads`. The data service writes each governed read as a Session entry in the serving transaction; the fence and cascade follow that entry | Fence for in-flight Runs (S6), and it also reaches finished Runs (closes FB5-09) | Reads append to the Session; the hold must drain before the fence | Medium |
| FB5-S03 | Medium | The `ledger_seq` export boundary and its P26 clause | Erasures re-applied after import; replay is already idempotent and route B already replays everything | A longer replay on import | Low |
| FB5-S04 | Medium (visible wire) | `<timeline>.<epoch>` as the generation. Use an opaque random token minted on restore detection and import; keep the timeline only as an internal detection baseline | Stale cursors are refused, since the comparison is `!=` only. A major upgrade no longer stales every cursor | None found | Low |
| FB5-S05 | Medium (visible) | Approving in the viewer. v1 approves by `ao approve` and `ao answer`; the viewer stays read-only as O §6.8 specifies | Approvals by named people; closes FB5-11 | Approvers need the CLI | Medium |
| FB5-S06 | Medium | The four operator-review Human-request subtypes. A blocked item is the review, resolved by `ao work unblock`, `retry`, `abandon` and `ao recovery review` | Blocked items are released only by an operator (E §3.2); closes FB5-13 | No reminder schedule for reviews, which never expire anyway | Low |
| FB5-S07 | Medium (visible wire) | Signed, expiring artefact links and the link-signing key. Serve `GET /v1/artefacts/{id}` under bearer authentication and the grant | Identical access control: the link already requires that credential and that grant (R §5) | None found; the same credential can already mint a fresh link | Low |
| FB5-S08 | Medium (visible) | 24-hour scratch retention: `/scratch/retained`, the `retained` operation, `scratch_retained`, eviction, test S11. Off by default or removed | Artefacts, pushed commits and the Session keep what matters (E §2.5) | No post-mortem view of a finished Run's workspace | Low to medium |
| FB5-S09 | Low | `area_writes` and the "names the area it binds" exposure row (T §1.2). Its only reader is `ao area show` | Areas are always external | None | Low |
| FB5-S10 | Low | One `exposure_marks` row per served item. Keep a monotone level and up to 8 sources on the Work item, updated only on a drop; drop `mark_exposure` | T-I2, Result trust, the forget rule, approver display | No per-item mark audit | Low |
| FB5-S11 | Low | `coalesce: same_correlation`, merged fingerprint lists, `max_coalesced` | One Result per correlation ID; different IDs never merge | A different fingerprint is always `409` | Low |
| FB5-S12 | Low | Coexisting embedding models, the `retiring` state, the 7-day grace, the untyped vector column. One model per agent in a typed column. Also the trigram index on aliases | Semantic search; the channel is already off while a new model backfills (M MEM-5) | No quick switch back | Low |
| FB5-S13 | Low | `on_over_quota: block` and the `over_quota` state | "A copy is a convenience, never state" | None | Low |
| FB5-S14 | Low (visible) | The `user` trust level and `trust.gate_below` in v1. No ingress path stamps `user` except an admin lowering their own Trigger | The minimum rule with two levels | Question answers need a label below `operator`; weigh before taking | Low; one enum value |

## 4. Detail: Major findings and the Simplify-High item

### FB5-01: the export boundary skips an erasure in progress

**Verified in the text:**

- Export reads the ledger head, then takes the snapshot (P §5.7 A.1).
- Import replays only records after that head (step 7).
- P §6.2 step 1 writes the E-record at request time, before fan-out, scan and review.
- M MEM-9.3 step 5 instead writes "the ledger entry" at finalisation.
- P §5.4 says "ledger first, then the database commit".

**Scenario.**

1. Monday 10:00: an admin runs `ao delete --subject`. The E-record is sequence 812.
2. Monday 23:00: the nightly `ao export --agent coder` reads head 815 and snapshots a database that still holds the subject. Review is still pending.
3. Tuesday: the operator confirms and the cascade commits.
4. Three weeks later the agent is damaged and the bundle is imported. Replay starts at 816, so the subject's data is live again while the erasure is recorded as complete.

**Under the other two readings.** With per-revoke records written ledger-first, the same hole exists for the gap between ledger append and commit. With finalise-time records the boundary is safe, but the ledger-first rule is broken. [INFERENCE] No reading satisfies both rules.

**Fix.**

- Drop the boundary: import replays all E and S records for the agent.
- Alternatively, record applied `erasure_id`s in the agent database inside the revoke commit and replay those absent.
- State what an imported, unfinished erasure child job does.

### FB5-02: slot-side erasure and restore have no executor and miss orphaned volumes

**Verified in the text:**

- `area.reset` and `retained` are runner operations (E §1.4, l.152).
- The control socket is mounted only in the slot and the Harness container, and the runner "never connects to anything".
- The erasure job is leased "by the data service itself" (E §4.7).
- Restore runs with listeners closed and tokens invalidated (P §5.3).
- No document defines how the data service tells a Harness to reset a slot, or how the new identity returns.
- A grep for `area.reset` finds no caller other than the Harness's own over-quota path.

**Consequences.**

- If an agent's Harness is stopped, erasure cannot finish for it. P §6.2 step 5 calls a retired agent unreachable, so one retired agent holds every erasure `pending` for up to 30 days.
- Reducing `max_concurrent_runs` from 4 to 2, removing an area, or retiring an agent leaves named volumes behind. P §1.4 removes networks and the database, not volumes.
- Retained scratch on those volumes never expires, because expiry is the supervisor's job (E §2.5, l.333).
- A later erasure reports `done` with that content still on the host. That contradicts P §6.1's reach table and R29.
- Restore says it wipes "every scratch", but no runner operation wipes a `Held` slot's scratch under a new incarnation.

### FB5-03: the caller-built read path forwards credentialed GETs

The round-4 fix made effects broker-built, but reads stayed caller-built: any path, any query string, any header except three, with the credential injected.

**Verified:** Slack's Web API documentation says arguments may be passed as "GET querystring parameters". **[INFERENCE]:** that Slack executes write methods called that way; the page does not exclude them.

**Why the shipped example is safe.** Its `factory-slack` entry matches a JSON body field and has no `read: true`, so a GET falls to rule 3 and is refused.

**Why the design is not.** The schema lets `read: true` sit on a path prefix or the whole host. Method families mix reads and writes under one prefix. `classify` can reclassify a GET, but only if the operator knows to. The destination match never sees a query-string `channel`.

**What breaks.** T-I5, and the stated steady state where "a message to another channel" asks.

**Fix.** As in the table. Also add GET-with-side-effects to the threat model's residual list for hosts the operator opens.

### FB5-S01: move human notification to the orchestrator

No specification exists for the mechanism other documents rely on.

- **Who points where:**
  - T §0.1 defers "delivery policy per Outcome kind" to R §4.10.
  - R §4.10 says the selection "is a separate step".
  - O §5.2 says deliveries "are declared in the delivery policy".
  - P §3.5 renders "the declared template".
- **What is missing:**
  - The closed `agent.yaml` has no Channel or policy key.
  - No milestone builds it.
  - M2's terminal transaction depends on it.
- **Vision check.** The vision asks only to "communicate results with humans, agents and external systems". The Result webhook, the `events` callback and effect tools such as `slack_post` cover that.
- **What stays.** Results, events (including operator alerts) and erasure callbacks.

This follows the precedent of FB3-S07 (inbound adapters) and FB4-S02 (Relay).

## 5. Internal contradictions

| Locations | Contradiction |
|---|---|
| P §6.2 step 1; M MEM-9.3 step 5; P §5.4 | The E-record is written at request, at finalisation, or before each commit (FB5-01) |
| E §2.2 (l.298); T §1.4 item 5 (l.152), §1.2 | "Nothing about an area is folded into a Run's exposure at bind" against "binding any area lowers the Run to `external`" |
| R §9.3, architecture.md, TD M-7; O §6.8 | The viewer decides approvals; the viewer "approves nothing" (FB5-11) |
| E §4.7, P §6.2 step 2; P §6.2 step 5 | Erasure jobs "run first" in recovery mode; an agent in recovery mode "cannot be reached" |
| P §3.1, R §1.2; P §3.2, §4.1 (l.436) | A `service` credential is bound to one agent; "the Trigger names its target `agent_id`" from a "registered agent set". `ao.trigger/1` has no such field and rejects unknown fields |
| O §3.7 (l.499); R §5, P §3.5 | The broker's delivery module signs artefact links; the data service holds the key and renders the final request |
| architecture.md "Intake", roadmap M3, O §6.3; E §4.4, §6.5 | The queue "sheds low-priority items"; "nothing is accepted and then dropped" |
| P §5.3 step 7 | Parked Runs' requests "are held, not expired"; "every open or answered approval is invalidated". Say that questions are held and approvals invalidated |
| E §7; architecture.md, requirements item 8 | `workspace.max_bytes` default 120 GiB against 80 GiB (FB5-17) |
| Roadmap M4; T §9.2 | Effect tools in M4 against M5 (FB5-20) |
| Glossary "Private area"; E §0 | The glossary lists "Workspace area" under Avoid; E §0 says the glossary carries it |

Residue from removals (FB5-21):

- **Processing acknowledgement:** "acks" in P §1.1's diagram, §2.2 and §2.3.
- **Missing test:** T §5.2 cites "acceptance test S18 of execution.md"; E §8 ends at S15.
- **Memory Stages C and D:**
  - `graph` and `time` labels on `ao_memory_channel_enabled` (O §6.3, l.706).
  - `consolidation` and `reflect` purposes (O §1.1, §1.3, §6.4; E §1.1, §4.7).
  - "All four memory search channels" in requirements item 9 and Outcome.
- **Inbound Channels and the Relay:**
  - `channel_id` in the ingress envelope (R §2.3).
  - `channel_inbound` and `user_message` origin kinds (M MEM-8.1).
  - "Public chat" (T §1.4).
  - "Answers from Channels race against expiry" (requirements item 4).
- **Module docstrings:**
  - `ao_harness.memory`: "stages A to D".
  - `ao_runner`: "and MCP-host container".
  - `ao_harness.observability`: "health/status endpoints".
  - `ao_harness.storage`: "typed ports".
  - `ao_harness.channels`: "the Harness side of the HTTP API".

## 6. What could not be verified

- **Slack write methods over GET.** Needs a call against a test workspace (FB5-03).
- **Compose and secrets.** That Compose recreates a container when its secret list changes, and that a directory mount picks up new files; needs the P24 spike extended (FB5-05).
- **The deadlock in FB5-06.** Derived from indicative SQL; needs the E §8 race tests against real Postgres.
- **`pg_restore` behaviour.** `COMMENT ON EXTENSION` as a non-owner, and owner and ACL statements under `--as`; needs P26 with a renamed agent and an older bundle (FB5-07).
- **`git bundle`.** That it needs a named ref and fails without prerequisites; from git's documentation as recalled, not re-read (FB5-08).
- **BM25 residue.** Whether `bm25_compact` leaves deleted terms in segments under 50% dead; the README says which segments are rewritten, and the M0.5 canary test must settle it (FB5-14).
- **Hold duration.** Depends on scan throughput, which no document states (FB5-04).
- **n8n inbox.** That n8n's own store offers an atomic insert-if-absent (R §7.4).
- **Not re-checked this round:** Anthropic and OpenAI pricing and SDK claims, Kestra, CloudNativePG, Docker Desktop behaviour.
- **Nothing was executed.** The repository holds documents and empty packages; no test or check was run.