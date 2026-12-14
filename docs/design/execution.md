# Execution: tool runner, Work items, recovery and Parked runs

Design for how a **Run** executes safely and survives failure inside one agent process. It closes the round-1 and round-2 findings listed at the end, under [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) (one process per agent, a few concurrent **Runs**, no replicas, external orchestrator) and [ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md) (the tool runner). Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md) or in [§0](#0-scope-and-vocabulary). Round-1 conditions are those recorded in the [rebuttal ledger](../reviews/rebuttal-ledger.md); round-2 findings are in [codex-critique-2.md](../reviews/codex-critique-2.md) (CX2-) and [fable-critique-2.md](../reviews/fable-critique-2.md) (FB2-).

Nothing here is implemented. Numbers marked *proposal* are defaults to be confirmed by the capacity model; nothing else in the document depends on their values. Statements marked **[INFERENCE]** are not verified against a primary source and are named acceptance tests for the M0.5 sandbox spike ([§8](#8-acceptance-tests-and-verification-plan)).

The maintainer has since decided four things that this document applies: (1) the workspace model: persistent **areas** plus per-Run **scratch** ([§2](#2-workspace-persistent-areas-and-scratch)); (2) egress: the tool runner's only network route is the credential **broker** in the data platform, and stdio MCP servers run in their own sandboxed containers under the same rule ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)); (3) capacity per agent: up to 500 Runs a day, about 20 model calls per Run, 10,000 model calls a day, up to 4 concurrent Runs, bursts of 10 Triggers a second, up to 20 agents per platform ([§4.8](#48-capacity-at-the-decided-targets)); (4) topology A: one data service routing by agent credential, one Postgres with a database per agent behind PgBouncer ([data-platform.md](data-platform.md)). Trust, approvals and the broker's policy are in [trust-and-egress.md](trust-and-egress.md); the machine contract (correlation IDs, the **Result**), operator principals and the **Human request** kinds are in [orchestration-and-operators.md](orchestration-and-operators.md). This document references them and does not repeat them. What remains open is in [§11.2](#112-still-open).

## Contents

0. [Scope and vocabulary](#0-scope-and-vocabulary)
1. [Tool runner](#1-tool-runner)
2. [Workspace: persistent areas and scratch](#2-workspace-persistent-areas-and-scratch)
3. [Work items, ownership and fencing](#3-work-items-ownership-and-fencing)
4. [Admission and concurrency](#4-admission-and-concurrency)
5. [Recovery](#5-recovery)
6. [Parked runs](#6-parked-runs)
7. [Parameters](#7-parameters)
8. [Acceptance tests and verification plan](#8-acceptance-tests-and-verification-plan)
9. [External facts relied on](#9-external-facts-relied-on)
10. [Findings closed](#10-findings-closed)
11. [Decisions applied and remaining open items](#11-decisions-applied-and-remaining-open-items)

---

## 0. Scope and vocabulary

**In scope:** the executor for untrusted process and file execution; its workspace (persistent areas and per-Run scratch) and its egress route to the broker; stdio MCP hosts; the Work-item state machine, ownership, fencing and admission inside one agent; restart recovery; Parked runs and their resource bounds.

**Out of scope (owned elsewhere):** trust computation, approval binding, and the credential broker with its allowlists and policy ([trust-and-egress.md](trust-and-egress.md)); the data platform, meaning one data service routing by agent credential to a database per agent behind PgBouncer ([data-platform.md](data-platform.md)); Budget accounting formulae; intake rules, schedules and delivery; backup and restore; erasure; telemetry. "The Data layer" in this document is that data service as one agent sees it. Where this document needs something from one of these, it names the interface it requires.

New terms. The glossary carries **Incarnation**, **Epoch**, **Suspect**, **Tool runner**, **Slot**, **Workspace area**, **Scratch area** and **Broker**; this document uses "area" and "scratch" for the last two, and **Supervisor** and **Workspace identity** only here:

| Term | Meaning |
|---|---|
| **Incarnation** | One life of the Harness process, from its registration with the Data layer until it exits. Identified by a monotonically increasing integer `incarnation_id` minted by the Data layer. The owner of a running Work item is an incarnation, not a wall-clock lease. |
| **Epoch** | A per-Work-item monotonically increasing integer. Every run-scoped write carries the epoch it was authorised under; any change of ownership increments it. |
| **Tool runner** | The container (one per **slot**) that executes every untrusted process or file operation a tool performs. It holds no credentials and no Harness code, and its only network route is the link to the credential **broker** ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)). It replaces "the Harness subprocess" of the earlier design ([ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md)); the glossary's **Runtime environment** names the Harness container and the tool runner as separate environments. |
| **Slot** | One tool-runner container with its own **scratch** volume, its own control volume and its own link to the broker. The deploy-time set of **areas** is mounted in every slot (or in the slots an area is pinned to), but a tool process can enter only the areas its Run is attached to ([§2.3](#23-mounting-and-gating-areas)). A **Run** is bound to exactly one slot while it executes tools. |
| **Supervisor** | The single trusted process inside a slot (PID 1's child), which serves the control protocol and starts tool processes under the slot's unprivileged uid. |
| **Workspace identity** | `(id, incarnation, gen)` of a scratch tree or an area, stored by the supervisor in a root-owned file inside the volume and recorded by the Data layer at every attach ([§5.5](#55-workspace-identity-and-incarnation-check)). |
| **Suspect** | A Work item that was running when an incarnation died uncleanly and has not yet survived a solo resumption ([§5.2](#52-suspects-serial-probation-and-solo-crash-counting-fb2-14)). |
| **Area** (glossary: **Workspace area**) | A persistent workspace directory declared per agent in `agent.yaml` (for example `repos/main`): long-lived clones and caches. Attached to a Run on demand, one writer at a time, with provenance recorded per area ([§2](#2-workspace-persistent-areas-and-scratch)). |
| **Scratch** (glossary: **Scratch area**) | The per-Run workspace: empty at the start of each Run, deleted after it, with the content kept as an archive for 24 hours ([§2.5](#25-scratch-empty-at-start-deleted-after-kept-24-hours)). |
| **Broker** | The credential-injecting proxy in the data platform. The tool runner's only network route; it applies the agent's destination allowlist and attaches credentials, so neither the runner nor the Harness holds an effect credential. Specified in [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker); [§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2) states what this document requires of it, and trust-and-egress.md confirms it. |

---

## 1. Tool runner

### 1.1 Execution classes and the narrowed "no network" invariant (CX2-09)

The universal sentence "tools run only in the tool-runner container" (maintainer decision 6) is narrowed. There are three executor classes, and the boundary between them is part of the design.

| Class | Where it runs | What it is | Network | Effect credentials |
|---|---|---|---|---|
| **R, untrusted process and file execution** | A slot container | `bash`, `read`, `write`, `edit` and any other tool that spawns a process or opens a workspace file; `done_when` commands; scripts shipped in skills; scratch import and export ([§6.8](#68-the-workspace-of-a-parked-run)) | **Only the broker route** ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)), to destinations on the agent's allowlist, when the Run's egress profile is `broker`; nothing otherwise | **None.** The broker injects them |
| **M, stdio MCP servers** | One MCP-host container per declared server: the runner image family, the same supervisor and the same hardening as a slot, with no scratch and no area | The server process the Harness would otherwise have spawned itself | The same broker route, with the server's own identity and allowlist | **None.** The broker injects them |
| **H, trusted Harness-side tools** | The Harness process | Memory tools (`remember`, `forget`, `recall`, `reflect`, `search_sessions`), Human-request, Objective and schedule tools, `submit_result` and `publish_artefact`, Channel send (an outbox write: the delivery worker sends it), the web tool stubs ("under development", [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)), MCP client calls over HTTP or SSE, Python **Extension** tools | Only through the clients in the table below | Not held. What the Harness does hold (data-layer token, model provider key, embedding and OTLP keys) is listed in [trust-and-egress.md §0.5](trust-and-egress.md#05-what-a-compromised-harness-can-and-cannot-do) |

The invariant that now holds, and the only one claimed, is:

> **No process or file operation that a tool performs on content from a Run has direct network access. Its only route is the link to the credential broker, which applies the agent's destination allowlist and injects credentials. Every other network connection of the agent is made by a Harness-side client from the closed list below.**

Trusted network clients of the Harness process (closed list; adding a client is a design change recorded here, not a configuration option):

| # | Client | Peer | Credential | Configured by |
|---|---|---|---|---|
| N1 | Data-layer HTTP client | the data platform's data service, which routes by agent credential ([data-platform.md](data-platform.md), [ADR-0014](../adr/0014-data-service-contract.md)); direct, on the internal network | short-lived token from the bootstrap secret | deploy descriptor |
| N2 | LLM provider adapters | provider API, through the broker's tunnel listener (route profile `broker_tunnel`, the default) or directly (`direct`, an explicit deployment choice; [trust-and-egress.md §5.11](trust-and-egress.md#511-harness-egress-confinement)) | provider key (env var) | `agent.yaml` `model:` |
| N3 | Embedding client | an OpenAI-compatible endpoint, if configured; same route as N2 | key (env var) | `agent.yaml` |
| N4 | OTLP exporter | the configured collector; same route as N2 | optional | `agent.yaml` `telemetry:` |
| N5 | MCP clients, HTTP and SSE transports | servers named in `tools.mcp_servers`, through the broker's `mcp-http` adapter. Stdio servers are class M and are reached through N7 | none held; injected by the broker ([trust-and-egress.md §6.5](trust-and-egress.md#65-remote-mcp-servers-through-the-broker)) | `agent.yaml` |
| N6 | Extension code | anything it opens; under `broker_tunnel` its only route is the broker's tunnel listener, and it receives a broker client, not secrets | none held; Application's responsibility for anything it brings itself | `agent/extensions/` |
| N7 | Runner and MCP-host control client | slot and MCP-host supervisors only (Unix socket; in Kubernetes, mTLS TCP) | peer identity ([§1.7](#17-transport)) | deploy descriptor |

N6 is trusted in-process code and is outside any guarantee made here. The boundary claim of [ADR-0018](../adr/0018-one-data-platform-per-factory.md) and the "no general internet access" claim of [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md) hold for it only through the route profile: under `broker_tunnel` it has no route except the broker's. The link from a runner or an MCP host to the broker is not a Harness client; it is the class R and M route governed by [§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2).

**The Harness has no inbound listener and no Channel adapter.** Inbound Channels are adapters in the ingress gateway or connector containers, and every outbound delivery is made by the delivery worker ([data-platform.md §3](data-platform.md#3-ingress-separation)). An Extension may register delivery templates (data), never inbound or outbound network code in the Harness.

**Decision 2 applied.** Git, package registries and the orchestrator callback are reached by tools in a slot through the broker, with credentials injected there; nothing network-capable moves into the Harness, and stdio MCP servers no longer share the Harness's uid, environment or network.

### 1.2 Threat boundary

In scope: a prompt-injected model driving tools; hostile file contents; hostile subprocess behaviour (fork bombs, double-forking daemons, symlink and `/proc` traversal, same-host sockets, descriptor inheritance); an unprivileged-uid kernel-feature attack surface reduced by Docker's default seccomp profile.
Out of scope: a kernel or container-runtime escape; a compromised Harness (it holds provider keys, but no effect credential: those are held by the broker, decision 2); Extension code.

### 1.3 Docker shape: static slot pool with area gates

**Why a static pool.** Creating a mount namespace per Run needs either `CAP_SYS_ADMIN` or a user namespace. Docker's default seccomp profile denies `clone`/`clone3` with any namespace flag, `unshare`, `setns` and `mount` unless the container has `CAP_SYS_ADMIN` (verified against [`default.json`](https://github.com/moby/profiles/blob/main/seccomp/default.json): the `clone` mask 0x7E020000 includes `CLONE_NEWUSER`, and `unshare`, `setns`, `mount`, `umount2` sit in the `CAP_SYS_ADMIN`-gated group). A per-Run container would instead need the Docker socket, which is host root in the hands of the process holding the provider keys. Neither is acceptable (FB2-10). So "mounted into a Run's slot on demand" (decision 1) is realised without run-time mounting:

* The Compose file contains **S + B slot services** (`S = max_concurrent_runs`, `B = max_borrow`, [§4.5](#45-controls-outside-run-slots-borrowed-capacity-cx-14-fb-22)), `tool-runner-0 … tool-runner-(S+B-1)`.
* Each slot mounts **its own** scratch volume `scratch-N` and control volume `ctl-N`. A sibling's scratch is never mounted, so a tool has no path to another Run's scratch.
* **Persistent areas** are shared by definition. Each declared area is a named volume mounted in every slot (or only in the slots it is *pinned* to), mounted twice there, read-write and read-only, behind permission gates that only a Run attached to that area, in that mode, can pass ([§2.3](#23-mounting-and-gating-areas)). So the CX-02 condition "each sandbox mounts only the calling Run's workspace, never siblings'" holds literally for scratch, and for areas it holds as *reachable only by an attached Run*. An area that must not even be mounted in a slot that does not need it is pinned.
* `max_concurrent_runs` and the area list are deploy-time quantities: `ao deploy` generates the slot services and volumes from `agent.yaml`, and the Harness refuses to start if it finds fewer healthy slots than `S`. Adding an area is a redeploy of the slot services.

Per-slot container configuration (Compose keys; Kubernetes equivalents in [§1.7](#17-transport)):

| Setting | Value | Reason |
|---|---|---|
| Network | profile `broker` (default when the agent declares any allowed destination): its own network `egress-<agent>-<N>` with `internal: true`, shared only with the broker. Profile `none` (no destination declared): `network_mode: none` | [§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2); `none` leaves only a loopback device ([Docker none driver](https://docs.docker.com/engine/network/drivers/none/)) |
| `privileged`, `devices`, `pid`/`ipc`/`uts`/`network` host modes, Docker socket, any `/dev` bind | absent. Enforced by the supervisor self-check | CX-02 condition: no host namespaces, devices or daemon access |
| `cap_drop` / `cap_add` | `ALL` / `SETUID`, `SETGID` only | Strictly fewer than Docker's default set, which also holds `CHOWN`, `DAC_OVERRIDE`, `KILL`, `NET_RAW`, `SYS_CHROOT` and more ([moby defaults](https://github.com/moby/moby/blob/master/oci/caps/defaults.go)). `SETUID` starts tool processes under another uid and `SETGID` sets their gate groups (§1.4, §2.3). Without `NET_RAW` a tool cannot forge source addresses toward the broker |
| `security_opt` | `no-new-privileges:true`; Docker's default seccomp profile, unchanged | Default profile already denies namespace creation and `mount` without `CAP_SYS_ADMIN`, and allows `setresuid`, `setgroups`, `landlock_*` and `openat2` |
| `read_only` | `true` (root filesystem) | Tools cannot modify the image |
| `init` | `true` | Reaps zombies, forwards signals |
| `pids_limit`, `mem_limit`, `cpus`, `ulimits.nofile` | set per slot | CX-02/FB-01: PID, CPU and memory limits |
| `stop_grace_period` | ≥ `shutdown_grace` of the Harness | §3.5 |
| `tmpfs` | `/areas` (1 MiB) | Holds the area gate directories ([§2.3](#23-mounting-and-gating-areas)) |
| Volumes | `scratch-N` at `/scratch`; `ctl-N` at `/ctl`; each area volume twice under `/areas` (§2.3); optional read-only `agent/` at `/agent` | `agent/` is **not mounted by default**; only `:ro` is accepted, never writable (FB-01 condition) |
| Image | `tool-runner`: toolchain plus the supervisor; contains no `ao_harness` code, no `agent/` tree, no secrets | Nothing for a tool to steal |

Named volumes only; never host bind mounts for scratch, area and control volumes. With Docker Desktop on macOS the volume's mountpoint is inside Docker's Linux VM, not the host filesystem ([Docker docs](https://docs.docker.com/guides/docker-concepts/running-containers/sharing-local-files)), so uid and mode semantics are those of an ordinary Linux filesystem. A bind mount from the macOS host goes through the file-sharing layer, where uid-based isolation cannot be assumed, and is rejected by the self-check. Developers reach workspace content through `ao workspace export` (runner RPC, [§1.4](#14-supervisor-and-control-protocol)). **[INFERENCE]**: verified for Linux semantics, not yet on Docker Desktop; acceptance test S12.

Uid plan (illustrative values, fixed in the image):

| Principal | Uid / gid | Notes |
|---|---|---|
| Supervisor | 0 / 0 with caps `SETUID`, `SETGID` only; effective gid `G_ctl` while creating the socket | Dumpable off (`PR_SET_DUMPABLE 0`) |
| Tool processes | `T` / `T`, the same for every slot and every Run of the agent; supplementary groups only the gate groups of the Run's attachments ([§2.3](#23-mounting-and-gating-areas)); no capabilities; `NO_NEW_PRIVS` | One uid per agent, so a file in a persistent area has one owner whichever slot wrote it: `git`'s ownership check and `chmod` keep working across slots. A shared uid is safe because slots are separate containers (private PID namespaces) and scratch volumes are never shared; what separates one Run's data from another's is the volume and the gate groups, not the uid |
| Harness container | e.g. 10001 with group `G_ctl` | The only non-root principal that can traverse `/ctl` |

Rootless Docker or `userns-remap` change nothing in this design (container root maps to an unprivileged host uid) and are recommended where available.

### 1.4 Supervisor and control protocol

**Self-check (fail closed).** At start, and again at every `hello`, the supervisor verifies and reports each item. Any failure sets `ready=false` with the reason; the supervisor then rejects every operation except `hello` and `selftest`:

1. Own capabilities are exactly `{SETUID, SETGID}`; `NoNewPrivs: 1`; seccomp mode 2 (from `/proc/self/status`).
2. `/proc/self/mountinfo` contains only the allowed mounts: root read-only; `/scratch` read-write; `/areas` as `tmpfs`; for each area placed in this slot, `/areas/rw/<id>/v` read-write and `/areas/ro/<id>/v` **read-only**; `/ctl` read-write; optional `/agent` **read-only**; standard `/proc`, `/dev`, `/sys` (read-only). A writable `/agent`, a bind mount outside the allow-list, an area mounted where it is not placed, or a Docker socket path fails the check.
3. The network matches the profile. `none`: only the loopback interface (`/sys/class/net`). `broker`: exactly one non-loopback interface, and connection attempts to a public address, the host gateway, the subnets of other slots, the cloud metadata address and an external DNS name must all fail, while the broker answers an identity probe naming this agent and slot ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)). In Kubernetes the same probes run on the pod network.
4. cgroup limits are set (`pids.max`, `memory.max` not `max`).
5. Permissions, tried as uid `T` with **no** supplementary groups in a forked helper: `/ctl`, its socket, every directory under `/areas/rw` and `/areas/ro` are inaccessible; `/scratch/.ao` and each area's `.ao` are not writable.
6. Every identity file (scratch and each area) is present and well-formed, or the volume is empty and is initialised ([§5.5](#55-workspace-identity-and-incarnation-check)).

**Isolation of the control channel from tools (CX-02 condition 3; FB-01 condition 2).** The socket lives in `/ctl/s/runner.sock` on a volume that exists for this purpose and is mounted only in this slot and in the Harness container. The supervisor creates `/ctl/s` and the socket while its effective gid is `G_ctl` (needs only `SETGID`, no `CHOWN`), mode `0750`/`0660`. Tool processes run as `T` without `G_ctl`, so they cannot traverse the directory (a lookup without search permission fails with `EACCES`, [path_resolution(7)](https://man7.org/linux/man-pages/man7/path_resolution.7.html)), and on Linux connecting to a stream socket also requires write permission on the socket file ([unix(7)](https://man7.org/linux/man-pages/man7/unix.7.html)). On accept the supervisor additionally checks `SO_PEERCRED` and refuses any peer whose gid is not `G_ctl`. The runner is server only: it never connects to anything. The control-volume contents are never visible to tool processes.

**Process visibility.** Slot containers have a private PID namespace. A tool can read world-readable `/proc/<pid>/` files of the supervisor but not its `environ`, `fd`, `mem` or `maps` (different uid, not dumpable, no `CAP_SYS_PTRACE`). **[INFERENCE]**: acceptance test S1.

**Operations.** Length-prefixed frames, one in-flight request id per call, streamed output, backpressure by window; the wire encoding is an implementation choice. Every operation except `hello` and `sweep` is scoped to a bind and carries `(incarnation_id, run_id, epoch)`.

| Operation | Effect |
|---|---|
| `hello{incarnation_id}` | Supervisor persists `max_incarnation` in `/ctl`. A lower value is refused; a higher value **supersedes** the previous controller: its connection is closed and all tool processes are swept (§1.6) before the reply. Returns build digest, self-check report, slot state `{idle\|held, bound_run, scratch identity, area identities, quiesced}`. |
| `bind{run_id, epoch, scratch{expect?}, areas[{area_id, mode, expect{incarnation, gen}}], egress, quotas}` | Slot must be `idle` (wiped) or `held` by the same `run_id`. Verifies the expectation of the scratch (resume only) and of **every** area against their `.ao/identity` files; increments `gen`s; creates the model-visible links `/areas/<name>` for the attached areas and mode; fixes the group list for tool processes (§2.3); sets the egress profile; returns the identities. A mismatch returns `identity_mismatch{which}` and changes nothing. |
| `exec{call_id, argv or shell, cwd, env_extra, stdin?, deadline, out_cap}` | Starts a process in a new session under uid `T` with the Run's gate groups, constructed environment (below), `close_range` on all inherited descriptors. **Deadline is enforced by the supervisor, not the Harness.** Output beyond `out_cap` is drained and discarded with a `truncated` flag. `call_id` is idempotent within a bind: a repeated id returns the recorded result or attaches to the running call; it never starts a second process. |
| `fs.read`, `fs.write`, `fs.stat`, `fs.list`, `fs.remove` | Executed by a short-lived helper process under `T` with the Run's gate groups. A path resolves beneath one root: `/scratch/work` or an attached area's data directory, with `openat2(RESOLVE_BENEATH \| RESOLVE_NO_MAGICLINKS)`, so a symlink or `..` that leaves that root fails, including a symlink from scratch into an area the Run is not attached to ([openat2(2)](https://man7.org/linux/man-pages/man2/openat2.2.html)). Size caps per call. |
| `signal{call_id, sig}` | Delivers a signal to that call's process group. |
| `unbind{mode}` | `wipe`: sweep, `syncfs` each read-write area, remove the `/areas/<name>` links, delete all of `/scratch/work` as `T`, slot becomes `idle`. `hold`: sweep, `syncfs`, keep scratch, slot stays `held`. `export`: sweep, `syncfs`, stream a tar of `/scratch/work` (created by a helper under `T`), then `wipe` on `ack`. Areas are never touched beyond `syncfs`. Reports bytes used per attached area. |
| `import{run_id, stream, sha256}` | Scratch only, into an `idle` slot, extracted by a helper under `T` with `--no-same-owner`; then `bind` as usual. |
| `sweep` | §1.6. |
| `quiesce{timeout, mode: drain \| freeze}` / `unquiesce` | Stops accepting `exec` and `fs.write`. `drain` waits for running calls up to `timeout`; a call still running then leaves the slot `quiesced: false`, and the checkpoint records the slot as `crash-consistent`. `freeze` instead sends `SIGSTOP` to every tool process (`kill(-1, SIGSTOP)` from a helper under `T`, the mechanism of §1.6) and stops the call deadline clocks, then reports `quiesced`, so a 30-minute tool call neither delays the checkpoint nor is killed by it; `unquiesce` sends `SIGCONT` and restarts the clocks. Interface for the fleet checkpoint ([data-platform.md §5.2](data-platform.md#52-the-fleet-checkpoint-a-bounded-pause-that-does-not-copy-the-database)), which quiesces every slot before it captures scratch and area volumes. Acceptance test S21 |

**Environment of a tool process.** Built from scratch: `PATH`, `HOME=/scratch/work`, `TMPDIR=/scratch/work/.tmp`, `LANG`, `TERM=dumb`, plus, when the Run's egress profile is `broker`, `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` pointing at the broker address on this slot's own network (addresses, not secrets), plus literal, non-secret values the Application declares under `runner.env`. The Harness's environment is never read or forwarded. No credential reaches a runner: git, registry and similar credentials are attached by the broker ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)).

**Resource and quota.** Process, CPU and memory limits are container limits. Workspace size limits are in [§2.6](#26-size-limits).

### 1.5 Slot state machine and workspace binding

```mermaid
stateDiagram-v2
    [*] --> Unready: container start
    Unready --> Idle: self-check ok, scratch wiped or fresh
    Unready --> Held: self-check ok, scratch holds a bound Run
    Idle --> Bound: bind(run)
    Held --> Bound: bind(same run, identities match)
    Held --> Blocked: bind(identity mismatch)
    Bound --> Held: connection lost / unbind(hold) / sweep after crash
    Bound --> Idle: unbind(wipe)
    Bound --> Idle: unbind(export) then ack
    Idle --> Unready: self-check fails
    Held --> Unready: self-check fails
```

* A slot is `Held` for a Run in states `running`, `cancelling`, or `resumable` after a crash, drain or outage ([§3.2](#32-work-item-state-machine)). Held slots are bounded by `S + B` because each came from a running Run.
* A **parked** Run does not hold a slot: its scratch is exported to a blob and the slot is wiped ([§6.8](#68-the-workspace-of-a-parked-run)); its area attachments are released unless the area says `park: hold`.
* Scratch of a previous Run is never visible to the next: `wipe` precedes `idle`, and `bind` refuses a non-idle slot of another Run. Areas are persistent by design; what a Run can see of them is decided by its attachments (§2.4).
* The invariant any workspace model must meet, and this one does: *every tree visible to a tool process in a slot is the Run's own scratch or an area the Run is attached to, in the attached mode; this is checked at `bind` and enforced by the gates (§2.3).*

### 1.6 Killing processes when the Harness connection drops (FB2-10)

Rule: **no tool process outlives the control connection that started it.**

Mechanism, "uid sweep": the supervisor forks a helper, which does `setresuid(T, T, T)` and then `kill(-1, SIGKILL)`. With pid `-1` the signal goes to every process the caller may signal, except process 1 and the caller itself ([kill(2)](https://man7.org/linux/man-pages/man2/kill.2.html)); with real uid `T` that means exactly the tool processes of this container, including double-forked and `setsid` daemons that escaped their process group, and it needs no `CAP_KILL`. Every slot is its own container with a private PID namespace, so the uid shared across the agent's slots cannot reach another slot. The helper repeats until `kill` reports no target (`ESRCH`) twice in a row. `pids_limit` bounds fork storms during the sweep. Nothing else in the container runs as `T`, so nothing else is hit.

Triggers:

| Event | Action |
|---|---|
| Control connection EOF or reset (Harness exited, crashed, was killed) | Sweep; slot becomes `Held`; `quiesced` is reported to the next `hello` |
| `hello` from a higher incarnation | Close the old connection, sweep, then serve the new one |
| `unbind` any mode | Sweep first |
| `sweep` request, `exec` deadline exceeded | Sweep (deadline: that call's process group first, then the uid sweep) |
| Epoch conflict (409) at the Harness ([§3.4](#34-fencing)) | Harness issues `sweep`, then stops the Run |
| Supervisor or container dies | All processes in the container die with it |
| Peer silence on the Kubernetes TCP transport | Kernel keepalive timeout closes the connection, which then counts as EOF ([§1.7](#17-transport)) |
| `unbind`, epoch revocation, crash registration | The binding the broker consults for this slot is closed in the Data-layer transaction that ends the Run's ownership ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)), so a fenced Run's open and new connections are refused |

Ordering guarantee used by recovery: **a Run is not recovered, and its `unknown` calls are not inspected, until the supervisor has reported `quiesced: true` for its slot.** This closes FB2-10's "restarted Run checks an `unknown` call while the orphan still mutates the workspace".

A *stalled but alive* Harness keeps its connection, so its tools keep running until their own deadlines; there is no application-level ping from runner to Harness, because a six-minute event-loop stall must not kill tools (see FB2-13, [§3.4](#34-fencing)).

### 1.7 Transport

**Docker: a Unix domain stream socket on the per-slot control volume.** One socket per slot; the Harness holds one connection per bound Run. Peer authentication is file permission plus `SO_PEERCRED` (§1.4). The control channel needs no network; the broker link ([§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2)) is the only network the container has. EOF is delivered by the kernel when the Harness process dies, whatever state its event loop was in.

**Kubernetes (a later milestone, but the choice is fixed now so the protocol does not change): one pod per slot, TCP with mutual TLS.**

* **Pod per slot, not a sidecar:** a StatefulSet `tool-runner` of `S + B` replicas, one container each, its own PVC (`ReadWriteOnce`) as the scratch volume. The Harness pod mounts none of them. This keeps the ledger condition "a separate pod, not a sidecar". Area volumes are mounted in every slot pod of the agent: use a `ReadWriteMany` class with POSIX permission and group semantics, or, because `ReadWriteOnce` still allows several pods on the same node ([PersistentVolumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/)), co-schedule the agent's slots on one node by pod affinity. Gate semantics on a network filesystem must pass S14.
* **Why not a Unix socket:** a socket between two pods needs a shared host path or shared volume on one node. `hostPath` volumes are forbidden at the Pod Security *baseline* level ([PSS](https://kubernetes.io/docs/concepts/security/pod-security-standards/)).
* **Why not `kubectl exec`/the exec API:** processes started through exec are not killed when the client disconnects ([kubernetes/kubectl#1076](https://github.com/kubernetes/kubectl/issues/1076)), which is exactly FB2-10's orphan problem.
* **Why TCP is acceptable:** the runner pod gets a `NetworkPolicy` with `policyTypes: [Ingress, Egress]`. Its `egress` list admits only the broker's pod selector and port (profile `none`: an empty list, i.e. no outbound at all). Names are resolved by the broker through the proxy protocol, so no DNS egress is needed. One `ingress` rule admits only the Harness pod's selector on the control port; reply traffic for allowed connections is implicit ([NetworkPolicy semantics](https://kubernetes.io/docs/concepts/services-networking/network-policies/)). The cluster must run a CNI that enforces NetworkPolicy; the supervisor's self-check 3 (unexpected destinations must be unreachable) turns a non-enforcing cluster into `ready=false`, so the failure is closed.
* **Tool processes in the same pod can reach the control port** on the pod IP or loopback, because containers in a pod share a network namespace. They cannot use it: the port requires mTLS, the server key and CA are in a Secret mounted `0400` root-only, and the client key exists only in the Harness pod. Pre-authentication limits: 5 s handshake timeout, at most 4 pending handshakes.
* **Liveness without heartbeats:** the supervisor sets `SO_KEEPALIVE` with `TCP_KEEPIDLE`/`TCP_KEEPINTVL`/`TCP_KEEPCNT` and `TCP_USER_TIMEOUT` ([tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)); proposal 30 s / 10 s / 3 and 60 s. These are answered by the peer's kernel, so a stalled event loop does not trip them, while a dead node or partition does within about a minute, which then counts as EOF (§1.6).
* **Pod security:** the pod meets the *baseline* profile (capabilities `SETUID` and `SETGID` are both in the baseline allow-list; not the *restricted* profile, which allows only `NET_BIND_SERVICE`) with `runAsUser: 0`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, drop `ALL`, no host namespaces. Where the cluster supports Pod user namespaces (`hostUsers: false`), use them so container root is an unprivileged host uid.
* Scratch stashing already goes through the blob store ([§6.8](#68-the-workspace-of-a-parked-run)), so a resumed Run can land in any slot without a shared scratch volume.

### 1.8 Egress route and MCP hosts (maintainer decision 2)

The only network route of a class R or class M container is a link to the **credential broker**, a proxy that belongs to the data platform. The broker's allowlists, credential injection and approval and trust policy are specified in [trust-and-egress.md](trust-and-egress.md) and are not repeated here. This section fixes how the route is built and what the execution design needs from the broker.

**Route.**

* **Docker:** each slot and each MCP host has its own network `egress-<agent>-<name>` declared `internal: true`, which Compose documents as an externally isolated network ([Compose networks](https://docs.docker.com/reference/compose-file/networks/)). The broker is attached to every such network and to the outbound network. One network per slot means no segment shared with a sibling, and lets the broker tell callers apart by the network a connection arrives on, so no identity secret has to live in the runner. The runner has no `NET_RAW`, so it cannot forge source addresses. Every network needs a subnet, so `ao deploy` checks the daemon's `default-address-pools` against 20 agents × (S + B + MCP hosts) networks and fails the preflight if the range is too small. Whether Docker's embedded DNS answers external names on an `internal` network is an **[INFERENCE]**; self-check 3 requires external resolution to fail in the runner (acceptance test S18).
* **Kubernetes:** the NetworkPolicy of [§1.7](#17-transport): egress only to the broker, ingress only from the Harness.
* **Use:** tools reach the broker through `HTTP_PROXY` and `HTTPS_PROXY`, set by the supervisor to the broker address on the slot's network. A program that ignores them has no route and fails.
* **Profile.** An agent with no allowed destination runs with profile `none` and `network_mode: none`. A Run's egress profile is fixed at `bind`; it is a Run property, because a per-call network namespace needs privilege the runner does not have.

**What the execution design requires of the broker** (the execution side of the interface; [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker) specifies and confirms it):

| # | Requirement |
|---|---|
| E1 | **Identity by network position.** One network per slot and per MCP host, so the network a connection arrives on names `(agent, slot or MCP host)` ([trust-and-egress.md §5.2](trust-and-egress.md#52-network-design) adopts this shape). The data service publishes the slot's binding `{run_id, epoch, egress profile}` in the bind transaction and closes it in the transaction that ends the Run's ownership (unbind, crash registration, cancel, block), pushing both to the broker. The broker refuses connections with no open binding or a stale epoch, drops open connections and cached read decisions when the binding closes, and takes every effect request through the data service's per-request authorisation, which carries the epoch guard of §3.4 ([trust-and-egress.md §5.6](trust-and-egress.md#56-request-lifecycle)). A fenced Run therefore loses its network route at the moment its ownership ends (§3.4). |
| E2 | **Allowlist and credential injection** per agent, in the broker only ([trust-and-egress.md §2.3](trust-and-egress.md#23-the-allowlist-format), [§5.5](trust-and-egress.md#55-credential-store-and-injection)). A credential never appears in a request or response seen by the runner, the Harness or the model. |
| E3 | **Effect trail.** Before forwarding anything that is not a read (a `git push`, a non-idempotent HTTP method; the classification is in [trust-and-egress.md §2.4](trust-and-egress.md#24-effect-classes-and-the-egress-flag)), the broker has the data service write a row of `egress_log` ([trust-and-egress.md §5.7](trust-and-egress.md#57-the-request-log)) with `(agent, run_id, epoch, slot, destination, class, method, request_id, time)` in state `forwarded`, and completes it afterwards (`completed`, or `unknown` when no completion was recorded). If the write fails, the request is refused. Recovery reads these rows ([§5.3](#53-the-journal-unknown-state-and-what-recovery-does-with-it)); they are the independent evidence that lets a `bash` call that pushed to a remote be recognised as an external effect even though the Harness only sees `bash`. |
| E4 | **Fail closed.** If the broker is unreachable, egress fails inside the tool; the Run continues without network; a metric and alert fire ([trust-and-egress.md §5.10](trust-and-egress.md#510-failure-modes)). It is not a runner failure. |

**MCP hosts (class M).** A stdio MCP server runs in its own container built from the runner image family: same supervisor (`kind: mcp-host`), same capabilities, seccomp, read-only root, `no-new-privileges`, limits and uid plan; no scratch, no area, no workspace. The Harness is the MCP client. The supervisor exposes `proc.start{argv, env}`, `proc.stdio` (a duplex stream relay) and `proc.stop`; the Harness speaks MCP over the relayed stdio. One container per declared server, long-lived and shared by the agent's Runs, as an HTTP MCP server would be. It has its own egress network and broker identity, so its allowlist is its own, and any credential it needs is injected by the broker. The same self-check, `hello` supersession, sweep on connection loss and fail-closed rules apply, and the MCP hosts take part in the `hello` step of recovery ([§5.1](#51-startup-sequence)). MCP tool calls are class H calls: the Harness journals them under the operator-declared Effect class, and a host crash leaves them `unknown` ([§5.3](#53-the-journal-unknown-state-and-what-recovery-does-with-it)). A server that needs workspace files is not supported in this version, because a shared long-lived host cannot honour per-Run attachments; use a class R tool instead.

### 1.9 Fail closed

| Condition | Behaviour |
|---|---|
| Self-check fails, a slot is unreachable, `hello` refused | The slot is `Unready`; no Run is bound to it. With fewer healthy slots than `S`, `/ready` is false and admission is halted; queued work waits, nothing is shed |
| All class-R tools needed by a Work item are unavailable | The Work item stays `queued`; a metric and alert fire. **There is no local-subprocess fallback** (maintainer decision 6) |
| A class-R call returns an internal runner error | The call result is an error (`is_error`), journalled as completed-with-error when its outcome is known, `unknown` otherwise (§5.3) |
| Connection to a slot is lost mid-call | Sweep happened; the call is `unknown` if it was side-effecting; the Run stops with stop reason `runner_lost` and becomes `resumable` (not a crash) if the Harness is alive, or is recovered as a suspect if the Harness died |
| The broker is unreachable, or refuses a connection (no binding, stale epoch, destination not allowed) | The tool sees a connection failure; the Run continues; not a runner failure. A metric and alert fire if the broker is unreachable (E4) |
| Unsupported isolation (no `no-new-privileges`, caps beyond the allowed set, writable `agent/`, an unexpected network route, an area mounted where it is not placed) | Self-check refuses; cannot be configured away |

### 1.10 Test-only runner fake (FB2-27)

* The Harness depends on a `RunnerClient` interface (`hello`, `bind`, `exec`, `fs.*`, `signal`, `unbind`, `import`, `sweep`, `quiesce`, and `proc.*` for MCP hosts). The production implementation is selected from the **deploy descriptor** written by `ao deploy` (slot endpoints and transport), never from `agent.yaml`; the config schema forbids unknown keys and has no `runner` key. There is no entry-point or plugin lookup for runner backends.
* The fake lives in `tests/support/fake_runner/`, outside both import packages. It is in neither the wheel, the sdist nor the `agent` and `tool-runner` images; `make check` includes a test that builds the wheel and asserts that.
* The fake reports `hello().kind = "fake"`. The data service refuses `bind` registration from a runner of kind `fake` unless the agent's database carries the `test_database` flag, which is set only by the testcontainers fixtures. Even a Harness constructed in code with the fake cannot operate against a real agent database.
* The fake runs commands in a temporary directory with a scripted or real subprocess, and offers fault injection: `drop_connection()` (the kill-on-EOF path), `lose_workspace()`, `restore_old_workspace()` and `swap_area_volume()` (identity mismatch for scratch and areas), `unready(reason)`, `slow_call()`, `crash_harness_at(step)` (for recovery tests), `broker_deny()` and `effect_trail(rows)` (the broker evidence of [§1.8](#18-egress-route-and-mcp-hosts-maintainer-decision-2) E3, for the recovery table of §5.3). It models attachments as directories with the same lock rules enforced by the Data layer, but not the kernel gates, which only the real runner can prove.
* A **runner conformance suite** (`tests/runner_conformance/`) runs against the fake in `make check` and against a real slot container in `make test`. The fake is allowed to exist only because the same assertions pass on the real runner, exactly as the storage fake and client contract tests work in [TD-21](technical-decisions.md#observability-and-testing).

### 1.11 Conditions closed in this section

| Condition (ledger) | Where |
|---|---|
| CX-02: separate container or pod; unprivileged; no host namespaces, devices or daemon access | §1.3, §1.4 self-check 1-2 |
| CX-02: each sandbox mounts only the calling Run's workspace, never siblings' | §1.3 (scratch per slot, sibling scratch never mounted; areas reachable only through attachments, with pinning), §1.5, §2.3 |
| CX-02: tool subprocesses cannot reach the control socket | §1.4 (own volume, uid, gid, `SO_PEERCRED`), §1.7 (mTLS) |
| FB-01: separate pod in Kubernetes, not a sidecar | §1.7 |
| FB-01: socket on its own volume, runner as server only | §1.3, §1.4 |
| FB-01: `agent/` never mounted writable | §1.3, self-check 2 |
| FB-01/CX-02: fail closed, resource limits | §1.9, §1.3 |
| Decision 6: Docker always, no local mode | §1.9, §1.10 |
| Decision 2: the runner's only route is the broker; stdio MCP servers in their own sandboxed containers under the same rule | §1.1, §1.8 |

---

## 2. Workspace: persistent areas and scratch

Maintainer decision 1 defines the workspace model; this section turns it into mechanism on top of the slot pool of §1. It closes FB2-11 and the workspace parts of CX-05 and FB-04.

### 2.1 Model and declaration

* **Areas** are persistent directories declared per agent in `agent.yaml` (long-lived clones such as `repos/main`, dependency caches). An area is attached to a Run on demand, one writer at a time, and its provenance is recorded: which Runs wrote it and at what trust.
* **Scratch** is the per-Run area: empty at the start of every Run, deleted after it, with its content kept as an archive for 24 hours. Anything worth keeping beyond that becomes an **artefact blob** or a **commit pushed through the broker**.
* **Size limits** apply per area, per scratch and per agent ([§2.6](#26-size-limits)).

```yaml
workspace:
  areas:
    repos/main:                  # persistent: a long-lived clone
      max_bytes: 20GiB
      sharing: shared-read       # many readers or one writer. 'exclusive': one Run at a time, either mode
      park: release              # release | hold: what a Parked run does with its attachment
      label: external            # trust label until a writer lowers it (default external)
      placement: all-slots       # or pinned: [0, 1]
    cache/pip:
      max_bytes: 5GiB
      sharing: exclusive
  scratch: { max_bytes: 5GiB, retention: 24h, retention_max_bytes: 20GiB }
  max_bytes: 80GiB               # per agent: areas + scratch in use + retained archives + stashes
  attach:                        # which Runs get which areas; operator-controlled
    default: []                  # scratch only
    sources:
      github-webhook: [ { area: repos/main, mode: ro }, { area: cache/pip, mode: rw } ]
    schedules:
      refresh-main: [ { area: repos/main, mode: rw } ]
```

Field names are finalised in code. Rules:

* **Entitlement comes from configuration only.** At intake the Data layer resolves the area list for the Work item from its source or schedule and stores it on the Work item (`areas`, with the config version). A Trigger payload, a tool call or the model cannot widen it. Whether the Run's trust allows an attachment in a given mode is checked at the claim against the area policy of [trust-and-egress.md](trust-and-egress.md); this document supplies the attach point.
* **Attachment is fixed at claim.** There is no mid-Run attach, which would allow hold-and-wait deadlocks; a Run that needs another area is a different Work item.
* **Areas start empty** and are populated by a Run attached read-write (for example a scheduled `refresh-main` that clones through the broker). There is no separate seeding mechanism.
* **Names** are `[a-z0-9._-]+` with at most one `/` namespace; each area has a stable `area_id`.
* **Continuity.** A later Run of the same Session does not see earlier scratch. Files that must outlive a Run belong in an area or an artefact.

### 2.2 Registry, provenance and trust labels

Data-layer tables (indicative):

```text
areas(area_id PK)                  name, state ('ok'|'over_quota'|'quarantined'), incarnation int, gen bigint,
                                   label_trust, bytes_used, max_bytes, updated_at
area_attachments(area_id, run_id)  work_item_id, mode ('rw'|'ro'), epoch, attached_at
area_writes(id PK)                 area_id, run_id, work_item_id, source_id, mode, attached_at, detached_at,
                                   wrote bool, writer_trust, end ('clean'|'swept'|'crashed'|'unknown')
```

* **`wrote`** is true if any journalled call (workspace, external or destructive Effect class, which includes every `bash` call) or any `fs.write` started while the Run was attached read-write, and always true when the attachment ended `crashed` or `unknown`. It is deliberately conservative: it is derived from the Harness's own journal, not from a filesystem scan.
* **`writer_trust`** is the lowest **exposure** level the Run had during the attachment (non-increasing within a Run), as defined in [trust-and-egress.md §1.4](trust-and-egress.md#14-exposure).
* **`label_trust`** of an area is the minimum of its configured `label` and the `writer_trust` of every `wrote` row since the last operator relabel (`ao area relabel`). It only decreases except by that audited operator action. At `bind` the data service folds it into the Run's exposure (trust-and-egress.md §1.4, item 5), where it affects Memory labelling and signed trust but not whether a credentialed action asks; it never restricts an attachment.
* `ao area show <name>` lists writers, trust, times, `gen` and bytes.

### 2.3 Mounting and gating areas

What a slot container looks like (Docker; the Kubernetes analogue is in §1.7):

```text
/scratch                          scratch-N volume               root:root 0755
/scratch/.ao/identity             root-owned, read-only to T
/scratch/work                     T:T 0755                       cwd and HOME of tool processes
/areas                            tmpfs (1 MiB)                  holds the gates only
/areas/rw/<id>/                   gate dir  root:G_rw(<id>) 0710
/areas/rw/<id>/v                  the area volume, mounted read-write
/areas/ro/<id>/                   gate dir  root:G_ro(<id>) 0710
/areas/ro/<id>/v                  the same volume, mounted read-only
    inside every area volume:     v/.ao/identity (root-owned, 0755)    v/data (T:T 0755, the area content)
/areas/<name>                     symlink, created at bind: rw/<id>/v/data or ro/<id>/v/data
```

* **The gate is a kernel permission check on a directory outside the volume.** A process must have search permission on every directory of a path ([path_resolution(7)](https://man7.org/linux/man-pages/man7/path_resolution.7.html)). The gate directories `/areas/rw/<id>` and `/areas/ro/<id>` are root-owned with mode `0710` and a group per area and mode (`G_rw`, `G_ro`, allocated by `ao deploy` and kept in the deploy descriptor). Only a process holding that group can traverse to the mount. At each `exec` and `fs.*` the supervisor sets the process's supplementary groups (`setgroups`, which needs only the `SETGID` it already has) to the gates of the Run's attachments. A tool process has no capability, so it cannot add a group.
* **Read-only is enforced by the mount, not by uid.** A `ro` attachment passes the `G_ro` gate, which leads to the read-only mount of the volume, so writes fail with `EROFS` whatever the uid. A Run attached read-only does not hold `G_rw` and cannot reach the writable mount of the same volume.
* **The supervisor sets the gates at start.** Docker creates the mountpoints under the `tmpfs` as `root:root 0755`; the supervisor, as their owner, changes the mode to `0710` and the group to `G` after adding `G` to its own groups, so no `CAP_CHOWN` is needed. Self-check 5 verifies the result. **[INFERENCE]**: nested volume mounts under a `tmpfs`, and this group change, on Docker Desktop; acceptance test S19.
* **`.ao` cannot be replaced.** The volume root is root-owned and not writable by `T`; `T` owns only `v/data`, so it can neither rename nor remove `.ao` or `data`.
* **One uid** means files created from slot 1 are ordinary files of the same owner when slot 2 reads or modifies them later; only the attachment lock (§2.4) decides who may write.
* **Placement.** `placement: pinned: [slots]` mounts the area only in those slots; the claim picks a slot in the intersection of the pinned sets of the Run's areas, and self-check 2 rejects an area mounted anywhere else. Pinning is the option for an area that must not be mounted in slots that never need it, at the price of less scheduling freedom.
* **Model-visible path.** `/areas/<name>` is a symlink created at `bind` and removed at `unbind`; it is not a boundary, only a stable name. `fs.*` resolve beneath the area's data directory (§1.4).

### 2.4 Attachment, locking and the claim

* **Modes.** `rw` (writer) and `ro`. With `sharing: shared-read`: any number of `ro` attachments, or exactly one `rw`, never both. With `sharing: exclusive`: one attachment of either mode.
* **Acquired in the claim transaction** (§4.1), all or nothing: `SELECT … FROM areas WHERE area_id = ANY($ids) ORDER BY area_id FOR UPDATE` (a fixed lock order, so no deadlock), check the sharing rule and `state = 'ok'`, insert the `area_attachments` rows with the item's new epoch. A refusal leaves the item `queued` or `resumable` and *area-blocked* (selection rule in §4.2).
* **Attachments follow the item's epoch and are fenced like the Session lock:** `area_attachments.epoch` changes in the same statements as `work_items.epoch` (crash registration, claim, block). One writer at a time is therefore a database invariant (I11), not a convention.
* **When attachments are held:** in `running`, `cancelling`, `blocked`, and in `resumable` after a crash, drain or outage, because a crashed Run may have left an area half-written and nobody else should enter it until the Run resumes or an operator resolves it. They are released at a terminal state and at `park` (default `park: release`).
* **Detach** (terminal or park): after `unbind` has swept and `syncfs`-ed, one Data-layer transaction deletes the attachments, increments `areas.gen` for each area written, writes the `area_writes` row (`wrote`, `writer_trust`, `end`), recomputes `label_trust` and records the reported `bytes_used`.
* **Resume after park.** The claim re-attaches. If an area's `gen` moved while the Run was parked, the recovery marker names the area, the old and new `gen`, and the writers and their trust from `area_writes`, so the model does not rely on stale file knowledge. An area not in state `ok` makes the item `blocked(area_unavailable)`.

### 2.5 Scratch: empty at start, deleted after, kept 24 hours

* **Empty at start.** A new Run's scratch is empty: a fresh `scratch_id`, `gen = 0` (§5.5). The slot was wiped before it became idle (§1.5).
* **Deleted after the Run, retained for 24 hours.** At a terminal state (`done`, `failed`, `cancelled`, or an operator abandon) the Harness issues `unbind(export)`: the supervisor streams a tar of `/scratch/work`, the Harness stores it as a content-addressed blob (`scratch_archive`, pinned for `scratch.retention`, default 24 h, counted in `workspace.max_bytes`), and the slot is wiped. Export failure or an archive larger than `scratch.max_bytes` is recorded as `scratch_not_retained: <reason>`; the slot is wiped anyway, so retention never holds a slot. When retained archives exceed `scratch.retention_max_bytes`, the oldest are dropped first.
* **Reading the archive** during the window: `ao run scratch <run_id>` (operator; read-only download). After the window the pin is dropped and blob GC removes it after its grace period; the archive is an item in the erasure inventory.
* **A parked Run's stash** (§6.8) is the same mechanism; at terminal it becomes the retained archive with a new 24-hour pin.
* **What is worth keeping:** (a) an **artefact blob**: the Harness-side `publish_artefact` tool ([orchestration-and-operators.md §5](orchestration-and-operators.md#5-artefact-export)) reads a path with `fs.read` and stores a blob recording the Run, the trust and the area labels it read from. (b) A **commit pushed through the broker**: `git push` from a slot, an external effect covered by the effect trail of §1.8 (E3).
* **Trigger attachments** (blob parts of a Trigger) are written by the Harness into `/scratch/work/inputs/<name>` with `fs.write` before the first turn of the Run, and the Session records their digests. They are never written into an area.

### 2.6 Size limits

* **Per area** `max_bytes`, **per scratch** `scratch.max_bytes`, **per agent** `workspace.max_bytes` (areas at `bytes_used`, scratch in use, retained archives and stashes).
* **Hard where the storage can bound it:** a volume backed by a bounded filesystem (a `tmpfs`-type named volume with `size=`, which is memory-backed and so suits scratch only; an XFS project quota; a PVC capacity in Kubernetes).
* **Soft on the default Docker `local` driver:** the supervisor samples usage of the attached trees (every 30 s while a read-write area or scratch is attached, and at detach) and stops the running call when usage exceeds 110% of the limit (the call fails with `workspace_quota`). After detach an area over its limit becomes `over_quota`: read-write attachments are refused until an operator prunes or raises it; read-only is still allowed. A write burst between samples can overshoot; the bound on that overshoot is the disk reserve of the platform ([data-platform.md](data-platform.md)), not this design.
* **Per agent:** a claim that would make the sum exceed `workspace.max_bytes` is refused; the item stays `queued` with reason `workspace_full`, a metric and alert fire, and intake is not rejected for that reason alone.

### 2.7 Conditions closed in this section

| Finding | Where |
|---|---|
| FB2-11: workspace model undefined (never-pruned areas, a fresh clone per Run being impossible offline, a shared checkout voiding isolation, keyed threads expecting files) | §2.1 to §2.6: declared persistent areas with trust labels, per-Run scratch with a 24-hour retention, an attachment lock instead of a shared writable tree, continuity through areas and artefacts |
| CX-05 (workspace identity of areas) | §5.5 |
| FB-04: trust labelled per workspace area; a Run with shell access to an area is tainted by it | §2.2 (label per area, recorded writers); the taint rule itself is in trust-and-egress.md |
| CX-02: sibling isolation with shared areas | §1.3, §2.3 |

---

## 3. Work items, ownership and fencing

### 3.1 Data model

Only what the protocol needs. Table and column names are indicative. All timestamps come from the database clock ([TD-16](technical-decisions.md)).

```text
agent_state(singleton)       current_incarnation_id, mode ('normal'|'recovery')
incarnations(id PK)          started_at, state ('live'|'closed'|'crashed'|'superseded'),
                             draining_since NULL, ended_at NULL, exec_identity jsonb
work_items(id PK)            kind ('run'|'maintenance'), session_id NULL, source_id, priority,
                             delivery_mode, trust_ingress, provenance,
                             state, epoch bigint, owner_incarnation NULL, run_id NULL, segment int,
                             arrival_seq bigint, enqueued_at, eligible_at, deadline_at, ttl_at NULL,
                             suspect bool, solo_crashes int, blocked_reason NULL,
                             config_version, exec_identity jsonb,
                             active_ms bigint, hard_deadline NULL, retained_bytes bigint,
                             slot_id NULL, scope_key NULL,
                             areas jsonb                 -- [{area_id, mode}] resolved at intake (§2.1)
session_locks(session_id PK) work_item_id, epoch
run_bindings(run_id, segment) slot_id, scratch_id, scratch_gen, areas jsonb [{area_id, mode, incarnation, gen}],
                             bound_at, runner_kind
areas, area_attachments, area_writes   see §2.2
slot_bindings(slot_id)       run_id, epoch, egress_profile, open bool      -- read by the broker (§1.8 E1)
egress_log(id PK)            agent, run_id, epoch, slot_id, destination, class, method, request_id,
                             state ('forwarded'|'completed'|'unknown'), at     -- written by the broker; effect rows read by recovery (§1.8 E3, trust-and-egress §5.7)
journal(key PK)              work_item_id, run_id, epoch, call_id, tool, tool_version, effect_class,
                             idempotency ('none'|'key'|'reconcile'), args_hash, approval_id NULL,
                             attempt int, state ('started'|'completed'|'unknown'|'resolved'),
                             result_ref NULL, started_at, ended_at
human_requests(id PK)        work_item_id, run_id, segment, tool_use_id, args_hash, kind ('approval'|'question'), subtype, state, expires_at, ...   -- orchestration-and-operators §9.2
```

Mutual exclusion of a **Session** is the `session_locks` row (primary key on `session_id`), taken in the claim transaction and released in the terminal transition. It carries the same `epoch` as its Work item and changes with it in the same transaction.

### 3.2 Work item state machine

```mermaid
stateDiagram-v2
    [*] --> queued: intake accepted
    queued --> running: claim
    queued --> expired: TTL (not behind a parked Session)
    queued --> cancelled: control cancel
    running --> parked: park
    running --> resumable: release (drain, outage, runner_lost) or crash registration
    running --> cancelling: control cancel
    running --> done: complete
    running --> failed: complete / budget backstop
    cancelling --> cancelled
    parked --> resumable: all requests resolved
    parked --> cancelled: control cancel
    resumable --> running: claim (resume)
    resumable --> blocked: workspace mismatch, unknown effect, review, crash limit (correlated item)
    resumable --> failed: crash limit (uncorrelated item)
    resumable --> cancelled: control cancel
    blocked --> resumable: operator unblock
    blocked --> failed: operator abandon / blocked_result_timeout (correlated item)
    blocked --> cancelled: control cancel
    done --> [*]
    failed --> [*]
    cancelled --> [*]
    expired --> [*]
```

* `queued`: no Run exists yet. `resumable`: a Run exists, is idle and waits for a slot (it came from a park, a clean drain, an outage stop or a crash). `suspect` is a boolean flag, not a state.
* **Reserving states** (the Session lock is held): `running`, `cancelling`, `parked`, `resumable`, `blocked`.
* `steer` items are not claimed: while a Run is `running` for their Session, the Harness merges them at the next turn boundary (state `merged`, terminal, linked to the Run); if the Run is `parked` they are held for the resumed Run; if no Run is live they become `follow`.
* **`epoch` increments** on every transition *into* `running`, and on every transition that takes ownership away from a live owner without its cooperation (crash registration, supersession, `blocked`). It does **not** change on `cancelling` (so the Run can still write its closing records), `park` or `complete`, which end the owner's authority by state.
* Terminal transitions release the Session lock, write the **Result** (which carries the **Outcome**) with its `deliveries` and notification outbox rows in the same transaction ([orchestration-and-operators.md §3.5](orchestration-and-operators.md#35-data-model-and-the-terminal-transaction)), and make the next Session head eligible. A `merged` item has no Result.
* **Area attachments** follow the item's epoch (§2.4): they are held in `running`, `cancelling`, `blocked` and in `resumable` after a crash, drain or outage, and released at terminal states and at `park` (unless the area says `park: hold`).

### 3.3 Incarnations: identifying stale ownership (FB2-13)

The owner of a running Work item is the **incarnation** recorded in `owner_incarnation`. There is no lease with a wall-clock expiry and no heartbeat between a live Harness and the Data layer.

Registration (`POST /v1/incarnations`, the first call after the Harness gets a token; the data service, which routes by agent credential to that agent's database (topology A), mints the id and binds it into the token claims, so it cannot be self-declared):

```sql
BEGIN;
SELECT current_incarnation_id FROM agent_state FOR UPDATE;            -- serialises registrations
-- 1. close the previous incarnation
UPDATE incarnations SET state = 'crashed', ended_at = now()
 WHERE id = $prev AND ended_at IS NULL;                              -- a clean drain already set 'closed' and ended_at
-- 2. every item it still owned becomes a recovery candidate, ownership revoked, epoch bumped
UPDATE work_items SET state = 'resumable', epoch = epoch + 1, owner_incarnation = NULL, ...
 WHERE owner_incarnation = $prev AND state IN ('running','cancelling');
UPDATE session_locks SET epoch = w.epoch FROM work_items w WHERE ...;  -- same transaction; area_attachments.epoch likewise (§2.4)
UPDATE slot_bindings SET open = false WHERE run_id IN (...);           -- the broker stops serving the dead Runs (§1.8 E1)
-- 3. crash attribution (§5.2), reservation settlement hook (§5.6)
-- 4. install the new incarnation
INSERT INTO incarnations ... RETURNING id;  UPDATE agent_state SET current_incarnation_id = $new;
COMMIT;
```

Consequences:

* **Stale ownership at restart is recognised by identity, not by time:** any item whose `owner_incarnation` is not the current incarnation is stale, and registration is the only place that converts it.
* **I1.** At most one live incarnation per agent. A second Harness that registers supersedes the first; the first gets `409 stale_incarnation` on its next write and must kill its tools and exit; independently, the runner supersedes its controller on the higher `hello` (§1.4).
* A long event-loop stall changes nothing: no timer in the Data layer is running against a live Harness, so the process cannot lose its own Runs (FB2-13's scenario). Whether the loop ever wakes is a process-liveness question, answered in §3.4.

### 3.4 Fencing

**Run-scoped writes.** These are: Session entry appends, journal `start` and `complete`, model-call attempt records and reservation settlements, blob references, Human-request creation (`park`), `release`, `complete`. Each is one domain operation (TD-5) whose first statement in the same transaction is:

```sql
SELECT 1
  FROM work_items w JOIN session_locks l ON l.work_item_id = w.id AND l.epoch = w.epoch
 WHERE w.id = $item AND w.epoch = $epoch AND w.owner_incarnation = $inc
   AND w.state IN ('running','cancelling')
   FOR SHARE OF w, l;
-- zero rows: RFC 9457 409 "stale-epoch"; nothing is written
```

`FOR SHARE` conflicts with the `FOR NO KEY UPDATE` lock that an `UPDATE` of the same row takes, so a concurrent ownership change waits until the write commits, and any later write sees the new epoch ([PostgreSQL row-level locks](https://www.postgresql.org/docs/current/explicit-locking.html)). **I2:** every run-scoped write is serialised against every ownership change; each write is either entirely before the change or rejected. While a Work item is `cancelling`, only `journal.complete`, tool-result entries and `complete` are accepted.

For `maintenance` items the guard has no `session_locks` join; it uses `scope_key` instead (§4.7).

**What 409 does.** On `stale-epoch`, `stale_incarnation` or `run_budget_exceeded` the Harness immediately issues `sweep` to the Run's slot (killing tool processes), stops the Run's task, makes no further writes for it, and logs the event. This is condition 3 of FB-03.

**The effect gate (CX-01).** A journal `start` row is committed, under the guard above, *before* any call whose Effect class is workspace, external or destructive begins. The `start` for a gated call also names its `approval_id`; the data service checks that the approval is answered, unconsumed and bound to the same `args_hash`, and consumes it in the same statement (approval semantics themselves belong to the human-in-the-loop design). A Harness that has been fenced therefore cannot begin a new side effect. For effects that a class R process performs through the broker (a `git push` inside a `bash` call) the journal row cannot name the request; the fence there is the broker's: it refuses connections once the slot's binding is closed or stale (§1.8 E1), and its effect trail (E3) is what recovery reads. Fencing cannot undo a call already running downstream; that residue is handled by §5.3 (started actions are *unresolved*, never reissued without reconciliation, same idempotency key across attempts, block where downstream idempotency does not exist).

**The Session lock transfers atomically.** `session_locks.epoch` changes in the same statement block as `work_items.epoch` (registration, claim, block). A Session append joins on both (guard above). FB-03 condition 2.

**Why there is no heartbeat, and what bounds a wedged process (FB-03 condition 4, FB2-13).** The condition's purpose is that a replacement never races a zombie owner. With one process per agent the owner is alive or dead:

* *Dead:* the container's exit closes the control connection, the runner sweeps, the next incarnation's registration revokes ownership. Nothing waits for a timer.
* *Alive and progressing:* it keeps its Runs. Nothing expires them.
* *Alive and wedged (an Extension blocks the loop for good):* the Harness arms `faulthandler.dump_traceback_later(loop_stall_exit, exit=True)` and a 1-second asyncio task that cancels and re-arms it. If the loop does not tick for `loop_stall_exit` (proposal 10 minutes), the process dumps all thread tracebacks to a file and exits ([faulthandler](https://docs.python.org/3/library/faulthandler.html)); the container restart policy starts a new incarnation and §5 recovers. The next start reads the traceback file into the recovery log. A stall exit is an unclean exit and is attributed by §5.2.
* *Run wall-clock Budget as an absolute bound:* each running item carries `hard_deadline = now + remaining_active_budget + grace` (grace 5 min), recomputed at every transition into `running`; parked time is not counted. A run-scoped write after `hard_deadline` is rejected with `409 run_budget_exceeded`, and the item moves to `failed` with reason `wall_clock_budget` the first time that happens or when the data layer sees it expired with no writes for `grace`. This is a Budget limit, not a lease: it does not shorten a Run that is within its Budget, and it never fires for a Parked run.

**Data-layer downtime (FB-13 round 1).** Because no timer expires ownership, the requirement "suspend lease expiry after the data service's own downtime" is satisfied by construction. The Harness retries idempotent writes with the same key (TD-7). If writes stay unconfirmed longer than `outage_window` (15 min, per the ledger), the Harness sweeps its slots, stops the Run with stop reason `data_outage` and, when the data layer returns, releases it as `resumable` without counting a crash. Human-request expiry is a business timer, not a lease: after a data-layer outage, requests that fell due during the outage get `outage_grace` (15 min) before their default applies.

**Pooler compatibility (topology A).** The Data layer runs behind PgBouncer. In transaction pooling a server connection belongs to a client for one transaction only, and `SET`/`RESET`, `LISTEN`, `PREPARE`/`DEALLOCATE`, session-level advisory locks and `PRESERVE`/`DELETE ROWS` temp tables do not work ([PgBouncer feature map](https://www.pgbouncer.org/features.html)). Everything in §2 to §6 uses only transaction-scoped constructs: the row locks (`FOR SHARE`, `FOR UPDATE`) and the single-transaction domain operations above, with no advisory locks, session settings or prepared-statement state. The Harness never holds a database connection; it receives control events by long-polling `GET /v1/work/stream`, which the data service wakes in process and backs with a database poll (about 1 s, backing off to 5 s when idle). There is no `LISTEN` ([data-platform.md, rule T2](data-platform.md#transaction-mode-rules-the-service-must-obey)), and correctness never depends on the wake-up.

### 3.5 Clean shutdown (FB-13 round 1)

On `SIGTERM` the Harness enters `draining`: it records `incarnations.draining_since`, stops claiming, lets in-flight tool calls finish for up to `shutdown_grace` (proposal 60 s), stops each Run at its next turn boundary, and for each running item writes `release` (`running → resumable`, same slot `hold`, no crash). It then marks the incarnation `closed` and exits. If the grace expires, it sweeps; calls killed mid-flight are journalled `unknown`. Docker sends `SIGTERM` and then `SIGKILL` after the stop timeout (10 s by default on Linux, [docker stop](https://docs.docker.com/reference/cli/docker/container/stop/)); the generated Compose sets `stop_grace_period` above `shutdown_grace`. A drained-then-killed process leaves `draining_since` set, which §5.2 uses to avoid counting deploys as crashes.

### 3.6 Invariants

| # | Invariant |
|---|---|
| I1 | At most one live incarnation per agent |
| I2 | Every run-scoped write is serialised against every ownership change; stale writes are rejected |
| I3 | No workspace, external or destructive call starts without a committed journal `start` carrying the current epoch |
| I4 | At most one Run per Session; the Session stays reserved from first claim to the terminal state |
| I5 | Running plus cancelling Runs ≤ `S + B`; ordinary Runs ≤ `S` |
| I6 | A tool process exists only while the runner is bound to the Run's current incarnation; after the control connection ends, none survives the sweep |
| I7 | Workspace identity (scratch and every attached area) matches the Data layer at every `bind` of an existing attachment, or the item is `blocked` |
| I8 | Every exit from `parked` appends a `tool_result` for each pending call before the Run resumes; no foreign entry sits between a `tool_use` and its results |
| I9 | Parked obligations (Runs, reserved Sessions, retained bytes, per-Session backlog) are capped, checked where the obligation is created |
| I10 | A crash count increments only for a solo crash of a non-draining incarnation |
| I11 | At most one writer per area, never a writer together with a reader of a `shared-read` area; attachments change only together with the item's epoch |

---

## 4. Admission and concurrency

Intake (dedup, coalescing, rate limits, trust stamping) is specified elsewhere. This section specifies what happens to an accepted Work item.

### 4.1 Concurrency

* **Top-level Runs:** at most `max_concurrent_runs` (`S`, default 1) *ordinary* Runs; resumption and recovery may additionally use `B = max_borrow` slots (default 1, §4.5). Enforced twice: by the single admission task in the Harness, and in the claim transaction, which counts `running` plus `cancelling` Runs and refuses a claim that would exceed the cap. Parked Runs are not counted and hold no slot.
* **Maintenance jobs** run in a separate pool of `max_concurrent_maintenance` (default 1) that uses no slots (§4.7).
* **Claim transaction** (one per start or resume):

```sql
BEGIN;
SELECT 1 FROM agent_state WHERE current_incarnation_id = $inc FOR SHARE;       -- 0 rows: 409 stale_incarnation
SELECT … FROM work_items WHERE id = $item AND state IN ('queued','resumable') FOR UPDATE;
INSERT INTO session_locks(session_id, work_item_id, epoch) VALUES ($sess, $item, $e)
  ON CONFLICT (session_id) DO UPDATE SET epoch = $e WHERE session_locks.work_item_id = $item;
-- 0 rows affected: another item holds the Session; abort
-- count running+cancelling runs against S (ordinary) / S+B (borrowed class); abort if full
-- attach areas (§2.4): SELECT … FROM areas WHERE area_id = ANY($areas) ORDER BY area_id FOR UPDATE;
--   check the sharing rules and state = 'ok'; INSERT INTO area_attachments(…, epoch = $e); a conflict aborts (area-blocked)
-- choose a slot: an idle slot, or the Run's own held slot, whose placement covers every area; none: abort
-- publish the binding the broker consults: INSERT INTO slot_bindings(slot_id, run_id, epoch, egress_profile, open) …
UPDATE work_items SET state='running', epoch=epoch+1, owner_incarnation=$inc,
       hard_deadline = now() + $remaining + interval '5 minutes' WHERE id=$item RETURNING epoch;
COMMIT;
```

The `FOR SHARE` on `agent_state` blocks a concurrent registration until the claim commits, so a claim and a supersession never interleave (I1, I2).

* **Session locks.** One Run per **Session**. With the default *fresh Session per Work item* strategy the lock is never contended. With keyed threads, items for one Session run in arrival order.
* **Concurrency of recovery:** while any suspect is running, total running Runs ≤ 1 ([§5.2](#52-suspects-serial-probation-and-solo-crash-counting-fb2-14)).

### 4.2 Selection: Session heads, then earliest deadline

1. **Eligibility.** An item is eligible only if it is the head of its Session: no earlier-arrived non-terminal item of that Session exists (`arrival_seq`), and the Session lock is free or already held by this item (a continuation). Priority never overtakes arrival order *within* a Session. This fixes CX-06's "a later high-priority item acquires an idle Session before an earlier normal item".
2. **Order.** Among eligible heads, claim the one with the earliest `deadline_at` (ties by `arrival_seq`).
3. **Deadline.** `deadline_at = eligible_at + D[priority]`, where `D` is a per-priority class offset (proposal: high 30 s, normal 5 min, low 1 h; resume and recovery 10 s). A fixed offset instead of "aging" means a later arrival can precede a waiting item only if its deadline is earlier, which bounds the number of such arrivals (§4.3). It replaces the one-level aging rule of TD-13, which CX-14 showed could starve.
4. **Area conflicts.** An item whose area attachments cannot be acquired is *area-blocked*. It is skipped, and so is every later item whose attachments conflict with it (a writer conflicts with readers and writers of the same area, a reader with writers), so a waiting writer cannot be overtaken indefinitely by later readers. Items without a conflict are still selected in deadline order.

### 4.3 Fair sharing across sources, composed with deadlines (CX-14, FB-22)

Fair sharing across *agents* is dropped (each agent claims only its own items; ADR-0015). What remains is fairness across **sources** inside one agent (a source is an authenticated ingress principal plus Trigger source).

* Each source *s* has a weight `w_s` (default 1) and a virtual clock `V_s` kept in the Data layer. At intake, in the same transaction that accepts the item: `eligible_at = max(now, V_s)`; `V_s := eligible_at + q / w_s`, where `q` is the nominal service quantum (proposal 60 s of slot time). Then `deadline_at = eligible_at + D[priority]`.
* So a source that bursts 1,000 items gets deadlines spaced `q/w_s` apart, while an idle source's item gets `deadline = now + D` and is therefore claimed ahead of the burst's tail. Selection stays plain earliest-deadline-first and is work-conserving: with free slots, the burst's tail still runs.

**Waiting-time bound.** For an accepted item *i* of priority class *D_i*, under the assumptions below, time from acceptance to start is at most

```
W_i  ≤  (L_i + k) · T_run  +  max( ⌈ ( Q_cap + P_max + Σ_s' ( 1 + w_s' · (D_i − D_min) / q ) ) / S ⌉ , C_i ) · T_run
```

where `L_i` is the number of earlier items of *i*'s own Session that must run first (they are serial); `k` is the number of suspects on probation after a crash (§5.2, otherwise 0); `T_run` the hard Run active-time Budget; `Q_cap` the intake queue cap; `P_max` the Parked-run cap (resumptions carry the shortest deadline, so at most that many can precede *i*); `D_min` the smallest class offset. The sum counts, per source, items that can have a deadline ≤ *d_i*: their eligible times are spaced `q/w_s'` apart, so at most one per source plus those inside the window `D_i − D_min` can pass *i*. Derivation: an item runs before *i* only if its deadline ≤ `d_i`, i.e. `eligible_at ≤ d_i − D_min`; items already queued at acceptance number at most `Q_cap`; later arrivals of source *s'* have `eligible_at ≥ enqueue(i)` and spacing `≥ q/w_s'`.

`C_i` is the number of items ahead of *i* that conflict with it on an area (§2.4). They hold the area one after another, so they serialise even when slots are free; for an item with no areas `C_i = 0` and the bound reduces to the slot term.

Assumptions, stated explicitly (CX-14 condition):

* **A1.** Items accepted at intake are at most `Q_cap`; overload is rejected at intake (§4.4), never accepted and shed.
* **A2.** A Run occupies a slot at most `T_run` of active time in total across all its segments (the wall-clock Budget, enforced by runner deadlines and the Budget backstop); parked time is excluded.
* **A3.** `S` ordinary slots are healthy and the Harness is live. While the runner is unavailable, the Data layer is down, or the process is restarting, the bound does not run; the clock is not extended, and a metric counts the time.
* **A4.** At most one probation chain (`k` suspects) is in flight.
* **A5.** The bound **excludes** items queued behind a Session whose head is `parked` or `blocked`: their wait is the park's lifetime ([§6.6](#66-session-reservation-and-successors)).
* **A6.** The bound also excludes items waiting for an area that a `parked` (`park: hold`) or `blocked` Run holds, and assumes areas are in state `ok` and `workspace.max_bytes` is not reached.

It is validated by a simulation in M3 (burst from one source, steady second source, parked heads, probation) before the numbers are published.

### 4.4 Bounded queue, rejection, TTL, schedule firings (FB-22)

* **Rejected at intake, before acceptance:** the Data layer refuses new ordinary items with `429` (rate or per-source share) or `503` (global `Q_cap` or the byte cap) with `Retry-After`, as RFC 9457 problem details. Nothing is accepted and then dropped, so the durability **Must** for Work items holds. `Q_cap` and the byte cap are per agent; a per-source cap (proposal 50% of `Q_cap`) stops one source filling the queue.
* **TTL:** a queued item may carry an operator-set TTL (per source or per schedule, default none). On expiry the Data layer moves it to `expired` and records an **Outcome** of kind `failed` with reason `expired` and delivers it like any Outcome. TTL and the wait bound do not apply to items queued behind a `parked` or `blocked` Session head.
* **Schedule firings** are Work items created by the Data layer at fire time (unique `(schedule_id, fire_time)`). If the queue is full the schedule's missed-run policy decides: `skip` records a skipped fire and an Outcome; `run-once` keeps one `deferred` fire per schedule, retried at each admission tick; repeated firings collapse into it.
* **Exempt from caps, TTL, shedding and rate limits:** internal items: answers, expiries, resumptions, cancellations, recovery. They are bounded by other means (§6.5).

### 4.5 Controls outside Run slots; borrowed capacity (CX-14, FB-22)

A reserved idle slot cannot work when `max_concurrent_runs = 1`, so controls do not use Run slots at all, and resumption and recovery get explicit borrowed capacity.

* **Controls** (cancel, answer or deny a Human request, expire, unblock, steer to a live Run) are not Runs and never enter the claim path. Their durable effect is one Data-layer transaction (the answer-exactly-once step of TD-5; the cancel transition; audit rows). Their in-process effect (stop a Run, kill its tools) is delivered over the Harness's existing `GET /v1/work/stream` and applied on the event loop. They have their own rate limit, are not counted in `Q_cap`, and work while every slot is busy. Every decision is audited with the actor.
* **Borrowed slots.** Items in the *resume* and *recovery* classes (`resumable`) have `D = 10 s` and go first at any free slot. If one has waited more than `resume_borrow_after` (proposal 30 s) with all `S` slots busy, it may start in one of `B` extra slots (default `B = 1`, set explicitly in config and therefore in the generated Compose). The claim transaction enforces `ordinary ≤ S` and `ordinary + borrowed ≤ S + B`, so the configured bound is a hard limit, not an overload valve. `B = 0` is allowed and means resumes queue behind running work.

### 4.6 Metrics (queue age and fairness)

`ao_work_queue_depth{priority,source}`, `ao_work_oldest_ready_age_seconds{priority,source}`, `ao_work_wait_seconds` (histogram, acceptance to claim), `ao_work_deadline_miss_total{priority,source}` (claimed after `deadline_at`), `ao_work_source_slot_seconds_total{source}`, `ao_work_rejected_total{reason}`, `ao_runner_slots{state}`, `ao_suspects`, `ao_probation_seconds_total`. Alert rule examples: oldest ready age > 2·`D` for 5 minutes; deadline misses > 0 with no parked heads; rejection rate sustained.

### 4.7 Maintenance jobs (FB-05 condition)

Maintenance jobs (extraction, consolidation, re-embedding) are `work_items` rows with `kind='maintenance'`: leased tables, epochs and incarnation ownership like Runs, no Session lock, no slot. **One writer per scope:** a partial unique index `ON work_items(scope_key) WHERE kind='maintenance' AND state='running'`. They run in a pool of `max_concurrent_maintenance` with the lowest class offset, and their recovery follows §5 including crash attribution (a poison maintenance job can crash the process as well as a Run). Budget floors and release times for maintenance are outside this document.

**Kinds and executors.** Two maintenance families share the table. *Harness-executed* jobs (extraction, consolidation, re-embedding, and `workspace_sweep`, which needs the runner's `fs.*` operations) are owned by an incarnation and use the Harness's maintenance pool. *Data-service-executed* jobs need no model and no runner: `erasure`, `erase_by_lineage` and `archive_rewrite` ([data-platform.md §6.2](data-platform.md#62-protocol)) are leased by the data service itself under the same epoch and one-writer-per-scope rules (`scope_key` is the erasure or archive scope), are not counted in `max_concurrent_maintenance`, are unaffected by the Harness's incarnation, and run first when the agent is in recovery mode. A `workspace_sweep` item names the areas its candidate paths lie in; it is operator-initiated, so its attachments are entitled by that request instead of by source configuration (§2.1), and they follow the normal rules (read-write, one writer at a time, the area-blocked rule of §4.2). The deletions it performs are reviewed by an operator beforehand and recorded per area.

### 4.8 Capacity at the decided targets

Maintainer decision 3 sets, per agent: up to 500 Runs a day, about 20 model calls per Run (10,000 a day), up to 4 concurrent Runs, bursts of 10 Triggers a second; up to 20 agents on one platform. The arithmetic the execution design depends on follows. The capacity model and the load test confirm or correct it; values marked as assumptions are not measured.

| Quantity | Value |
|---|---|
| Slot-seconds per agent per day at `S = 4` | 4 × 86,400 = 345,600 |
| Slot-seconds per Run if all 500 Runs used them | about 691 s (11.5 min) |
| Mean slot time per Run: 20 model calls at about 10 s each (model plus tools) | about 200 s, up to 300 s with heavier tools, so utilisation is about 30% to 45% **[assumption]** |
| Mean arrival | 500 a day, one every 173 s |
| Model-call rate | 10,000 a day, about 0.12 a second; not a constraint of the execution layer |
| Drain rate at `S = 4` and a 250 s mean | about 0.016 Runs a second, 57 an hour |
| A burst of 10 Triggers a second for 60 s | 600 Triggers: more than a day's volume, and about 10 hours of work at the drain rate |

Consequences for the design:

* **The queue cannot absorb a sustained burst, and is not meant to.** `Q_cap` bounds the wait: at `Q_cap = 100` (proposal) the tail of a full queue waits about 100 × 250 s / 4, roughly 1.7 hours. Beyond `Q_cap`, intake rejects with `429`/`503` and the orchestrator retries; dedup and coalescing in the intake design reduce the load further. Intake itself must sustain 10 requests a second including the rejection path (data platform).
* **Slots:** `S = 4`, `B = 1` is 5 runner containers per agent, so 100 slot containers and 100 egress networks for 20 agents, plus MCP hosts. The idle footprint of a slot is **[INFERENCE]** tens of megabytes; the M0.5 capacity model measures it, and the platform sizing belongs to [data-platform.md](data-platform.md).
* **Parked Runs:** if 10% of Runs park (50 a day) with a 7-day maximum, up to 350 could be parked at once. `max_parked_runs = 100` is therefore a deliberate cap with a defined denial path (§6.5), not a limit expected never to bind.
* **Scratch retention:** 500 Runs a day at an assumed 50 MB mean is 25 GB per 24 hours, above `scratch.retention_max_bytes` (20 GiB), so oldest-first eviction is expected on busy days; tune per agent.
* **Pooler:** every Run-scoped write is one short transaction, and the number of concurrent data-layer operations per agent is on the order of `S + B` plus maintenance, so the per-agent pool is small (sized in the platform design).
* **The load test uses the real runner and the broker**, not only the faux provider and a fake runner. A test that fakes them measures Postgres and omits the slots, which FB2-08 identified as the missing bottleneck.

---

## 5. Recovery

### 5.1 Startup sequence

1. Start with no claiming, `/ready` false. Obtain a token; `POST /v1/incarnations` (§3.3). The response lists the revoked items and the crash attribution result.
2. `hello{incarnation_id}` to every slot and every MCP host. Each supersedes its previous controller and reports `quiesced`. Slots and hosts that cannot be reached are `Unready` (§1.9).
3. For each recovered Work item, in deadline order, run the per-item recovery (§5.3 to §5.5) **before** the item is claimable.
4. Set `agent_state.mode = 'normal'` and begin admission, under the probation rule (§5.2).

### 5.2 Suspects, serial probation and solo crash counting (FB2-14)

Problem: with several Runs in the process, a crash cannot be attributed. Counting it against all of them fails innocent items.

At registration (§3.3), with `n` = number of items (any kind) `running` or `cancelling` under the dead incarnation:

| Previous incarnation | `n` | Effect |
|---|---|---|
| `closed` (clean drain) | any | Released items are plain `resumable`; no count, no suspect flag |
| `draining_since` set, then killed (deploy killed after grace) | any | Plain `resumable`; no count (a deploy is not evidence against an item) |
| unclean, not draining | 1 | `solo_crashes += 1`; `suspect = true` |
| unclean, not draining | ≥ 2 | **No count.** All `n` items get `suspect = true` |

* If `solo_crashes ≥ N` (`crash_limit`, default 3): the item is not resumed, and an operator review is raised as a Human request of kind `approval`, subtype `poison_review` ([orchestration-and-operators.md §9.1](orchestration-and-operators.md#91-two-kinds)). An item with a correlation ID moves to `blocked(poison_review)`, so that it keeps exactly one Result and its Session stays reserved; it gets that Result when the operator abandons it or `blocked_result_timeout` passes ([orchestration-and-operators.md §3.1, §3.6](orchestration-and-operators.md#31-one-result-per-work-item)). Any other item moves to `failed` with an **Outcome** of kind `failed`. `ao work retry <id>` applies to `blocked` items only: it resets the count and returns the item to `resumable` (operator action, audited). A `failed` item is terminal: the operator resubmits the Trigger, and a correlated item needs a new correlation ID (R6).
* **Serial probation.** While any item with `suspect = true` is `running`, the claim transaction allows no other item to run (ordinary, borrowed or maintenance). Suspects are resumed one at a time in deadline order. A suspect stays suspect until its resumed segment ends by `parked`, `done`, `failed` or `cancelled`; then the flag clears. A suspect that is released by a clean drain keeps its flag.
* **Solo by construction.** If the process crashes while a suspect is the only running item, that is a solo crash and increments its count. A poison item cannot hide behind concurrency: it either completes or parks without killing the process (cleared), or crashes alone and reaches `N` after at most `N` solo crashes. The cost to innocent items is bounded: each is delayed by at most `k·T_run` (the `k·T_run` term of the wait bound), and none is charged.
* Unclean exits not caused by an item (host reboot, `docker kill`, out-of-memory by a neighbour) are indistinguishable and can charge a solo item up to `N - 1` times; the operator can reset the count. This is accepted and stated.
* Items in `parked` are not running and are never suspects.
* Maintenance jobs follow the same rule.

### 5.3 The journal, unknown state, and what recovery does with it

A journal row is written at `start` (with the Run's epoch, committed before the call, §3.4) and completed with the result. The **idempotency key is deterministic**: `key = sha256(session_id ‖ tool_use_entry_id ‖ tool_use_id)`. It derives from the durable assistant entry, so every attempt at that call, in any incarnation, has the same key (CX-01 condition). `attempt` counts attempts.

Which calls are journalled: every call whose Effect class is workspace, external or destructive, and every call with an off-host (egress) declaration. Pure reads with no egress are not journalled; an interrupted one is closed with an `interrupted` tool result and may simply be repeated. Memory-class calls are Data-layer domain operations that commit their effect and their journal completion in one transaction (TD-5), so they are never `unknown`.

Recovery marks every `started` row of a revoked Run `unknown` (**I3** guarantees no later `start` raced it) and acts per class. The model is told in a Harness-written `recovered after interruption` marker entry that lists each unknown call by key.

| Effect class and declaration (operator-declared, bound to tool name and schema hash; undeclared is `none`) | Recovery action |
|---|---|
| workspace | `unknown`. No block; the identity checks (§5.5) guarantee that the scratch and the attached areas are the ones the Run left. The model inspects with read tools |
| external or destructive, `idempotency: key` (the downstream deduplicates on the key) | `unknown`; a re-issue of the same tool with the same canonical arguments in the resumed Run is assigned the *same key* (attempt + 1), under the normal approval policy |
| external or destructive, `idempotency: reconcile` (the tool declares a read-only status query) | The Harness runs the declared query as a journalled read, records its answer as the resolution, and tells the model |
| external or destructive, `idempotency: none` | **Recovery is blocked** for that item: it moves to `blocked(unknown_effect)` and a Human request of kind `approval`, subtype `effect_reconcile`, goes to the operator showing the call, its arguments from the stored Session entry, and the time. Decisions: `happened` (record a synthetic result, no re-run), `not_happened` (allow a re-issue under a **new** key and a new approval), `abandon` (fail the item). Audited. Nothing is re-run automatically |
| a class R call (`bash`, a script) interrupted in a Run whose egress profile was `broker` | Read the effect rows of the broker's `egress_log` for that Run and epoch since the call's `started_at` (§1.8 E3). No state-changing request: treat as `workspace`, above. One or more: treat the call as `external` with `idempotency: none`, unless its tool declaration says otherwise, so recovery is `blocked(unknown_effect)` and the Human request shows the trail (destination, method, request id, completed or not). A row left in `forwarded` or `unknown` with no completion is the half-done case; the operator decides `happened` or `not_happened` as above |

A recovery-created operator-review request (kind `approval`, subtypes `effect_reconcile`, `workspace_review`, `poison_review`, `restore_review`) is exempt from the admission caps of §6.5 (at most `S + B` can exist per crash, one per blocked item after a restore) and counts towards `max_blocked`.

### 5.4 Rebuilding the Run

After steps 1 to 3 above for an item: rebuild the Context from the Session log; close any `tool_use` without a result by appending the `interrupted` result entries; append the recovery marker; carry forward Budget totals (an in-flight model-call reservation of the dead incarnation is settled at its full reserved amount by the Data layer at registration, per the accounting design, §5.6); record the new `exec_identity`; claim (§4.1) as `resumable` with `epoch + 1`.

**Execution identity is recorded, not required to match** (FB-07 condition; routine deploys must not strand Runs). `exec_identity` = Harness and runner image digests, Extension versions, config hash, policy hash, price-table version. If it differs from the one in the Run's last claim, the Harness re-checks policy against the *new* configuration (a tool now denied is not run; the pending result says so) and adds a "deployment changed" note to the marker. Matching of the **workspace** is a different matter and is mandatory (§5.5).

### 5.5 Workspace identity and incarnation check

Every workspace tree has an identity `(id, incarnation, gen)` in a root-owned file `.ao/identity` at the root of its volume, which tool processes cannot write (§2.3): `/scratch/.ao/identity` for scratch (`id` is the `scratch_id`, new for every Run) and `<volume>/.ao/identity` for each area (`id` is the `area_id`, created when the volume is first initialised). `incarnation` increments when the volume's content is replaced by a restore or an operator reset; the supported restore and reset commands must do this and write the new value to the Data layer. `gen` increments at every `bind` for scratch and at every read-write attachment for an area. The Data layer records the scratch identity in `run_bindings` and the area identities in `areas` (`incarnation`, `gen`), in the claim that binds them (the supervisor returns the values at `bind`).

At every `bind` (a new Run: areas; a resume or a recovery: scratch and areas), the Harness passes the recorded values as `expect` and the supervisor compares them with the files:

| Situation | Result |
|---|---|
| Equal | Proceed |
| Different `id` (volume recreated or replaced, empty or foreign) | `identity_mismatch` |
| Same `id`, lower `incarnation` or `gen` than recorded (volume restored from an older snapshot) | `identity_mismatch` |
| Same `id`, higher than recorded (Data layer restored to an older point than the volume) | `identity_mismatch` |

* **Scratch mismatch.** The item moves to `blocked(workspace_mismatch)`, the Session stays reserved, a Human request of kind `approval`, subtype `workspace_review`, goes to the operator, and the Run is **not** resumed and not replanned silently (CX-05 condition). The operator may restore the correct volume and unblock, or explicitly authorise replanning with `ao work unblock <id> --workspace-reset`: the slot is wiped and given a new `scratch_id`, a system entry tells the model that the scratch was lost and which files it had created, and the external-effect history (journal) is kept untouched, so unknown external calls still need reconciliation (§5.3). Areas are not affected by a scratch reset.
* **Area mismatch.** The area becomes `quarantined`, so no other claim attaches it, and every item attached to it or claiming it becomes `blocked(area_mismatch)`. The operator, audited, chooses `ao area restore` (put the right volume back), `ao area adopt <name>` (accept the volume as it is: the Data layer takes over its identity, the label drops to `external`, and the provenance records the adoption) or `ao area reset <name>` (empty it under a new id). Blocked items are then unblocked.
* **After a restore** ([data-platform.md §5.6](data-platform.md#56-recovery-mode-fail-closed-per-agent)). Restore tooling that replaces a slot or area volume assigns a new `incarnation` and records the mapping from the old identity, so a restored volume always produces `identity_mismatch` and nothing relies on rollback detection. For an item in `blocked(restore_review)`, `ao work unblock <id> --accept-restored-workspace` records the restored scratch's new identity as the expected one (an area additionally needs `ao area adopt`); the Run then resumes on the restored files, and the journal's `unknown` handling (§5.3) reconciles anything after the checkpoint. `--workspace-reset` is as above.

Detection is guaranteed at attachment granularity: any rollback to a state older than the last `bind` (scratch) or the last read-write attachment (area) is caught. A snapshot taken after that point and restored over the same volume is indistinguishable from the live state, and then the journal's `unknown` handling is what reconciles. The supported restore procedure ([data-platform.md §5.6 and §5.8](data-platform.md#56-recovery-mode-fail-closed-per-agent)) **must** replace volumes through a command that assigns a new `incarnation` and records it, so that restore always produces a mismatch rather than relying on rollback detection.

A parked Run's exported scratch carries its identity inside the blob record (`{scratch_id, gen, sha256, bytes}`); `import` verifies the digest and the Data layer's record before the slot is bound.

### 5.6 Interfaces to other designs

* **Budget:** at registration the Data layer settles every open reservation of the dead incarnation at its full reserved amount, idempotently, and marks it `estimated` (CX-10, FB-12 conditions live in the accounting design; this document requires the hook and the ordering).
* **Restore:** after a restore, [data-platform.md §5.6](data-platform.md#56-recovery-mode-fail-closed-per-agent) puts the agent in recovery mode, in which every item that was `queued`, `running`, `resumable`, `parked` or `blocked` at the checkpoint becomes `blocked(restore_review)`, and intake, schedule catch-up, delivery and spending are held. Each such item has one `approval` request of subtype `restore_review`, which `ao recovery review` resolves in bulk. This document supplies the `blocked` state, its reason codes and the unblock path (§5.5); the restore procedure is data-platform.md's, and it calls `quiesce` before capture (§1.4).
* **Telemetry:** a span per `running` segment, linked to the previous segment; recovery attributes (`suspect`, `solo_crashes`, `exec_identity_changed`, `workspace_check`).

### 5.7 Failure handling

| Failure | Handling |
|---|---|
| Crash with 1 Run | §5.2: counted, probation, `failed` at `N` |
| Crash with several Runs | §5.2: serial probation, no counts |
| Crash during recovery step 3 | Nothing running is owned; the next registration repeats recovery; items stay `resumable` |
| Runner slot unreachable at recovery | Item stays `resumable`; admission for it waits; `/ready` reflects slot health |
| Workspace mismatch | §5.5 |
| Unknown external call, no idempotency | §5.3 `blocked` |
| Session log unreadable or an entry fails validation | `blocked(session_review)`; operator action |
| Policy now denies the item's pending tool | Result `denied: policy changed`; Run continues with a note |
| Two Harnesses started (compose recreated while old one lingers) | I1: the older one gets `409 stale_incarnation`, sweeps and exits; the runner refuses its lower incarnation |

---

## 6. Parked runs

### 6.1 Identity, Budget, vocabulary

A **Parked run** is a Run whose Work item is in state `parked`. The Run keeps its `run_id` and its Work-item row across parking. Each stretch of execution is a **segment** (`segment` counter, incremented at each transition into `running` from `parked`). The answer is not a new Run: it is the `parked → resumable` transition of the same Work item, as the glossary's **Parked run** entry says. No new `work_items` row is created, which keeps one Result per Work item (CX-06: the Run keeps its identity).

**Budget across segments:** turns and cost accumulate over the whole Run; wall-clock Budget counts **active time** only (`active_ms`), paused while `parked`. Parking happens at a turn boundary after a model response, so no model-call reservation is open at park time.

### 6.2 Turns with several tool calls (FB-06 condition)

When a model response contains tool calls `C = U ∪ G` (`U` ungated by policy, `G` needing a Human request; an `ask_user` call is always in `G`):

1. Run all of `U` first (journalled, results appended). Nothing in `G` starts.
2. If `G` is non-empty, **one** park transaction creates one Human request per call in `G` (kind `approval`, bound to the stored `tool_use` entry and its `args_hash`; kind `question` for `ask_user`, [orchestration-and-operators.md §9.1](orchestration-and-operators.md#91-two-kinds)) and moves the item to `parked`.
3. Each request is resolved independently (answer, deny, expiry, cancel, invalidation). The Run stays `parked` until **every** request of the park is resolved ("resume waits for all requests").
4. At resume the Harness executes the approved calls (each a journalled start that consumes its approval, §3.4) and appends their results; denied, expired, cancelled and invalidated calls already have their result entries (§6.4).
5. The Context builder emits one user message with all `tool_result` blocks in `tool_use` order, then any answer text after them, as the provider requires: results must immediately follow the assistant's tool-use message with nothing between, and text goes after all results ([Anthropic: handle tool calls](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls), [parallel tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/parallel-tool-use)). Result *entries* may be appended in any order; the builder reorders. The append-only Session is unchanged.

**I8, enforced by the Data layer:** while the Session's last assistant entry has unresolved `tool_use` ids, the only entries it accepts are `tool_result` entries for those ids. Audit and operator records go to the audit tables, not the Session. This is what makes a long park safe against the provider's ordering rule (FB-06 round 1).

### 6.3 State machine

Work item side is in §3.2. Human-request side:

```mermaid
stateDiagram-v2
    [*] --> open: park transaction
    open --> answered: answer (approve)  [CAS on state=open]
    open --> denied: answer (deny)       [CAS]
    open --> declined: addressee declines (question only) [CAS]
    open --> expired: data-layer timeout [CAS]
    open --> cancelled: cancel of the Run [CAS]
    open --> invalidated: config/policy/binding mismatch at resume check
    answered --> [*]
    denied --> [*]
    declined --> [*]
    expired --> [*]
    cancelled --> [*]
    invalidated --> [*]
```

* All transitions out of `open` are one compare-and-set on `state='open'` in a Data-layer transaction that also writes the audit row and (for non-approvals) the `tool_result` entry. This single step is the "atomic timeout transition": an answer and an expiry racing resolve to exactly one winner, and an answer consumed once cannot be replayed (CX-06).
* **The last open request** of a park moves the Work item `parked → resumable` in the same transaction.
* **Expiry is applied by the Data layer** with its own clock, whether or not the Harness is running (FB-06 condition). A Harness that is down simply finds the item `resumable` when it starts. After a Data-layer outage, `outage_grace` applies (§3.4).

### 6.4 Every exit appends a tool result (FB-06 condition)

| Exit | Who writes the result, and what | Run after |
|---|---|---|
| Approved answer | Harness at resume, after executing the call: the real result | Resumes |
| Denied | Data layer, in the answer transaction: `{is_error: true, "denied by <approver>"}`; the answer's free text is *not* in the result | Resumes |
| Expired | Data layer, in the timeout transaction: the configured default (deny) as above, reason `expired` | Resumes |
| Cancelled (Run or Session control) | Data layer, in the cancel transaction: `{is_error: true, "cancelled"}` for every pending call | Item becomes `cancelled`, Session released |
| Config or policy mismatch found at the resume check | Harness: `{is_error: true, "approval invalidated: policy or deployment changed"}`; may open a new request (a new segment parks again) | Continues |
| Workspace or unknown-effect block | Not an exit from `parked` (those are `resumable` items) | See §5 |
| Question answered | Data layer, in the answer transaction: the answer text as a data block at trust `min(user, the Run's exposure level at park, the answering credential's ceiling)` | Resumes |
| Question declined | Data layer: `{is_error: false, "the user declined to answer"}` | Resumes |
| Question expired, `on_timeout: no_answer` | Data layer, in the timeout transaction: `{is_error: false, "no answer was given within <duration>"}`; with `cancel_run` the item is cancelled instead | Resumes, or the item becomes `cancelled` |
| Question with no addressee and `when_no_addressee: refuse` | Data layer, at creation, with no park: `{is_error: true, "no one can be asked"}` | Continues |

Results written by the Data layer carry trust `system`; they are static text from the transaction, never model- or user-supplied.

**The answer's free text cannot raise the Run's trust.** It is entered into the Context as a data block stamped with trust no higher than the Run's exposure level at park time ([trust-and-egress.md §1.4](trust-and-egress.md#14-exposure)); a question answer is also capped at `user` and at the answering credential's ceiling ([orchestration-and-operators.md R8](orchestration-and-operators.md#05-invariants)), and an approval's comment at the approver's authenticated trust. This is a ceiling, never a floor, and neither text can satisfy an effect gate.

### 6.5 Resource bounds on parked obligations (CX2-07, FB2-22)

Parking releases an execution slot, which `max_concurrent_runs` does not count. Four separate bounds cover the population the slots no longer limit; each applies per agent and per source and is enforced **where the obligation is created**.

| Bound | Counted | Default (proposal) | Enforced at | Over the bound |
|---|---|---|---|---|
| `max_parked_runs` | items in `parked` | 100 total; 20 per source | the park transaction | The gated call is **denied** immediately: `tool_result` `{is_error: true, "approval capacity exhausted"}` is appended, audited, and the Run continues; no obligation was created |
| `max_reserved_sessions` | Sessions with a reserving item (`running`, `cancelling`, `parked`, `resumable`, `blocked`) | 100 | claim of a new Session | New Sessions are not claimed; intake refuses new keyed-thread Sessions with `503` |
| `session_backlog_max` | items queued behind one Session head | 10 (5 when the head is `parked` or `blocked`) | **intake** | `429` for the source, problem type `session-busy`, naming the parked Run |
| `max_parked_bytes` | `retained_bytes` summed over parked items: pending tool-call arguments, request payloads, successor payloads, scratch stash blobs | 2 GiB | the park transaction and intake of successors | Park denied as above; successor refused with `503` |

* `retained_bytes` is maintained per item in the transaction that changes it; the stash size is added when the stash blob is registered (§6.8); the park transaction fails if the stash would exceed `max_stash_bytes` (§6.8).
* **Maximum lifetime.** `human_requests.max_timeout` (default 7 days) caps every request's `expires_at`; configuration with a longer `default_timeout` fails validation. A parked Run is thus guaranteed to leave `parked` within that time.
* **Exemptions are bounded.** Items queued behind a `parked` Session head are exempt from shedding, aging, TTL, crash counts and the dedup window (ledger FB-06): they still count towards `session_backlog_max`, `max_parked_bytes` and `Q_cap`. Their dedup keys live until they are claimed plus the normal window, so a duplicate arriving after 24 h of parking is still recognised, at most `session_backlog_max` keys per Session.
* **No silent shedding.** Everything above is explicit rejection (`429`/`503`) or an explicit audited denial, never an accepted-then-dropped item.
* **Blocked items** are also capped: at `max_blocked` (default 20) admission of new Runs halts, `/ready` stays true and `/status` shows `degraded: operator_review_backlog`, because blocked items cannot be rejected after the fact.

### 6.6 Session reservation and successors

* The Session lock is held from the first claim through every `parked` and `resumable` period until the continuation reaches a terminal state ("the reservation holds until the continuation finishes", CX-06). No Run can interleave into a parked thread, which is what keeps I8 true.
* A user on a keyed thread who sends "cancel that" uses a **control** (§4.5): authorised for the original principal or an operator, audited, never queued. It cannot approve anything.
* Steering a parked Run attaches the message to the Run; it is appended after the tool results on resume and counts in `session_backlog_max`.
* Claiming a `resumable` Run goes through the claim transaction (§4.1), which checks the epoch and the incarnation, so a resumed Run is fenced like any other (CX-06 clarification).

### 6.7 Operator-visible expiry and cancel (CX2-07)

All of these are operator-surface operations on the data service, audited with the operator principal; the `ao` CLI names are provisional.

| Operation | Effect |
|---|---|
| `GET /v1/operator/parked`, `ao parked list` | Each parked Run: `run_id`, source, Session, age, `expires_at`, requests with kind and tool, `retained_bytes`, number of queued successors, and the oldest successor's age |
| `ao parked expire <run>` | Apply the configured default now to all open requests (same CAS as timeout) |
| `ao parked cancel <run>` | Cancel path of §6.4 |
| `ao parked sweep --older-than 3d --action expire\|cancel [--source S]` | Bulk form; dry-run by default |
| `/status` | `parked_runs`, `reserved_sessions`, `parked_bytes`, `blocked`, each with its cap, and `oldest_parked_age` |

Metrics and alerts: `ao_parked_runs`, `ao_parked_retained_bytes`, `ao_reserved_sessions`, `ao_parked_oldest_age_seconds`, `ao_park_denied_total{reason}`, `ao_session_backlog_rejected_total`; alert on any park denial within 5 minutes, on usage above 80% of any cap, and on `oldest_parked_age` above 80% of `max_timeout`.

**Authority.** Every operation above is an operator-surface call by an individual operator principal holding the role it needs ([orchestration-and-operators.md §8.2, §8.5](orchestration-and-operators.md#85-the-authorisation-function)); a `service` credential can cancel only its own correlated work (`work.cancel_own`). The answer transaction records the principal, and the relay if there is one, and checks its authority for the request kind: approvals by operators with the approve right; questions by the addressee or an operator with `requests.answer_any` ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)).

### 6.8 The workspace of a parked Run

A parked Run must not pin a slot or a writer lock for up to days, and its files must survive.

* **Scratch is stashed.** At park, after the `U` calls finish: `unbind(export)` streams the scratch as a tar to the Harness, which writes it as a content-addressed blob (a pin keeps it until the Run is terminal) and registers `{scratch_id, gen, sha256, bytes}` in `run_bindings`; then the slot is wiped and freed. At resume the claim picks a free slot whose placement fits the Run's areas, `import` extracts under uid `T` (the Harness never parses the archive), identity is verified against the record, and the Run continues. It may land in a different slot. Because the archive is a blob, it is covered by the Data layer's retention, backup and erasure machinery, and it works across Kubernetes pods without a shared scratch volume.
* **Areas are released by default.** Each area declares `park: release` (default) or `park: hold` (§2.1). With `release`, the attachments are dropped at park and the claim re-acquires them at resume (the area-blocked rule of §4.2 applies; a Run whose area is busy waits as `resumable`). If an area's `gen` changed while the Run was parked, the recovery marker tells the model which areas changed and who wrote them (§2.4). With `hold`, the attachment is kept while parked, so Runs that conflict wait; use it only where release is unsafe, such as a half-done change in a shared working tree. It is bounded by `human_requests.max_timeout`, shown in `ao parked list` and counted in `max_parked_runs`.
* **Size limit.** `max_stash_bytes` per Run (proposal 256 MiB). A scratch larger than that cannot be stashed, so the park is denied like a cap breach (§6.5), with the reason `workspace too large to park`. Scratch is throwaway by definition: what must survive belongs in an area or an artefact.
* **Cancel, or expiry that ends the Run:** the stash becomes the retained archive with a new 24-hour pin (§2.5), then blob GC removes it.

---

## 7. Parameters

All are configuration with the stated defaults as proposals. Capacity targets are decided ([§4.8](#48-capacity-at-the-decided-targets)); the values below follow from them and are confirmed by the capacity model and the load test. Slot-count, network and TLS values live in the deploy descriptor, not in `agent.yaml`.

| Parameter | Default | Section |
|---|---|---|
| `max_concurrent_runs` (S) | 1 | §4.1 |
| `max_borrow` (B), `resume_borrow_after` | 1, 30 s | §4.5 |
| `max_concurrent_maintenance` | 1 | §4.7 |
| Class offsets `D` (high / normal / low / resume) | 30 s / 5 min / 1 h / 10 s | §4.2 |
| Quantum `q`, source weight `w` | 60 s, 1 | §4.3 |
| `Q_cap`, per-source share, byte cap | 100, 50%, set by the capacity model | §4.4, §4.8 |
| `crash_limit` (N) | 3 | §5.2 |
| `loop_stall_exit` | 10 min | §3.4 |
| `shutdown_grace`, container `stop_grace_period` | 60 s, ≥ 90 s | §3.5 |
| `outage_window`, `outage_grace` | 15 min, 15 min | §3.4 |
| Budget backstop grace | 5 min | §3.4 |
| `max_parked_runs` (total / per source) | 100 / 20 | §6.5 |
| `max_reserved_sessions` | 100 | §6.5 |
| `session_backlog_max` (normal / behind parked) | 10 / 5 | §6.5 |
| `max_parked_bytes` | 2 GiB | §6.5 |
| `max_stash_bytes` | 256 MiB | §6.8 |
| `human_requests.max_timeout` | 7 d | §6.5 |
| `max_blocked` | 20 | §6.5 |
| Runner `out_cap`, per-call deadline default | 10 MiB, from tool policy and Budget | §1.4 |
| Kubernetes keepalive idle / interval / count / user timeout | 30 s / 10 s / 3 / 60 s | §1.7 |
| `workspace.scratch.retention`, `retention_max_bytes`, `max_bytes` | 24 h, 20 GiB, 5 GiB | §2.5, §2.6 |
| `workspace.max_bytes` (per agent), area `max_bytes` | 80 GiB, set per area | §2.6 |
| Soft-quota sampling interval, overshoot grace | 30 s, 110% | §2.6 |
| Area `sharing`, `park`, `placement` | `shared-read`, `release`, `all-slots` | §2.1, §6.8 |

---

## 8. Acceptance tests and verification plan

The M0.5 sandbox spike must show each of the following on Linux and Docker Desktop (macOS) before the design is called proven; each is a test in the conformance suite afterwards. Failures change the design, not the test.

| # | Test |
|---|---|
| S1 | As `T` with no supplementary groups: `connect()` to the control socket fails; `ls /ctl` fails; every directory under `/areas/rw` and `/areas/ro` is untraversable; `/proc/<supervisor>/{environ,fd,mem}` unreadable |
| S2 | As `T`: `unshare -U`, `unshare -m`, `mount`, `setns`, `ptrace` of the supervisor, and `connect()` to any address other than the broker all fail |
| S3 | A sibling slot's scratch path does not exist in this container; the Docker socket path does not exist; no `/dev` entries beyond the default set |
| S4 | Self-check refuses to become ready when: a capability is added, `no-new-privileges` is off, `agent/` is mounted writable, a bind mount is present, an area is mounted where it is not placed, an unexpected interface or route exists |
| S5 | Harness `kill -9` at a random moment: within 2 s no process with uid `T` exists in any slot, including double-forked, `setsid` and fork-bomb cases; the next `hello` reports `quiesced: true`; the slot bindings are closed and the broker's connections for those slots are dropped |
| S6 | A higher-incarnation `hello` supersedes and sweeps; a lower one is refused |
| S7 | `fs.*` operations refuse symlink and `..` escapes (`RESOLVE_BENEATH`), including a symlink from scratch into an area the Run is not attached to |
| S8 | `exec` deadline is enforced with the Harness event loop blocked |
| S9 | Workspace identity, for scratch and for an area: recreate, restore-older and restore-newer volume cases each yield `identity_mismatch`; `T` cannot rename, replace or delete `.ao` or `data` |
| S10 | `export` then `import` into a different slot reproduces the tree; a tampered archive is rejected by digest |
| S11 | Named-volume permission semantics: `0750` / `0660` with `setegid` creation works without `CHOWN` |
| S12 | S1 to S11 and S14 to S21 on Docker Desktop for macOS (Linux VM) |
| S13 | Kubernetes (later): with and without a NetworkPolicy-enforcing CNI, self-check 3 passes and fails closed respectively |
| S14 | Area gates: with no gate group, `/areas/rw/<id>` and `/areas/ro/<id>` fail with `EACCES`; with `G_ro` only, reads succeed, writes fail with `EROFS` and the rw path fails with `EACCES`; with `G_rw`, writes succeed. Repeated on the shared filesystem of a Kubernetes deployment (later) |
| S15 | A file created in an area from slot 1 can be modified, `chmod`-ed and used by `git status` from slot 2, with no ownership warning |
| S16 | Attachment rules: two writers never attach; a writer and a reader of a `shared-read` area never coexist; `exclusive` admits one; concurrent claims over overlapping area sets do not deadlock; a crash keeps the attachments until the Run resumes or an operator resolves it |
| S17 | Quota: a scratch over its limit stops the call with `workspace_quota`; an area over its limit becomes `over_quota` and refuses read-write attachments |
| S18 | Broker route: from a slot only the broker is reachable (a public address, the host gateway, a sibling slot's subnet, the metadata address and an external DNS name all fail); the source network identifies the slot; a closed binding or a stale epoch is refused; with the broker down the tool sees a failure and the Run continues |
| S19 | Gate directories: nested volume mounts under the `tmpfs` at `/areas` work, and the supervisor sets mode and group on the gate directories without `CAP_CHOWN` |
| S20 | MCP host: the stdio relay works; the server is killed on connection loss; it has no workspace; it obeys the same egress rule with its own identity |
| S21 | Freeze: `quiesce{mode: freeze}` stops every tool process (including double-forked and `setsid` ones) within 1 s, the call deadline clocks do not advance while frozen, `unquiesce` resumes the processes with their state intact, and a frozen slot refuses `exec` and `fs.write`; with `mode: drain` a call still running at the timeout leaves `quiesced: false` |

Recovery and fencing, tested with the fake runner and real Postgres, and the whole suite also run through PgBouncer in transaction mode: a stale write after an ownership change is rejected and not applied; a write and an ownership change racing (many iterations) never leave a write applied after the change; `kill` at each step of the claim, park, answer, expire and complete transactions; two Harness instances; crash counting under 1, 2 and 4 running items; probation order; drain then `SIGKILL`; scratch and area identity mismatches; each row of §5.3, including the effect-trail row; area-blocked selection without overtaking; attachments held across crash and drain and released at park; park and resume with an area whose `gen` changed; scratch retention and oldest-first eviction; the parked-bounds table under a source that parks continually (the denial path, no accepted-then-dropped item); expiry versus answer race; a Session never receiving a foreign entry while its tool results are pending; the wait-bound simulation of §4.3 including area conflicts.

---

## 9. External facts relied on

| Fact | Source |
|---|---|
| Docker's default seccomp profile permits `clone`/`clone3` with namespace flags (including `CLONE_NEWUSER`), `unshare`, `setns`, `mount` and `umount2` only with `CAP_SYS_ADMIN`; it allows `setresuid`, `kill`, `openat2` and `landlock_*` | [moby/profiles `default.json`](https://github.com/moby/profiles/blob/main/seccomp/default.json); [Docker seccomp docs](https://docs.docker.com/engine/security/seccomp/) |
| Docker's default capability set includes `SETUID`, `SETGID`, `KILL`, `CHOWN`, `DAC_OVERRIDE`, `NET_RAW`, `SYS_CHROOT` | [moby `oci/caps/defaults.go`](https://github.com/moby/moby/blob/master/oci/caps/defaults.go) |
| `--network none` leaves only a loopback device | [Docker none driver](https://docs.docker.com/engine/network/drivers/none/) |
| `docker stop` sends `SIGTERM`, then `SIGKILL` after the timeout, 10 s default on Linux | [docker stop](https://docs.docker.com/reference/cli/docker/container/stop/) |
| Docker Desktop volumes live in its Linux VM, not on the host filesystem | [Docker docs: volumes and bind mounts](https://docs.docker.com/guides/docker-concepts/running-containers/sharing-local-files) |
| `kill(-1, sig)` signals every process the caller may signal except PID 1 and, on Linux, itself | [kill(2)](https://man7.org/linux/man-pages/man2/kill.2.html) |
| Connecting to a Unix stream socket requires write permission on the socket file; creating one requires write and search permission on the directory | [unix(7)](https://man7.org/linux/man-pages/man7/unix.7.html) |
| `openat2` with `RESOLVE_BENEATH` and `RESOLVE_NO_MAGICLINKS` blocks escapes from a directory | [openat2(2)](https://man7.org/linux/man-pages/man2/openat2.2.html) |
| `TCP_KEEPIDLE`, `TCP_KEEPCNT`, `TCP_USER_TIMEOUT` close dead TCP connections in the kernel | [tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html) |
| `SELECT … FOR SHARE` blocks concurrent `UPDATE` (a `FOR NO KEY UPDATE`-level lock) of the same row until commit | [PostgreSQL explicit locking](https://www.postgresql.org/docs/current/explicit-locking.html) |
| `faulthandler.dump_traceback_later(timeout, exit=True)` dumps tracebacks and exits from a watchdog thread | [Python faulthandler](https://docs.python.org/3/library/faulthandler.html) |
| Pod Security Standards: `hostPath` volumes forbidden at *baseline*; *baseline* permits adding `SETUID` and `SETGID`; *restricted* permits only `NET_BIND_SERVICE` | [Kubernetes PSS](https://kubernetes.io/docs/concepts/security/pod-security-standards/) |
| NetworkPolicy: an egress-isolated pod may open only listed connections; reply traffic of allowed connections is implicit; enforcement requires a supporting network plugin | [Kubernetes NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/) |
| Processes started by `kubectl exec` keep running after the client disconnects | [kubernetes/kubectl#1076](https://github.com/kubernetes/kubectl/issues/1076) (issue report, not a specification) |
| Anthropic Messages API: tool results must immediately follow the tool-use message, `tool_result` blocks first, text after; one result per `tool_use`, including for calls not run | [handle tool calls](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls), [parallel tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/parallel-tool-use) |
| PgBouncer transaction pooling does not support `SET`/`RESET`, `LISTEN`, `PREPARE`/`DEALLOCATE`, session-level advisory locks or `PRESERVE`/`DELETE ROWS` temp tables | [PgBouncer feature map](https://www.pgbouncer.org/features.html) |
| A Compose network with `internal: true` is externally isolated | [Compose networks](https://docs.docker.com/reference/compose-file/networks/) |
| A path lookup without search permission on a directory fails with `EACCES` | [path_resolution(7)](https://man7.org/linux/man-pages/man7/path_resolution.7.html) |
| `ReadWriteOnce` volumes can still be used by several pods on the same node | [Kubernetes PersistentVolumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/) |
| The Docker daemon has a `--default-address-pool` option for network subnets | [dockerd reference](https://docs.docker.com/reference/cli/dockerd/) |

Not verified against a primary source (**[INFERENCE]**): Docker Desktop for macOS behaves as Linux for uid and mode semantics on named volumes; `/proc` visibility under every supported kernel and Yama setting; the effective-gid socket-creation trick and the group change on gate directories on every volume driver; nested volume mounts under a `tmpfs`; the same volume mounted twice, read-write and read-only, in one container; gate-group semantics on network filesystems; whether Docker's embedded DNS resolves external names on an `internal` network; the number of Docker networks the daemon's address pools allow; the sweep's behaviour under a sustained fork storm at the configured `pids_limit`; that `kill(-1, SIGSTOP)` under uid `T` freezes every tool process and `SIGCONT` resumes them intact (S21). Each is an acceptance test in §8.

---

## 10. Findings closed

Round-1 conditions are those in the rebuttal ledger.

| ID | Condition or finding | Section |
|---|---|---|
| CX-02 | Separate container or pod; unprivileged; no host namespaces, devices, daemon; only the calling Run's workspace (scratch never shared; areas reachable only when attached); tools cannot reach the control socket | §1.3, §1.4, §1.5, §1.7, §1.11, §2.3 |
| FB-01 | Separate pod in Kubernetes (not a sidecar); socket on its own volume with the runner as server only; `agent/` never writable; fail closed | §1.3, §1.4, §1.7, §1.9 |
| Maintainer decision 6 | Docker always; no local unsafe mode | §1.9, §1.10 |
| CX-01 | Claim epoch on every run-scoped write; journal start gates effects; started actions unresolved on takeover; never reissued without reconciliation; same idempotency key across attempts; block where downstream idempotency is unavailable | §3.3, §3.4, §5.3 |
| FB-03 | Epoch check in the same transaction as the write; Session lock carries the epoch and transfers atomically; on 409 kill the tool and stop the Run; heartbeat replaced by incarnation ownership, a loop-stall watchdog and the Budget backstop | §3.3, §3.4 |
| CX-06 | `work_items` state machine; parked outside recovery; reservation holds until the continuation finishes; claiming a resumed Run checks the epoch; answers and controls audited; admission from Session heads before priority; atomic timeout transition | §3.2, §4.1, §4.2, §6.3, §6.6 |
| FB-06 | Run identity and Budget across parking; every exit appends a tool result; several calls in a turn; expiry by the Data layer; successors exempt from shedding, aging, crash counts and dedup window; answer text cannot raise trust; Session ordering vs provider constraint | §6.1–§6.6 |
| CX-05 | Verify workspace volume identity and incarnation on restart; a lost workspace blocks resumption until restored or an operator authorises replanning with effect history kept | §5.5 |
| FB-07 | Execution identity recorded, not required to match; lease owner per process incarnation; concurrency count enforced in the claim, excluding Parked runs; (shared-storage takeover items closed by scope) | §3.3, §4.1, §5.4 |
| CX-14 | Wait-time bound under explicit assumptions; fair sharing composed with deadline selection; controls outside Run slots; borrowable capacity within a configured bound; queue-age and fairness metrics | §4.2, §4.3, §4.5, §4.6 |
| FB-22 | Deadline selection with a stated bound; full queue rejected at intake; TTL recorded as an Outcome; schedule firings under a full queue; internal items exempt; bound and TTL exclude parked-thread successors | §4.2, §4.4, §6.5 |
| FB-13 (execution parts) | Drain on `SIGTERM` at a turn boundary; outage not counted as a crash; no lease expiry to suspend after downtime | §3.4, §3.5 |
| FB-05 (execution parts) | Maintenance jobs leased with epochs and one writer per scope | §4.7 |
| FB2-10 | Per-Run mount isolation without privilege (static slot pool, per-slot scratch volume, area gates); kill on connection loss (uid sweep); Kubernetes transport chosen | §1.3, §1.6, §1.7, §2.3 |
| FB2-13 | Owner is a process incarnation; no wall-clock expiry or heartbeat in a live process; restart identifies stale ownership by incarnation | §3.3, §3.4 |
| FB2-14 | Suspects resumed serially; only solo crashes counted | §5.2 |
| FB2-27 | Test-only runner fake that production config cannot select | §1.10 |
| CX2-09 | "No network" narrowed to untrusted process and file execution; trusted Harness-side tools and network clients enumerated | §1.1 |
| CX2-07 | Bounds on parked continuations, reserved Sessions, retained bytes, per source and total, enforced before the obligation exists; operator-visible expiry and cancel | §6.5, §6.7 |
| FB2-22 | Per-Session cap rejected at intake | §6.5 |
| CX-10 (hook) | Dead-incarnation reservation settlement ordering | §5.6 |
| CX-04, CX2-01 (hook) | `quiesce` for every slot, new `incarnation` for any volume replaced by a restore, `blocked(restore_review)` | §1.4, §5.5, §5.6 |
| FB2-11 | Workspace model: persistent areas with provenance and trust labels, per-Run scratch with 24-hour retention, one writer at a time, size limits | §2 |
| FB2-03, FB2-04 (execution parts) | The runner's only route is the credential broker; effect credentials are never in the runner or the Harness (approval enforcement at the broker is in trust-and-egress.md); stdio MCP servers in their own sandboxed containers under the same rule; effect trail for recovery | §1.1, §1.8, §5.3 |
| FB2-08 (execution parts) | Capacity arithmetic at the decided targets; queue, slot, parked and retention consequences; load test with the real runner and broker | §4.8 |
| FB2-05, FB2-09 (execution parts) | Compatibility with one data service routing by credential and a database per agent behind PgBouncer: transaction-scoped constructs only | §3.4 |
| CX2-07 (update) | Parked-bound defaults at the decided capacity; stash bytes counted | §6.5, §6.8 |
| CX2-06, FB2-12 (execution parts) | Correlated Work items keep exactly one Result: the crash limit lands in `blocked(poison_review)`, `ao work retry` applies to `blocked` items only, `blocked_result_timeout` ends a block with its Result; the terminal transaction writes the Result and its delivery rows | §3.2, §5.2 |
| FB2-15 (execution parts) | Two Human-request kinds (`approval`, `question`) with subtypes; the authority check is recorded per kind | §3.1, §6.2 to §6.4, §6.7 |
| FB2-06 (execution parts) | The Harness has no inbound listener and no Channel adapter; deliveries are made by the delivery worker | §1.1 |
| CX2-08, FB2-20 (execution parts) | Maintenance kinds `erasure`, `erase_by_lineage`, `workspace_sweep` and `archive_rewrite` | §4.7 |
| CX2-01, FB2-07 (execution parts) | `quiesce` mode `freeze`; restore tooling that always produces an identity mismatch; `--accept-restored-workspace`; per-item `restore_review` requests resolved in bulk | §1.4, §5.5, §5.6 |

---

## 11. Decisions applied and remaining open items

### 11.1 Decided by the maintainer and applied in this document

| Decision | Applied in |
|---|---|
| 1. Workspace model: persistent areas per agent, mounted on demand, one writer at a time, provenance per area; per-Run scratch with 24-hour retention; artefact blobs and commits through the broker; size limits per area and per agent | §2, §1.3, §1.5, §5.5, §6.8 |
| 2. Egress: the runner's only route is the credential broker with per-agent allowlists; credentials never in the runner or the Harness; stdio MCP servers in their own sandboxed containers under the same rule | §1.1, §1.8, §5.3 |
| 3. Capacity per agent: 500 Runs a day, about 20 model calls per Run, 10,000 a day, 4 concurrent Runs, bursts of 10 Triggers a second, 20 agents per platform | §4.8, §6.5, §7 |
| 4. Topology A: one data service routing by agent credential, one Postgres with a database per agent behind PgBouncer | §3.3, §3.4, §0 |
| 5. Trust gated at sinks, exposure derived by the data platform, per-credential ceilings and signed provenance on Outcomes; credential broker and egress proxy ([trust-and-egress.md](trust-and-egress.md), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md), [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)). Exposure never changes a Run's tools or egress profile; area labels feed exposure at `bind` and do not restrict attachment | §1.1, §1.8, §2.2, §6.4 |
| 6. Orchestrator contract and operator principals: correlated Work items end in one Result; two Human-request kinds, `approval` and `question`; individual operator principals; service credentials never approve ([orchestration-and-operators.md](orchestration-and-operators.md), [ADR-0019](../adr/0019-orchestrator-contract-and-operator-principals.md)) | §3.2, §5.2, §6.2 to §6.4, §6.7 |
| 7. Erasure complete inside the platform, with lineage cascade ([data-platform.md §6](data-platform.md#6-erasure-inside-the-platform)) | §4.7, §11.3 |
| 8. Fleet backup with a bounded pause and a fail-closed recovery mode ([data-platform.md §5](data-platform.md#5-backup-and-restore)) | §1.4, §5.5, §5.6 |
| 9. Inbound Channels are ingress-gateway adapters or connector containers; the Harness has no inbound listener | §1.1 |

### 11.2 Still open

| Item | What is left open here | Designed to work either way because |
|---|---|---|
| Sandbox spike | Linux and Docker Desktop results for every **[INFERENCE]** acceptance test of §8 | Failures change the design, not the test |
| Numbers: `S`, `B`, `Q_cap`, parked bounds, stash and scratch sizes, the idle footprint of a slot | The capacity model (M0.5) and the load test with the real runner and broker | The mechanisms do not depend on the values |
| Atomic workspace snapshots on Docker `local` volumes | Whether the supported Compose layout must require a snapshot-capable volume ([data-platform.md §5.2](data-platform.md#52-the-fleet-checkpoint-a-bounded-pause-that-does-not-copy-the-database), test P8) | `quiesce` has modes `drain` and `freeze`; the checkpoint records `exact` or `crash-consistent` |
| Kubernetes | Pod-per-slot transport and shared area volumes | §1.7 fixes the protocol now; S13 and S14 are repeated there |
| MCP servers that need workspace files | Unsupported; use a class R tool ([trust-and-egress.md §13](trust-and-egress.md#13-decisions-applied-and-remaining-open-items), item 12) | §1.8 |

### 11.3 Data classes for the erasure inventory

[data-platform.md §6.1](data-platform.md#61-reach) lists these in the platform's erasure inventory. Archives and stashes are ordinary Data-layer blobs and follow its rules.

| Data class | Erasure |
|---|---|
| Scratch archives (§2.5) and stash blobs of parked Runs (§6.8) | Blob cascade and GC; erasure overrides their pin |
| Area contents | `workspace_sweep` maintenance item (§4.7): candidates from the subject index and the keyword sweep, reviewed by an operator before deletion |
| Area provenance rows (`area_writes`) | Run and Work-item IDs and trust labels, no content; removed with the Run's records |
| Effect rows of the broker's `egress_log` | In the cascade; paths can contain personal data ([trust-and-egress.md §5.7](trust-and-egress.md#57-the-request-log)) |
| `recovered` marker entries | Session entries; follow Session redaction |
| Runner-buffered output | Never persisted |
| A slot's scratch after `wipe` | Deleted at wipe; nothing remains |
