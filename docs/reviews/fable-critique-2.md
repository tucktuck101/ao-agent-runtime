# Second adversarial design review (FB2)

## 1. Verdict

**The current design is not implementable as a coherent system, and it does not serve the use case ADR-0015 names as its justification.** The first-round fixes were adopted one finding at a time and never checked against each other or against the Software Factory target. Four results are fatal:

- **Trust saturates.** The adopted taint rules make every repository-touching Run `external`, which turns every Outcome delivery into an approval and hides Memory from every Run that reports.
- **Trust resets between agents.** The orchestrator re-submits one agent's output to the next under its own credential, so the trust model stops at the agent boundary.
- **The tool runner cannot do the job.** A no-network, Docker-only runner cannot clone, install, build or push, so the real work moves into the credential-holding Harness process.
- **Approvals are enforced in the wrong place.** The approval machinery sits in the data service while the credentials and the policy check stay in the runtime it was built to distrust.

Around these sit a per-agent data service whose original justification ADR-0015 removed, a backup design that contradicts its own Postgres topology, load targets that fail simple arithmetic, and a roadmap that validates the load-bearing integration last.

**Evidence base.** I read in full `GLOSSARY.md`, `docs/vision.md`, `docs/architecture.md`, `docs/roadmap.md`, every ADR, `docs/design/technical-decisions.md`, `docs/research/data-store-requirements.md`, `docs/reviews/rebuttal-ledger.md` and `docs/reviews/fable-critique.md`. I read the findings table and CX-01 to CX-08 of `codex-critique.md`. The research reports were searched for evidence, not read end to end.

`[V]` means checked against a primary source or the repo. `[I]` means inferred from the documents. Short paths: `ledger` = `docs/reviews/rebuttal-ledger.md`, `adr/NNNN` = `docs/adr/`, `TD` = `docs/design/technical-decisions.md`, `req` = `docs/research/data-store-requirements.md`, `aoa` = `docs/research/always-on-agents.md`.

## 2. Findings table

| ID | Sev | Area | Claim attacked | Failure scenario | Suggested fix |
|---|---|---|---|---|---|
| FB2-01 | Critical | Trust | `ledger:16,17,39`; `adr/0015:3,8`; `architecture.md:118,126-127` | Every Run that touches a repo becomes `external`; its Outcome delivery needs approval; external Memory is shown to no Run that reports. | Gate at credentialed sinks and destination allowlists, not a scalar taint; make approvals per day a design target. |
| FB2-02 | Critical | Trust | `adr/0015:8,15`; `ledger:13,115` | An injected Outcome from agent A is re-submitted by n8n to agent B under n8n's credential and stamped trusted. | Trust ceiling per ingress credential; `declared_trust` that can only lower; signed provenance on Outcomes. |
| FB2-03 | Critical | Isolation / fit | `ledger:116`; `adr/0008:3,14`; `roadmap.md:9`; `adr/0015:3` | The runner cannot `git fetch`, install dependencies or push; Extensions do it in-process on attacker-controlled repo content. | Credential-injecting git and registry proxy as a prerequisite; decide where stdio MCP servers run. |
| FB2-04 | Critical | Security architecture | `ledger:13`; `roadmap.md:9`; `architecture.md:72,74` | A compromised Harness calls GitHub with the token in its environment; no Human request is ever created. | Put effect credentials behind a broker that requires a consumed approval, or drop the claim. |
| FB2-05 | Major | Over-engineering | `adr/0015:9`; `adr/0013:9-10`; `ledger:97,117`; `TD:45-59` | 61 containers for 20 agents, each data service with its own keys, certificates, grants and RLS, guarding one client. | One control-plane service routing by credential, or direct per-agent roles; delete JWT exchange, `grants.yaml` and RLS. |
| FB2-06 | Major | Ingress | `ledger:115`; `adr/0015:8`; `architecture.md:73`; `roadmap.md:11` | The service holding DB credentials and the operator API becomes the public webhook surface; Extension Channels have no authenticated ingress. | Separate listeners and networks per audience; split Channel ingress auth from rendering; name the delivery worker. |
| FB2-07 | Major | Backup / restore | `ledger:111`; `adr/0015:9`; `req:122,152` | Per-agent checkpoint restore is impossible on a shared cluster; post-checkpoint effects are repeated after restore. | One cluster per agent or fleet-wide restore; point-in-time recovery; keep dedup keys and fire records outside the DB. |
| FB2-08 | Major | Capacity | `adr/0015:5,10`; `architecture.md:99-100`; `roadmap.md:8,14` | Targets need 3.5 s per model call, about $1,000 a day per agent, and exceed the provider's Start-tier limits. | Derive targets from the factory workload; add cost and rate-limit rows; add a shared provider limiter. |
| FB2-09 | Major | Topology | `adr/0015:9,16,17`; `adr/0002:3`; `TD:111` | One agent fills the shared volume and stops all 20; pools exceed `max_connections`; nobody owns the server. | One cluster per agent, or a platform repo that owns Postgres, a pooler and per-agent tablespaces. |
| FB2-10 | Major | Tool runner | `ledger:12,14,116`; `roadmap.md:8-9` | Per-Run mount isolation needs a privilege or daemon access the conditions forbid; orphaned tools survive a Harness crash. | Static slot pool with per-slot volume and uid; kill process groups on connection loss; choose the Kubernetes transport. |
| FB2-11 | Major | Workspace | `architecture.md:62`; `req:122-123`; `adr/0015:7`; `ledger:17` | 5,000 never-pruned areas a day fill the disk, or a shared checkout voids sibling isolation and is tainted for good. | Declared persistent areas with trust labels, plus per-Run scratch with a TTL. |
| FB2-12 | Major | Orchestration | `adr/0015:8,15`; `architecture.md:69,73`; `GLOSSARY.md:75-76` | Coalesced Triggers yield one Outcome for three waiting branches; n8n must parse prose; artefacts cannot move. | Correlation ID, exactly one terminal callback, structured Outcome schema, artefact export. |
| FB2-13 | Major | Concurrency | `ledger:15,35,101`; `TD:66`; `adr/0015:6-7` | A six-minute event-loop stall expires four leases; the same process re-claims them and kills its own Runs. | Owner is a process incarnation; no wall-clock expiry or heartbeat. |
| FB2-14 | Major | Recovery | `adr/0007:3`; `adr/0015:6` | One poison Work item crashes the process N times and fails up to 3N innocent Work items. | Resume suspects serially after an unclean exit; count only solo crashes. |
| FB2-15 | Major | Operator identity | `ledger:13,115`; `architecture.md:75`; `GLOSSARY.md:51-52` | The approver recorded is n8n's service credential; a user in a chat cannot answer a question. | Individual operator principals, scoped service roles, a user-answerable request kind. |
| FB2-16 | Major | Trust | `architecture.md:65,76`; `req:84,86`; `adr/0010:3` | A tainted Run writes an instruction into an Objective checklist shown to every later Run. | Stamp checklist entries with the writer's trust; review runtime-created Objectives. |
| FB2-17 | Major | Memory / data | `roadmap.md:15`; `ledger:27`; `adr/0012:5`; `adr/0015:10` | No BM25 extension is in CloudNativePG's supported set; partitioned BM25 scores are not comparable. | Choose the extension in M0.5 or rename Stage A; state that archived partitions are not searchable. |
| FB2-18 | Major | Memory evaluation | `roadmap.md:15,17`; `ledger:114`; `adr/0015:10,22` | The replay set "from real Sessions" cannot exist before M7; stages B to D are built before any gate can fail. | Run the factory slice on Stage A first; gate on marginal gain; define the archival rule. |
| FB2-19 | Major | Roadmap | `roadmap.md:3,8-17`; `ledger:115,118` | `ao deploy` arrives in M4.5 but M1 needs a provisioned database; secret scrubbing is in no milestone. | Reorder: threat model, spike, walking skeleton with the orchestrator; add exit criteria to M0.5. |
| FB2-20 | Major | Erasure | `ledger:111,118`; `req:23,123`; `adr/0015:8,10` | Erased data stays in n8n's execution store, workspace files, archived partitions and the erasure ledger. | Complete the inventory; hash ledger keys; define the archive rewrite. |
| FB2-21 | Minor | Boundary | `ledger:43` | A server-side Application plugin shares a process with the operator API and signing keys; a database role does not confine Python. | Drop server-side plugins. |
| FB2-22 | Minor | Queue | `ledger:21,51` | Items exempt behind a parked thread either grow without bound or fill the queue and reject unrelated Triggers. | A cap per Session, rejected at intake. |
| FB2-23 | Minor | Secrets | `ledger:31,118` | A pattern scrubber misses odd credentials and redacts commit SHAs the agent needs. | State it as best-effort; allowlist formats; keep credentials out of the workspace. |
| FB2-24 | Minor | Tool policy | `ledger:39` | An upstream MCP change makes every tool undeclared across 20 agents and starts an approval storm. | Pin MCP server versions; add a batch re-declaration command. |
| FB2-25 | Minor | Telemetry | `ledger:112` | `reference` gives content only through `ao inspect` against 20 endpoints, so operators choose `content`. | A read-only viewer endpoint, or admit `content` is the practical choice. |
| FB2-26 | Minor | Operability | `roadmap.md:9`; `ledger:117,118` | "TLS on every connection" in compose has no CA, issuance or rotation; expiry is a silent outage. | `ao deploy` issues from a local CA; add an expiry metric and alert. |
| FB2-27 | Minor | Testing | `ledger:43,116`; `architecture.md:80` | With no local runner and no in-memory fake, every meaningful test needs the compose stack. | Specify a test-only runner fake that production config cannot select. |

## 3. Detailed findings: Critical and Major

### FB2-01 (Critical): the adopted trust rules saturate to `external`

**Rules now in force.**
- Workspace content is external by default (`ledger:16`).
- Any Run with shell access to an area is tainted by it, and a trust drop changes policy mid-Run (`ledger:17`).
- Egress approval uses effective trust, and Outcome reports to outside recipients are egress (`ledger:39`).
- External Memory is shown only to Runs without external or egress tools (`ledger:17`).

**Why it fails.** `[I]` A Software Factory agent's first `bash` call in a repo makes the Run `external`. Its Outcome goes to the orchestrator (`adr/0015:8`), which is egress, so with `external: ask` (`architecture.md:118`) it parks for up to 24 hours and then denies (`:126-127`). Every Fact it writes is quarantined (`adr/0010:3`). The capability rule then hides those Facts from every Run that reports, which is all of them.

**Scenario.** Twenty agents at 50 Runs a day is 1,000 Human requests a day. At ADR-0015's ceiling it is 100,000. The operator sets the per-source bypass and marks tool results trusted, and the model is void.

**The research already said this.** Unattended products use "human review at the end rather than blocking approvals" (`aoa:266`).

**Fix.**
- Enforce at the credentialed sink (branch protection, proxy allowlist).
- Treat the configured orchestrator endpoint as an allowlisted destination whose payload carries a trust label.
- Put approvals per day in the capacity model.

### FB2-02 (Critical): trust ends at the agent boundary

**What the design says.** "The template provides no messaging between agents" (`adr/0015:8`). The cap on runtime-submitted Work items (`ledger:13`) exists only inside one agent. The operator API is "used… by an orchestrator" (`ledger:115`).

**Why it fails.** `[I]` Trust is stamped from the ingress credential. The orchestrator's credential is at least `user`, and by decision 5 may be operator.

**Scenario.** An attacker files an issue. The triage agent, correctly `external`, summarises it into a `report` Outcome. n8n passes that text into the coder agent's Trigger under its own credential. The coder Run is stamped trusted and has shell and push tools with no approval. The orchestrator is also a single credential store for 20 agents.

**Fix.**
- A trust ceiling per ingress credential, defaulting to `external` for machines.
- A `declared_trust` field that can only lower.
- Outcomes carry a provenance label signed by the data service.
- Separate intake and approval credentials.
- State that the orchestrator is inside the trusted computing base.

### FB2-03 (Critical): a no-network runner cannot do Software Factory work

**What the design says.** "Tools run only in the tool-runner container… no unsafe local mode" (`ledger:116`), with "no network, only the Run's workspace" (`roadmap.md:9`). The first use is DevSecOps (`adr/0015:3`).

**Why it fails.** `[I]` `git fetch`, `pip install`, `npm ci`, scanner database updates and `git push` all need the network. They move into Extension tools "inside the Harness process as trusted code" (`adr/0008:14`). The Harness must then mount the workspace and run git or installers over attacker-controlled content: hooks, `.gitattributes` filters, `setup.py`, postinstall scripts. That is code execution beside the provider key, MCP tokens and bootstrap secret, which is FB-01 again, by design.

**stdio MCP servers have no home.** `[I]` Spawned by the Harness they share its uid, environment and network. Spawned in the runner they have no network.

**The research prescribed the answer.** A git proxy with a scoped credential (`aoa:207`) and an egress proxy (`aoa:335`). ADR-0008 deferred both (`adr/0008:9`).

**Fix.** Make the proxy a prerequisite for the stated use case, add a proxy-only "build" runner profile, and give MCP servers their own container class.

### FB2-04 (Critical): approvals are enforced where the adversary is not

**What the fix did.** FB-02's fix moved answers to an operator surface "with credentials the runtime never holds" (`ledger:13`).

**Why it fails.** `[I]` The policy check that decides whether to ask runs in the Harness (`roadmap.md:9`). So does tool execution. The credentials are in its environment (`architecture.md:72`). A compromised Harness does not forge an answer. It skips the question and calls the API directly, leaving the audit log clean. If the Harness is intact, the model could never answer a Human request anyway.

**What the fix actually buys.** Audit integrity for approvals that happen, and nothing preventive.

**Fix.** Hold effect credentials in a broker that attaches them only against a consumed approval bound to the argument hash. Otherwise say plainly that approvals defend against the model, not the runtime, and remove the indirection.

### FB2-05 (Major): ADR-0015 removed the data service's justification and multiplied the service

- **Lost rationale.** ADR-0013 exists because a compromised runtime "could read every agent's data in a shared store" (`adr/0013:9`). ADR-0015 isolates by database (`adr/0015:9`), which a per-agent Postgres role gives for free.
- **No stated reason.** ADR-0015 gives none for "each agent has its own data service"; its rejected options cover only databases.
- **Cost.** Twenty agents means 20 Harnesses, 20 runners, 20 data services and one Postgres. Each data service has signing keys, a TLS certificate, an operator credential, a blob volume and migration state.
- **RLS.** `[I]` "Scopes inside one agent still need" row-level security (`ledger:97`), but the only principal is the runtime, which names the Run and so the scope.
- **Token exchange.** `[I]` Kept by `ledger:117`, with grants and revocation checked on every request (`ledger:37,48`). The JWT saves nothing over the secret on TLS.

**Fix.** Choose one of two shapes:
- A single control-plane service that maps a credential to a database.
- Per-agent roles with a few `SECURITY DEFINER` operations.

Either way delete `grants.yaml`, in-agent RLS and the `agent_id` columns.

### FB2-06 (Major): the private data layer becomes the public ingress

**Contradiction.** Intake runs "in the data service" (`ledger:115`). ADR-0015 says Triggers come "through each agent's HTTP Channel" (`adr/0015:8`), which is a FastAPI app in the Harness (`architecture.md:73`). `roadmap.md:11` lists both.

**Scenarios.** `[I]`
1. The service holding Postgres credentials, signing keys and the operator API takes 50 attacker-shaped requests a second on a listener the Harness can also reach. One missing route guard is a total bypass.
2. Extension Channels (`GLOSSARY.md:43-48`) such as a Slack socket or a mail poller run in the Harness. Their Triggers are either always `external` or stamped by the runtime.
3. The outbox has no named deliverer. If the Harness delivers, `failed` Outcomes and expiry alerts die with it. If the data service delivers, it needs arbitrary egress and Channel code.

**Fix.** One listener and network per audience, a declarative ingress-auth half for each Channel, and an explicit delivery worker with an allowlist.

### FB2-07 (Major): the backup decision contradicts the topology and repeats effects

- **Granularity.** `[V]` CloudNativePG recovery is "not performed in-place" and bootstraps a whole new cluster ([recovery docs](https://cloudnative-pg.io/docs/1.31/recovery/)). A per-agent "database snapshot… restores to checkpoints only" (`ledger:111`) on a shared server (`adr/0015:9`) means rewinding all 20 agents or using logical dumps.
- **Pause.** `[I]` A two-minute pause cannot quiesce 30-minute Runs (`architecture.md:99`) or copy a workspace "as large as the Application makes it" (`req:122`) without filesystem snapshots. "Give up and retry" becomes no backups.
- **Lost effects.** `[I]` The effect ledger was dropped. Work items accepted and finished after the checkpoint vanish along with their dedup keys and last-fired times. The orchestrator retries, `missed: run-once` re-fires, and the PR is merged or the mail sent twice.
- **Replay keys.** `[I]` The outside ledger replays approvals and promotions for rows the restored database no longer has, or whose IDs are reused.

**Fix.**
- Point-in-time recovery, with one cluster per agent.
- Dedup keys and fire records in the outside ledger.
- A post-restore reconciliation report for the orchestrator.

### FB2-08 (Major): the targets fail arithmetic and are not team-tier

- **Time.** Four slots give 345,600 slot-seconds a day. Dividing by 100,000 model calls leaves 3.46 s per call including tool time, at full utilisation. Dividing by 5,000 Runs leaves 69 s per Run.
- **Cost.** `[V]` Sonnet 4.6 costs $3 input, $0.30 cache read and $15 output per million tokens ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)). `[I]` Assuming 10k cached input and 500 output tokens, a call costs about $0.0105. That is about $1,050 a day per agent and $21,000 a day for 20. The default daily Budget is $20 (`architecture.md:100`), and the 10% memory floor is $2 for up to 5,000 extraction jobs.
- **Rate limits.** `[V]` Start tier for Sonnet 4.6 is 1,000 requests a minute ([rate limits](https://platform.claude.com/docs/en/api/rate-limits)). Twenty agents at target average 1,389. No shared limiter is designed.
- **Burst.** A 60-second burst of 50 Triggers a second is 3,000 Work items, or 14.4 hours of backlog at maximum throughput.
- **Storage.** 50–500 KB per Run (`req:34`) is 1.8–18 TB a year for 20 agents. The archive target is object storage, which no milestone delivers.
- **Verification.** `[I]` The load test uses the faux provider (`architecture.md:80`), so it measures Postgres and excludes the bottleneck.

**Fix.** Derive the numbers from pull requests per day, and state what gives way if the capacity model falsifies them.

### FB2-09 (Major): the shared Postgres server is the failure domain ADR-0015 rejected

- **Own argument.** ADR-0015 rejects a shared database because it "puts every agent in one failure domain" (`adr/0015:16`), then puts 20 databases on one server.
- **Vendor advice.** `[V]` CloudNativePG recommends "a single PostgreSQL cluster… to a single database" ([FAQ](https://cloudnative-pg.io/docs/1.31/faq/)).
- **Connections.** `[V]` `max_connections` defaults to 100 ([docs](https://www.postgresql.org/docs/18/runtime-config-connection.html)). Twenty pools plus listen and scheduler connections exceed it.
- **Disk.** `[I]` Postgres has no per-database quota, so one agent's Sessions fill the volume for all.
- **Coupling.** `[I]` Extension binaries and preload settings are per server. Twenty template-derived repos (`adr/0002:3`) each ship a data service that "refuses to start against a schema newer or older than it expects" (`TD:15`), so a pgvector or major-version upgrade is a coordinated 20-repo event.
- **Ownership.** Each repo's compose starts its own `postgres` (`TD:111`). No artefact owns the shared one.

**Fix.** One cluster per agent, or a platform repo with a pooler and per-agent tablespaces on separate volumes.

### FB2-10 (Major): the tool-runner conditions cannot all hold in compose

- **Conflict.** "Each execution sandbox mounts only the calling Run's workspace" (`ledger:14`) versus "unprivileged, with no… container-daemon access" (`ledger:14`).
- **Evidence.** `[V]` Docker's default seccomp profile allows `unshare`, `mount` and `setns` only with `CAP_SYS_ADMIN`, and masks `clone` namespace flags including `CLONE_NEWUSER` ([profile](https://github.com/moby/profiles/blob/main/seccomp/default.json), [docs](https://docs.docker.com/engine/security/seccomp)). An unprivileged runner cannot create per-execution mount namespaces.
- **Alternatives.** `[I]` Per-Run containers need the daemon socket, which is host root for the key-holding Harness. Static slots make "the Run's workspace" a reused slot.
- **Spike scope.** The M0.5 spike is scoped to "proving" isolation, not choosing among these.
- **Orphans.** `[I]` After a Harness crash the runner's subprocess keeps mutating the workspace while the restarted Run "checks" an `unknown` call.
- **Kubernetes.** `[I]` "A separate pod" plus "Unix-socket RPC" (`ledger:12`) needs same-node hostPath sharing or TCP, and TCP gives the no-network runner a network.

**Fix.** A static slot pool with per-slot volumes and uids, a kill on connection loss, and a chosen Kubernetes transport.

### FB2-11 (Major): the workspace model is undefined where the use case needs it

- **Never pruned.** "A workspace area per Run" (`architecture.md:62`) and "never pruned by the Harness" (`req:123`) give 5,000 directories a day until the quota (`req:122`) fails every Run. `[I]`
- **Fresh areas.** A fresh area per Run means a clone per Run, which is impossible offline (FB2-03).
- **Shared checkout.** Four concurrent Runs share one working tree, sibling isolation (`ledger:14`) is void, and the area is `external` for good (`ledger:17`).
- **Keyed threads.** A later Run in the same Session expects the earlier Run's files.

**Fix.** Declared persistent areas with trust labels and mount policy, per-Run scratch with a TTL, and a worktree per Run.

### FB2-12 (Major): there is no machine contract for the orchestrator

- **Intake breaks one-to-one.** Intake coalesces within a debounce window, returns 200 for duplicates and rejects when full (`architecture.md:69`). Queued items can expire by TTL (`ledger:51`), and restores block Work items (`ledger:111`). `[I]` Three Triggers for three pull requests coalesce into one Work item and one Outcome, and two workflow branches wait forever.
- **Outcomes are for people.** An Outcome is defined "from a person's point of view" with four kinds (`GLOSSARY.md:75-76`). The orchestrator must branch on a scan verdict by parsing prose.
- **Artefacts cannot move.** `[I]` Workspaces, blobs and databases are per agent, and the runner has no network.
- **Tested last.** The first test of all this is M7 (`roadmap.md:17`).

**Fix.** A correlation ID, exactly one terminal callback per accepted Trigger, a result schema, an artefact export path, and the two-agent slice straight after M2b.

### FB2-13 (Major): time-based leases in one process can only make it fight itself

**What survives.** Claim epochs and fencing remain "only within one process" (`ledger:101`), with a five-minute lease (`TD:66`) and a heartbeat (`ledger:15`). There are no replicas (`adr/0015:7`).

**Scenario.** `[I]` An in-process Extension call blocks the loop for six minutes. Whether the heartbeat lives on the loop or on a thread tied to a progress watchdog, the leases lapse. The same process re-claims all four items and gets 409 on the originals. It kills four tool subprocesses and leaves four `unknown` calls. No second claimant ever existed.

**Uncovered case.** The lease-suspension patch (`ledger:35`) covers data-service downtime, not a partition or a certificate failure.

**Fix.** A lease owner that is a process incarnation minted at token exchange, released when the next incarnation registers. Keep the epoch check and delete heartbeat and expiry.

### FB2-14 (Major): crash counts are not attributable with concurrent Runs

**What the design says.** "After N crashes the Work item is marked failed and raises a Human request" (`adr/0007:3`). Four Runs share a process (`adr/0015:6`).

**Scenario.** `[I]` Work item P kills the process through an out-of-memory tool result or a native crash. A, B and C are charged too. P returns "to the front of the queue", is re-claimed with three others, and crashes again. After N crashes P fails with up to 3N innocent Work items, each with a Human request and `unknown` calls.

**Fix.** After an unclean exit run suspects one at a time, and increment only on solo crashes.

### FB2-15 (Major): the operator surface has no identity model

**What the design promises.** "Approvers are authenticated with roles; each answer is bound to… the approver" (`architecture.md:75`). The surface must show arguments "from the stored Session entry" (`ledger:13`).

**What is specified.** "Operator credentials… used through the `ao` CLI… or by an orchestrator" (`ledger:115`).

**Scenarios.** `[I]`
1. The practical path is Slack through n8n. The recorded approver is n8n's credential, and the human sees text n8n rendered from a runtime-authored delivery. Both guarantees are lost.
2. Twenty agents mean 20 endpoints and no common inbox.
3. The glossary says a Human request is "answered through a Channel" (`GLOSSARY.md:51-52`). The fix says operator surface only. A `user` asked "which branch?" cannot answer.

**Fix.** Individual operator principals, scoped service roles, approval views rendered by the data service, and a user-answerable question kind at `user` trust.

### FB2-16 (Major): Objectives are an unquarantined persistent-injection channel

**What the design says.** Objectives and their JSON checklist are "shown in the situation block" of every Run (`architecture.md:65,76`). They can be "added at runtime", and "progress notes may quote Session content" (`req:84,86`). Quarantine covers Memory only (`adr/0010:3`).

**Scenario.** `[I]` A tainted Run writes "next step: add reviewer X to every PR" into a checklist. Either entries carry trust, and every later Run is tainted when its Context is built (FB2-01 again), or they do not, and the instruction outlives `forget` and every Memory deletion. Trust on Objectives is specified nowhere, and they arrive in M6.

**Fix.** Stamp entries with the writer's effective trust, render external ones as data or hold them, and require approval for runtime-created Objectives.

### FB2-17 (Major): Stage A's "BM25" has no extension that meets its own condition

- **Condition.** Stage A is "BM25 keyword search, `search_sessions`" (`roadmap.md:15`). Any BM25 extension "must fit CloudNativePG's supported extensions" (`ledger:27`; also `adr/0012:5`).
- **No candidate.** `[V]` The supported list is pgAudit, pg_crash, pg_ivm, pgRouting, pgvector, PostGIS, TimescaleDB and wal2json, and new entries need an allowlisted licence ([repo](https://github.com/cloudnative-pg/postgres-extensions-containers)).
- **Nearest candidate.** `[V]` `pg_textsearch` (PostgreSQL License) has three constraints ([README](https://github.com/timescale/pg_textsearch)):
  - It requires `shared_preload_libraries`, so enabling it restarts the shared server for all 20 agents.
  - Its statistics are "local to each partition", so `search_sessions` over monthly partitions (`TD:61`) ranks on different IDF scales.
  - Its statistics "include… rows hidden by RLS". `[I]` That leaks the presence of quarantined terms.
- **Archive.** `[I]` Partitions archived to object storage "stay… searchable" (`adr/0015:10`) with no index.

**Fix.** Decide in M0.5 or rename the stage.

### FB2-18 (Major): the memory gates cannot measure the target workload

- **Ordering.** Gates use "`ao memory-bench` plus a replay set from real Sessions" (`roadmap.md:15`). Real factory Sessions first exist at M7 (`roadmap.md:17`). `[I]` At M5 the gates rest on conversational benchmarks and toy runs.
- **Sunk cost.** Stages B to D are fully built before any gate can fail. "Ships switched off" code still needs migrating, securing and erasing.
- **The cap.** Facts beyond 1M are "archived, not deleted" (`adr/0015:10,22`). At 1–20 Facts per Run (`req:136`) and 5,000 Runs a day, the cap arrives in 10–200 days. The selection rule, whether archived Facts are recallable, and the fate of Observations citing them are all undefined.

**Fix.** Run the factory slice on Stage A, then gate each stage on marginal gain over it.

### FB2-19 (Major): the roadmap has dependency inversions

- **`ao deploy`.** It "provision[s] the database, run[s] migrations, and register[s] schedules" (`ledger:115`), yet lands in M4.5 (`roadmap.md:14`). M1 needs a provisioned database and M2b needs registered schedules.
- **Ingress before principals.** M2b stamps trust at an authenticated ingress before any principal model exists; that comes in M3.
- **Scrubbing.** Secret scrubbing "before the model sees them and before storage" (`ledger:118`) is in no milestone. Sessions are append-only from M1 and redaction arrives in M4.5.
- **Threat model.** It is the last and "short" item of M0.5, after the rewrite it should drive.
- **M0.5 itself.** It carries 46 findings' conditions, nine decisions, a capacity model and a spike. It has no exit criteria and ships nothing runnable, against `roadmap.md:3`.

**Fix.** Order the work as threat model, spike, then a walking skeleton that includes the orchestrator.

### FB2-20 (Major): the erasure inventory omits stores the architecture mandates

- **Orchestrator.** `[V]` n8n saves execution data on success by default and prunes after 14 days or 10,000 executions ([docs](https://docs.n8n.io/hosting/scaling/execution-data)). Every Trigger payload and Outcome sits there, yet payloads "must be deletable" (`req:23`).
- **Not in decision 8's exclusions (`ledger:118`).** `[I]`
  - Workspace files (`req:123`).
  - Partitions already archived to immutable objects (`adr/0015:10`).
  - The outside erasure ledger (`ledger:111`), which must hold the subject key to replay.
- **Index source.** Deletion ships in M4.5 and Entities in M5, so the "subject index" has only keywords.

**Fix.** Complete the inventory, hash ledger keys, and define the archive rewrite.

## 4. Internal contradictions

1. `adr/0015:8` (Triggers through the agent's HTTP Channel) vs `ledger:115` (intake in the data service) vs `architecture.md:73` (Channel in the Harness). `roadmap.md:11` lists both.
2. `ledger:116` ("tools run only in the tool-runner container") vs `adr/0008:14` and `architecture.md:71` (Python tools native, in-process).
3. `ledger:116` ("Docker always") vs `vision.md:145` (deployment portability) and `deploy/docker/README.md:22` ("nothing in `src/ao_harness/` depends on Docker").
4. `adr/0015:16` rejects a shared database as "one failure domain"; `adr/0015:9` adopts one shared server.
5. `adr/0015:17` rejects per-agent data layers for operating cost, then adopts N data services with no stated reason.
6. `adr/0011:13` (Memory shared between agents by opt-in) and `TD:53` ("shared scopes") vs `adr/0015:9` (a database per agent).
7. `TD:59` (`agent_id` on every table) and `ledger:50` (partition by agent, default partition) vs a database per agent.
8. `ledger:97` (RLS between scopes) vs a single runtime principal that names its own scope.
9. `GLOSSARY.md:51-52` (Human request answered through a Channel) vs `ledger:13,115` (operator surface only).
10. `ledger:115` (`ao deploy` provisions and registers) vs `roadmap.md:14` (M4.5), `:9` (M1 needs a database) and `:11` (schedules in M2b).
11. `adr/0013:3` and `deploy/docker/README.md:18` (Postgres reachable only by the data service) vs an operator CLI that provisions databases.
12. `architecture.md:62` (a workspace area per Run) vs `req:123` (never pruned by the Harness).
13. `ledger:111` (per-agent database checkpoints) vs `adr/0015:9` (one cluster, cluster-level recovery).
14. `ledger:39` (Outcome reports are egress) with `ledger:17` (external Memory only for Runs without egress) vs `adr/0015:8` (every Run reports out).
15. `adr/0015:5` (100,000 calls a day on four slots) vs `architecture.md:99-100` (30-minute Runs, $20 a day).
16. `adr/0015:10` (archive to object storage) vs `TD:70` ("S3-compatible later") with no milestone.
17. `roadmap.md:3` (every milestone ends runnable) vs `roadmap.md:8` (M0.5 is documents).
18. `ledger:96` ("choose the major version on its own merits") vs `TD:11,112`, which still pin 18 for the removed pgmq reason. M1 ships Postgres with the version undecided.
19. `ledger:101` (single process) vs `ledger:54` ("a replica on an inactive config version stops claiming") and `roadmap.md:11` (`SKIP LOCKED`). This is leftover fleet machinery.
20. `ledger:13` (operator-trust schedules fire outside the runtime) vs `GLOSSARY.md:43-44` (Extensions register schedules). An Extension schedule can never be operator-trust, and nothing says so.

## 5. What I could not verify

- **Runtime behaviour.** No code exists. Every scenario marked `[I]` is reasoned from the documents.
- **Docker Desktop on macOS.** I did not test uid separation on shared volumes or the runner's network isolation there.
- **Cost model.** The $0.0105 per call rests on my assumption of 10k cached input and 500 output tokens. Prices and limits are verified; the workload shape is not.
- **Vector memory.** I computed raw vector size (1M × 6 KB, from `req:136`). I did not measure HNSW size or recall latency.
- **Other BM25 extensions.** ParadeDB and VectorChord licences are from memory, not re-fetched. Only `pg_textsearch` and the CloudNativePG list were checked.
- **Per-database disk quotas.** Their absence in Postgres is background knowledge, not a cited source.
- **n8n behaviour under coalescing.** I verified retention defaults only. The stuck-branch scenario is inference.
- **In-process git exploitation.** This is a known class of attack (hooks, filters, config). I did not demonstrate it.
- **Maintainer intent** on who delivers the outbox, where stdio MCP servers run, and what the operator credential is. The documents are silent.
- **Not read in full.** The research reports (searched, with `aoa` §3.4, §4.4 and §6.2 read), `codex-critique.md` after CX-08's detail, and `.agents/skills/`.

**Checked and not attacked.**
- Dropping pgmq.
- Dropping application-level encryption.
- `metadata` as the telemetry default.
- The unique `(schedule_id, fire_time)` key.
- Human-in-the-loop before MCP.