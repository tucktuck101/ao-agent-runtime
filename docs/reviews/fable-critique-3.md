# Round-3 adversarial review (FB3)

Spec paths are under `docs/design/` unless shown otherwise. Locations are `file:line`. Claims I could not check against a primary source are marked [INFERENCE].

## 1. Verdict

**Not ready to close.** I found no Critical faults, 8 Major faults, 29 Minor faults (21 of them cross-document contradictions) and 6 Simplify-High items, so the brief requires another round.

Answers to the three emphasis questions:

- **Consistency after integration: not achieved.** There are 21 contradictions between authoritative documents (section 5). The worst are mechanisms specified twice with different behaviour: SIGTERM drain, outage handling, `forget`, MCP host lifetime and slot egress.
- **Six specs and nine components: not justified for the ADR-0015 target.** Four components earn their place: `data-service`, the broker, Postgres and the backup target. The gateway is justified only where a listener is internet-facing. PgBouncer, connector containers, a separate delivery worker and a hot-path ledger are not justified at 20 agents and about 30 transactions a second. About 12% of spec text (105 KB of 849 KB) is review-process residue.
- **M1: not buildable as written.** Its exit criterion needs components the roadmap and specs schedule for M2, M3 and M5, and its interfaces depend on epochs and Incarnations that arrive in M2 (FB3-07). The individual pieces are testable; the stated exit is not.

What is correct, checked:

- **Fencing.** The incarnation and epoch design (`execution.md:464-525`) is sound; `FOR SHARE` does block the `FOR NO KEY UPDATE` an ownership change takes.
- **External facts.** These check out against primary sources:
  - PostgreSQL 19 was released on 2026-11-19.
  - PgBouncer 1.26.1 fixes CVE-2026-107350, an authentication bypass.
  - pgvector 1.0.0 enables iterative HNSW scans by default.
  - Anthropic has a workspace Rate Limits API.
- **Links.** The authoritative documents have no missing link targets and no bad anchors (script check).
- **Retired terms.** pgmq, the per-agent data service, the $50 default, row-level security between agents and Memory quarantine appear only as history.
- **Orchestrator contract.** One Result per correlation ID through unique constraints, at-least-once delivery and the acknowledgement step are internally consistent, apart from FB3-05.

## 2. Findings

| ID | Severity | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB3-01 | Major | Isolation | `internal: true` isolates a slot (`execution.md:101,131,224,961`; `trust-and-egress.md:632,1095`) | A tool process connects to host services on the bridge address or `0.0.0.0`, bypassing the broker. Self-check 3 either blocks every slot or passes falsely on a closed port | Set `gateway_mode_ipv4: isolated` on every slot and Harness network; require Engine 28+; make the self-check assert the bridge has no host address |
| FB3-02 | Major | Human-in-the-loop | A parked Run stashes scratch, capped at 256 MiB per Run and 2 GiB per agent (`execution.md:834,869-871`) | A coder Run's working tree is in scratch and exceeds 256 MiB. Its first `git_push` asks, the park is denied, and no Human request is created, so "always allow" can never be chosen | Stash a delta (exclude ignored paths) or hold the slot for a bounded time before stashing; size the caps against real trees |
| FB3-03 | Major | Secrets | Scrubbing rules 2 and 3 run on file reads and on model-written `bash` arguments; "the placeholder makes it harmless" (`operations.md:804-805,818-824,840,846-848`) | The agent reads `DB_PASSWORD=localdev123` as a placeholder, rewrites the file with `write`, and commits `[REDACTED:…]` into the repository | On workspace reads and tool arguments apply rule 1 only; make rules 2 and 3 detect-and-flag; refuse a `write` or `edit` whose content contains a placeholder |
| FB3-04 | Major | Intake durability | Overload is rejected at intake and the sender retries (`execution.md:618`; `data-platform.md:396-402,558`) | GitHub does not redeliver failed webhooks. An event arriving during a checkpoint pause, a data-service restart, recovery mode or a 429 is lost, against the durability Must (`data-store-requirements.md:15`) | Remove the built-in adapters (FB3-S07), or add a durable spool in the gateway, or a redelivery reconciler in the GitHub adapter |
| FB3-05 | Major | Recovery | A correlated item blocked for 24 h moves to `failed` (`orchestration-and-operators.md:319,479`) | A Friday crash mid-effect leaves `blocked(unknown_effect)`. On Saturday it auto-fails, releases its area attachments and Session, and the orchestrator re-runs it, duplicating the effect | Deliver a non-terminal `blocked` event instead; or fail with `effects_unknown: true`, keep the review open and quarantine held areas; pause the timer in recovery mode |
| FB3-06 | Major | MCP | One long-lived MCP host shared by Runs (`execution.md:238`) against a per-Run process swept at unbind (`trust-and-egress.md:847`) | Run A's unbind sweep kills Run B's server mid-call, leaving B `blocked(unknown_effect)`. The broker cannot attribute a host request to a Run (`trust-and-egress.md:633,706`) | Choose one: a host per slot, or a per-host lock with one bound Run at a time. Or defer MCP (FB3-S12) |
| FB3-07 | Major | Roadmap | M1 scope and exit (`docs/roadmap.md:49-55`) | The exit needs "a signed Result" but the delivery worker is M2 and signed provenance is M3; "git read" is M5 in `trust-and-egress.md:1029` | Rewrite M1 per FB3-S06; define which interface fields are stubbed; define "signed" |
| FB3-08 | Major | Deployability | The broker joins every slot network and the data service every `harness-net-<agent>` (`execution.md:224`; `data-platform.md:158-159`) | No mechanism is given across Compose projects. Adding or resizing an agent recreates the broker and data service, resetting every agent's model streams and tokens [INFERENCE on Compose] | Specify `docker network connect` at deploy plus hot listener discovery, or one broker per agent |
| FB3-09 | Minor | Budget | `hard_deadline` is recomputed only on entering `running` (`execution.md:521`) | The wall-clock Budget is "paused" in an outage of up to 15 min, a limiter wait and a checkpoint (`operations.md:251,408,549`), but grace is 5 min. A Run past two-thirds of its Budget fails after a 10-minute planned outage | Extend `hard_deadline` by pause time the data service itself recorded |
| FB3-10 | Minor | Capacity | Every Run's scratch is exported as a tar to a blob (`execution.md:369`) | A 1 GiB scratch takes over 4 min at the 4 MiB/s write limit (`data-platform.md:271`), holding the slot and starving sibling Runs. The spec's own 25 GB a day exceeds the 20 GiB cap (`execution.md:659`) | FB3-S13 |
| FB3-11 | Minor | Cost | `run.max_cost_usd: 0.50` is "2.4 times the mean Run" (`operations.md:365`) | With the worked example's 60,000-token prompt (`operations.md:232`), a worst-case input reservation is about $0.225, so the Run is refused near call 9 after spending about $0.27 | Derive the default from the cap minus one worst-case reservation at a realistic prompt size |
| FB3-12 | Minor | Concurrency | Example config (`docs/architecture.md:163-175`; `execution.md:294-304`) | Every `github-webhook` Run attaches `cache/pip` read-write and exclusive, so concurrency is 1 with `max_concurrent_runs: 4` | Fix the example; state that a read-write cache serialises its users, or adopt FB3-S05 |
| FB3-13 | Minor | Backup | `freeze` neither delays nor kills a tool call (`execution.md:152`) | A frozen process cannot service its socket for up to 120 s; the broker's idle timeout is 60 s (`trust-and-egress.md:759`), so in-flight clones and pushes fail after thaw | FB3-S02, or suspend broker timeouts for frozen slots |
| FB3-14 | Minor | Egress | Path-prefixed reverse endpoints; redirects not followed (`trust-and-egress.md:659,676,775`) | GitHub Actions log and release-asset downloads redirect to other hosts; `Link` pagination headers are absolute; Git LFS returns absolute URLs [INFERENCE] | Let the broker follow redirects to operator-listed hosts without credentials and rewrite `Link` headers; state that LFS is unsupported |
| FB3-15 | Minor | Memory gates | Cost gates are a share of the daily Budget (`memory.md:91`) | There is no daily Budget by default (`operations.md:307`), so the row cannot be evaluated; inconclusive fails the gate | Express cost gates in dollars per Run or as a share of Run spend |
| FB3-16 | Minor | Recovery | `max_blocked` is 20 (`execution.md:840`) but a blocked Run's slot stays Held (`execution.md:175`) and `S + B` is 5 | One crash with four Runs mid-effect leaves one usable slot until an operator acts | Stash scratch on block, as on park |

FB3-17 to FB3-37 are the cross-document contradictions, all Minor, tabulated with locations and fixes in section 5.

## 3. Simplifications

"(visible)" marks items that change what a user, developer or operator sees and so need the maintainer.

| ID | Rating | What to remove or merge | Requirement still met | Risk added | Cost to add back |
|---|---|---|---|---|---|
| FB3-S01 | High | PgBouncer, rules T1 to T7, two TLS hops, tests P4 and P19 | R30 allocation, through the data service's per-agent pool and Postgres `CONNECTION LIMIT` | None at one data-service replica | Low: keep the transaction-scope lint so a pooler is configuration only |
| FB3-S02 | High | Fleet Checkpoint, `quiesce` and `freeze`, workspace snapshots, snapshot-capable volume rule (visible) | R20, with zero pause: base backup, WAL archive, continuous blob copy, Recovery mode | Areas must be re-cloned after a restore; blobs from the last copy interval may be missing | Medium: `quiesce` is an additive runner operation |
| FB3-S03 | High | JWS attestations, per-agent Ed25519 keys, KEK, rotation, key endpoint (visible) | "Receiver takes the minimum" and "the runtime cannot forge", through a `result_id` the data service resolves itself | No third-party verification; cross-deployment provenance is already "Later" | Medium |
| FB3-S04 | High | Confidentiality labels: `conf_labels`, `run_label`, `label_id` everywhere, declassify (visible) | Scope filtering in the query stays; CX2-03 is closed by not offering private scopes yet | Memory is shared by everyone one agent serves until keyed threads (M8) | Medium: an expand migration with the agent-scope label as default |
| FB3-S05 | High | Shared gated areas: double mounts, gate groups, attachment locks, area-blocked selection, pinning (visible) | Maintainer decision 9; one writer at a time holds trivially with a private cache per slot | `S + B` copies of each cache; cold start per slot; cross-Run persistence, which read-write caches already have | Medium |
| FB3-S06 | High | M1 down to Postgres, data service, broker, Harness and one slot | The roadmap's own "smallest slice that touches every boundary" | Later milestones add the gateway, PKI and ledger as new work | None: it is a deferral |
| FB3-S07 | Medium | Built-in GitHub and Slack adapters and connector containers (visible) | ADR-0015: the orchestrator sends Triggers | No direct webhook intake without an orchestrator | Low: adapters are already defined as separate containers |
| FB3-S08 | Medium | Delivery worker merged into the broker; gateway deployed only for a public listener | FB2-06's named deliverer | The broker also holds callback signing secrets | Low |
| FB3-S09 | Medium | Ledger out of M1; later only erasure and security records (visible) | Maintainer decision 1 names only those | Triggers from the last one to two minutes before a disaster restore may run twice | Medium |
| FB3-S10 | Medium | Shared in-memory limiter with fair queueing (visible) | "One agent cannot exhaust the account", through per-workspace provider limits | Static shares waste idle capacity | Medium |
| FB3-S11 | Medium | Reconciliation, maintenance floor, boost, daily scopes until a daily cap is requested (visible) | Per-Run cap by reservation | Estimated charges stay estimated | Low |
| FB3-S12 | Medium | MCP hosting and the `mcp-http` adapter, out of M4 (visible) | No factory flow needs MCP | No MCP ecosystem tools | Low: the spec exists |
| FB3-S13 | Medium | Scratch tar export for retention | 24-hour retention, by renaming inside the slot volume | Retained data is not in backups | Low |
| FB3-S14 | Medium | Online-step repair, contract gates, `client_versions` | R16 for expand-only changes and an additive API | The first contract migration needs the machinery | Low |
| FB3-S15 | Medium | Deployment PKI and internal TLS on single-host Compose (visible) | Identity by token exchange | Loses defence in depth; reverses maintainer decision 8 | Medium |
| FB3-S16 | Medium | "Findings closed" and "amendments" sections; duplicate specifications | None affected | None | None |
| FB3-S17 | Low | Partition archival, thaw, archive rewrite, Fact archival | R21 is a Should | Disk grows until built | Low |
| FB3-S18 | Low | Virtual-clock fair sharing and the wait-bound simulation | Per-source queue caps and priorities | A weaker stated bound | Low |
| FB3-S19 | Low | `content` telemetry profile (visible) | Visibility through the viewer | No content in external trace tools | Low |
| FB3-S20 | Low | Custom roles and parameterised rights, down to three roles (visible) | Individual principals; service credentials never approve | Coarser separation of duties | Low |
| FB3-S21 | Low | Lineage-ID cascade (visible) | Subject index and sweep across every agent | Paraphrased derived content is missed | Medium |
| FB3-S22 | Low | The eight typed ports and entry-point adapters in ADR-0012 | Only `BlobStore` has a named second implementation | None | Low |

## 4. Detail: Major findings and Simplify-High items

### FB3-01: `internal: true` does not isolate a slot from the host

**Verified.** Docker's port-publishing page says an address is normally assigned to the bridge of an `internal` network, so containers can reach host services on that address, including those bound to `0.0.0.0`. Gateway mode `isolated` removes the address; the Engine 28 release notes introduce it.

**Consequences.** The design never sets it, and requires only the engine versions that fix CVE-2024-29018 (`trust-and-egress.md:636`). The same gap applies to `harness-net-<agent>`, so "no general internet access" for the Harness (`trust-and-egress.md:792`) has it too.

**Not verified.** Whether ports published by other containers are reachable this way; whether Docker Desktop behaves the same.

**Self-check.** It says connection attempts to "the host gateway" must fail. A probe to a closed port fails with a refusal while an open one stays reachable. The check needs to assert reachability, not one port.

### FB3-02: a Run with a real working tree cannot park

**Verified from the spec's own numbers.** The example gives webhook Runs `repos/main` read-only (`docs/architecture.md:173`), so the working tree, dependencies and build output live in scratch. The cap is 256 MiB per stash and 2 GiB across all parked Runs, against `max_parked_runs` of 100.

**Scenario.** `auto_effects` is empty by default, so the first push of every coder Run asks. A denied park appends "approval capacity exhausted" and creates no request (`execution.md:831`). The operator never sees it, and the documented route to steady state is closed. Hand-editing `egress.yaml` is the only way out.

**Inferred.** That typical trees exceed 256 MiB.

### FB3-03: scrubbing corrupts repository content

FB2-23's fix covered commit SHAs only. Keyed assignments, URL userinfo, `Bearer` values and JWT-shaped strings are ordinary content in fixtures, compose files and CI configuration.

- Reads are scrubbed by rules 1 to 3 (`operations.md:804,848`).
- `write` content is scrubbed by rule 1 only (`operations.md:846`), so a read-modify-write round trip stores the placeholder.
- `bash` arguments are scrubbed by all rules at P2, so a heredoc writing a dev password runs with the placeholder in it.

**Inferred.** How often real repositories hit this.

### FB3-04: built-in webhook adapters lose events

**Verified.** GitHub's documentation says it "does not automatically redeliver failed webhook deliveries".

The gateway keeps no durable state (`data-platform.md:138`). The platform returns 503 or 429 in four routine situations:

- every checkpoint pause, up to two minutes four times a day (`data-platform.md:553,558`);
- every data-service restart;
- recovery mode (`data-platform.md:622`);
- beyond the token bucket of 10 with a refill of 2 a second (`data-platform.md:270`).

Orchestrators retry; GitHub does not.

### FB3-05: the 24-hour block timeout undoes two safety blocks

`execution.md:707` says nothing is re-run automatically after an unknown effect. `execution.md:362` holds area attachments while blocked, because the area may be half-written. `data-platform.md:640` says recovery mode has no automatic exit.

`blocked_result_timeout` moves any correlated blocked item to `failed`. That is terminal: it releases the Session lock and the areas and signals the orchestrator. The reason list (`orchestration-and-operators.md:313`) has no entry for `unknown_effect`, `workspace_mismatch` or `area_mismatch`.

### FB3-06: MCP host lifetime and Run attribution

`slot_bindings` has one Run per slot (`execution.md:416`). An MCP host has no binding, and the broker refuses a caller with no resolvable Run (`trust-and-egress.md:706`). As written, a shared host's requests are either refused or attributed ambiguously for epoch fencing and permit use.

### FB3-07: M1 cannot meet its exit as written

- **Signed Result.** The exit needs "a signed Result". Webhook signing needs the outbox and delivery worker, which are M2 (`docs/roadmap.md:59`), and `data-platform.md:858` says M1 reads Results by `GET`. Signed provenance is M3 (`docs/roadmap.md:60`).
- **Git read.** M1 wants "git read" through the broker; `trust-and-egress.md:1029` puts the git adapter in M5 and gives M1 only the tunnel and the `http` adapter.
- **Epochs and Incarnations.** Claim epochs and Incarnations are M2, but M1's interfaces carry them: runner `bind` (`execution.md:145`), broker binding (`execution.md:233`) and reservation step 1 (`operations.md:216`). Nothing says which are stubbed.
- **Limiter.** Reservation step 3 refuses a model with no limiter class (`operations.md:392`); the limiter is M3.
- **`ao run`.** It is in M1 (`docs/roadmap.md:53`) and defined nowhere.
- **Ledger.** The ledger writer is in M1 and has no reader until M7.
- **Acceptance.** Criterion 9 (`docs/roadmap.md:43`) admits the M1 acceptance list is unwritten.

### FB3-08: attaching shared services to per-agent networks

A search of the authoritative documents finds no statement of how a platform-project container joins networks an agent project defines. `data-platform.md:151` says only that the agent stack "attaches to the platform's external networks", which covers the opposite direction.

A broker restart turns in-flight effects into `unknown` (`trust-and-egress.md:780`) and settles in-flight model calls at the full reservation. One agent's deploy therefore costs every other agent, which is what R30 forbids.

### FB3-S01: remove PgBouncer

The data service is the only request-path client of Postgres. `data-platform.md:75` computes about 3 busy connections against 120 allocated, and `data-platform.md:258` already gives each agent a bounded psycopg pool.

PgBouncer was adopted when there were 20 data services (FB2-09); topology A removed that reason. It costs a single point of failure, a recent authentication-bypass CVE in the layer meant to enforce routing, and an unverified `SET LOCAL` path for vector search (`operations.md:609`).

### FB3-S02: point-in-time recovery instead of the fleet Checkpoint

The pause exists to align workspaces with the database. After any restore the design already makes every workspace identity mismatch and blocks every unfinished item (`execution.md:733`). Areas are "long-lived clones and caches" (`execution.md:281`) and scratch is throwaway.

Recovery point drops from 6 hours to about 2 minutes (`data-platform.md:678-679`). This removes FB3-13 and four of FB3-04's daily windows.

### FB3-S03: resolve Results by reference

Inside one platform, verification is "a table lookup by `kid`; no network hop" (`trust-and-egress.md:566`). The verifier is the process that signed. An `attested_result` part can carry `result_id`; the data service reads the stored trust and content itself.

That is stronger than a digest check, because the orchestrator cannot alter content at all. It removes the unverified `Ed25519` algorithm-name risk (`orchestration-and-operators.md:666`).

### FB3-S04: defer confidentiality labels

With a fresh Session per Work item and the default write scope `agent` (`memory.md:660`), every label is the agent scope and the machinery does nothing. It still costs a column on every Memory table and Session entry, a predicate in every channel, and server-side tracking on every read.

### FB3-S05: a private cache per slot

A slot already serves one Run at a time, so a per-slot cache needs no lock, no gate and no scheduling rule. This removes four unverified kernel and Docker behaviours (`execution.md:966`) and FB3-12.

### FB3-S06: a real walking skeleton

Buildable order:

1. Harness with the faux provider and storage fake, no Docker.
2. Data service on Postgres.
3. One slot and supervisor.
4. Broker tunnel plus one git-read path.
5. n8n submitting a Trigger and reading the Result by `GET`.

Carry `incarnation_id` and `epoch` on every interface from the start with trivial values, so M2 adds depth, not new fields.

## 5. Internal contradictions

| ID | Locations | Conflict | Fix |
|---|---|---|---|
| FB3-17 | `execution.md:529,890`; `operations.md:565-570,1349` | SIGTERM drain twice: `shutdown_grace` 60 s and `release`, against `drain_timeout` 120 s, `suspended_clean` and `retire` | One owner (execution); operations links |
| FB3-18 | `execution.md:523`; `operations.md:550`; `technical-decisions.md:59` | Outage stop reason is `data_outage`, `data_unavailable` or `error` | One name |
| FB3-19 | `memory.md:765,840`; `trust-and-egress.md:924` | A `forget` below the Fact's trust is denied and not queued, or becomes a held proposed tombstone | Decide; `memory_tombstones` has no `proposed` state |
| FB3-20 | `memory.md:766`; `trust-and-egress.md:917` | Mixed-trust consolidation: separate Observations per trust class, or one citing the lower claim as disputed | Decide |
| FB3-21 | `docs/architecture.md:116`; `docs/research/data-store-requirements.md:84`; `memory.md:790` | Low-trust checklist entries are "held for review", or "not hidden and not held" | Fix the architecture and requirements text |
| FB3-22 | `execution.md:154,226`; `trust-and-egress.md:643-645` | Slots reach the broker by `HTTPS_PROXY`, or by reverse endpoints with the tunnel unused for write hosts | Execution follows trust-and-egress; define `NO_PROXY` |
| FB3-23 | `operations.md:875`; `trust-and-egress.md:856` | The declaration example gives a stdio MCP server a secret in its environment; the server must never receive one | Remove the `env` secret |
| FB3-24 | `deploy/docker/README.md:24,28`; `data-platform.md:158,163-164` | README: shared `ao-agent`, and `ao-egress` holding the delivery worker. Spec: per-agent networks, `ao-brokered`, `ao-egress` for the broker only | Fix the README |
| FB3-25 | `docs/adr/0014-data-service-contract.md:6-7`; `technical-decisions.md:63`; `operations.md:692,703`; `data-platform.md:388,471-477,854` | Three different credential-kind lists; four listeners against three; token audience per listener against `aud=ao-data`; internal audience `ao-internal` against `broker` | One table, in data-platform |
| FB3-26 | `docs/adr/0012-data-engine-postgres-pgvector.md:3,5`; `operations.md:578` | The ADR keeps eight entry-point ports, "Applications add their own schemas" and "the ledger" inside the engine. The specs drop Application schemas and put the Ledger outside every database | Rewrite the paragraph (FB3-S22) |
| FB3-27 | `docs/architecture.md:120`; `operations.md:564`; `data-platform.md:798` | The Harness serves `/ready`, yet opens no inbound port and must pass a port scan | Say where readiness is exposed |
| FB3-28 | `docs/roadmap.md:5-15`; `trust-and-egress.md:1029`; `memory.md:771` | The roadmap says specs use the old numbering; none does, so its table mistranslates them. `memory.md:771` puts Objectives in M6 | Delete the table; fix the Memory line |
| FB3-29 | `docs/roadmap.md:60`; `orchestration-and-operators.md:1528,1555` | C24 follows M3 but needs a Slack-relayed approval, which is M4 | Split C24 or move it |
| FB3-30 | `docs/roadmap.md:25,62`; `memory.md:135` | The slice is two agents, or coder, reviewer and security | Choose |
| FB3-31 | `README.md:9`; `docs/roadmap.md:20,36`; `operations.md:1260` | "Design done" while M0.5 is open; a live "Depends on pending decision" marker; Open tables with no milestone (`memory.md:1054`, `data-platform.md:890`) | Fix the status; clear the marker |
| FB3-32 | `docs/architecture.md:135-142`; `operations.md:1330`; `memory.md:63,485,603,1003-1018`; `orchestration-and-operators.md:199` | `embedding` is top-level or under `memory`, and "operator-owned" yet in `agent.yaml`; three spellings of the briefing and stage switches; `triggers.sources` required but missing from the starting shape | One schema, in architecture |
| FB3-33 | `technical-decisions.md:95`; `execution.md:254,257` | `make check` is static, or runs the runner conformance suite and a wheel build | Decide |
| FB3-34 | `GLOSSARY.md:50,55`; `data-platform.md:64-65` | The glossary says avoid "connector" and "adapter", which the specs define as terms; it lets Extensions register Triggers | Add the terms; drop "Triggers" |
| FB3-35 | `orchestration-and-operators.md:1194-1199`; `trust-and-egress.md:340,470` | The approval view shows `external=ask` and ref `ao/issue-482`; the default is `external: never` and the branch pattern is `agent/` | Align the examples |
| FB3-36 | `docs/adr/0019-orchestrator-contract-and-operator-principals.md:3`; `orchestration-and-operators.md:559,570`; `data-platform.md:699` | "Retried until acknowledged" against a 72-hour window; erasure by a role `operator` that does not exist | Reword |
| FB3-37 | `trust-and-egress.md:656,675` | The git adapter streams without transforming; the broker scrubs relayed response bodies | Exempt the git adapter |

## 6. What could not be verified

- **Docker Desktop for macOS.** Whether `isolated` gateway mode exists and behaves as on Linux, and every Docker Desktop item the specs already tag. Needs the sandbox spike.
- **Compose recreate (FB3-08).** That changing a service's network list recreates the container. I rely on general Compose behaviour, not a test.
- **Working-tree sizes (FB3-02, FB3-10).** I used typical figures; the capacity model should measure the factory repositories.
- **GitHub redirect and pagination behaviour (FB3-14).** From general knowledge, not checked this session.
- **Vendor documentation.** The n8n, Kestra, Slack, CloudNativePG, `pg_textsearch` and Anthropic pricing claims in the specs were not re-read.
- **Default address pools.** The figure of 31 networks comes from secondary sources only.
- **Research documents.** I did not re-read `docs/research/` beyond `data-store-requirements.md`, or the round-1 critiques beyond the ledger's summary. The round-2 critiques I read as finding tables only.