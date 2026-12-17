# Execution: tool runner, Work items, recovery and Parked runs

Design for how a **Run** executes safely and survives failure inside one agent process, under [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) (one process per agent, a few concurrent **Runs**, no replicas, external orchestrator) and [ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md) (the tool runner). Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md) or in [§0](#0-scope-and-vocabulary).

Nothing here is implemented. Numbers marked *proposal* are defaults to be confirmed by the capacity model; nothing else in the document depends on their values. Statements marked **[INFERENCE]** are not verified against a primary source and are named acceptance tests for the M0.5 sandbox spike ([§8](#8-acceptance-tests-and-verification-plan)).

The design applies these decisions ([§10.1](#101-decisions)): a workspace of private persistent **areas** (one copy per slot) plus per-Run **scratch** ([§2](#2-workspace-persistent-areas-and-scratch)); egress only through the credential **broker** ([§1.8](#18-egress-route)); capacity per agent of up to 500 Runs a day, about 20 model calls per Run, 10,000 model calls a day, up to 4 concurrent Runs, bursts of 10 Triggers a second, up to 20 agents per platform ([§4.8](#48-capacity-at-the-decided-targets)); and one data service routing by agent credential to one Postgres with a database per agent ([data-platform.md](data-platform.md)). Trust, approvals and the broker's policy are in [trust-and-egress.md](trust-and-egress.md); the machine contract (correlation IDs, the **Result**), operator principals and the **Human request** kinds are in [orchestration-and-operators.md](orchestration-and-operators.md). This document references them and does not repeat them. What remains open is in [§10.2](#102-still-open).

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
10. [Decisions, open items and the erasure inventory](#10-decisions-open-items-and-the-erasure-inventory)

---

## 0. Scope and vocabulary

**In scope:** the executor for untrusted process and file execution; its workspace (private persistent areas and per-Run scratch) and its egress route to the broker; the Work-item state machine, ownership, fencing and admission inside one agent; restart recovery; Parked runs and their resource bounds.

**Out of scope (owned elsewhere):** trust computation, approval binding, and the credential broker with its allowlists and policy ([trust-and-egress.md](trust-and-egress.md)); the data platform, meaning one data service routing by agent credential to a database per agent ([data-platform.md](data-platform.md)); Budget accounting formulae; intake rules, schedules and delivery; backup and restore; erasure; telemetry. "The Data layer" in this document is that data service as one agent sees it. Where this document needs something from one of these, it names the interface it requires.

**Build order.** From M1 the runner protocol and the write guard carry `incarnation_id`, `epoch` and the `cursor_generation` of `hello` with trivial values (one incarnation, epoch 1, one generation); M1 ships one slot and one supervisor. In M1 a Harness restart ends every interrupted Run `failed(interrupted)` with a Result: there is no recovery claim, probation or repair. The journal, the effect gate and recovery ([§3.3](#33-incarnations-identifying-stale-ownership), [§5](#5-recovery)) arrive in M2, since M1 performs no credentialed effects. Later milestones add the recovery, journal, fencing and slot depth specified here, not new fields.

New terms. The glossary carries **Incarnation**, **Epoch**, **Suspect**, **Tool runner**, **Slot**, **Private area**, **Scratch area** and **Broker**; this document says "area" for a **Private area** and "scratch" for a **Scratch area**, and uses **Supervisor**, **Reaper** and **Workspace identity** only here:

| Term | Meaning |
|---|---|
| **Incarnation** | One life of the Harness process, from its registration with the Data layer until it exits. Identified by a monotonically increasing integer `incarnation_id` minted by the Data layer. The owner of a running Work item is an incarnation, not a wall-clock lease. |
| **Epoch** | A per-Work-item monotonically increasing integer. Every run-scoped write carries the epoch it was authorised under; any change of ownership increments it. |
| **Tool runner** | The container (one per **slot**) that executes every untrusted process or file operation a tool performs. It holds no credentials and no Harness code, and its only network route is the link to the credential **broker** ([§1.8](#18-egress-route)). It replaces "the Harness subprocess" of the earlier design ([ADR-0020](../adr/0020-tool-runner-offline-slot-containers.md)); the glossary's **Runtime environment** names the Harness container and the tool runner as separate environments. |
| **Slot** | One tool-runner container with its own **scratch** volume, its own control volume, its own private copy of every declared **area**, and its own link to the broker. A **Run** is bound to exactly one slot while it executes tools, and a slot serves one Run at a time. |
| **Supervisor** | The single trusted process inside a slot (PID 1's child), which serves the control protocol and starts tool processes under the slot's unprivileged uid. |
| **Reaper** | A process the supervisor forks at slot start, which runs under the tool uid, is kept alive, and performs the sweep that kills every tool process ([§1.6](#16-killing-processes-when-the-harness-connection-drops)). |
| **Workspace identity** | `(id, incarnation, gen)` of a scratch tree or of a slot's copy of an area, stored by the supervisor in a root-owned file inside the volume and recorded by the Data layer at every bind ([§5.5](#55-workspace-identity-and-incarnation-check)). |
| **Suspect** | A Work item that was running when an incarnation died uncleanly and has not yet survived a solo resumption ([§5.2](#52-suspects-serial-probation-and-solo-crash-counting)). |
| **Area** (glossary: **Private area**) | A persistent workspace directory declared per agent in `agent.yaml` (for example `repos/main`): long-lived clones and caches. Instantiated once per slot; the copy is private to that slot and persists across that slot's Runs ([§2](#2-workspace-persistent-areas-and-scratch)). |
| **Scratch** (glossary: **Scratch area**) | The per-Run workspace: empty at the start of each Run and deleted when the Run ends ([§2.5](#25-scratch-empty-at-start-deleted-when-the-run-ends)). |
| **Broker** | The credential-injecting proxy in the data platform. The tool runner's only network route; it applies the agent's destination allowlist and attaches credentials, so neither the runner nor the Harness holds an effect credential. Specified in [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker); [§1.8](#18-egress-route) states what this document requires of it. |

---

## 1. Tool runner

### 1.1 Execution classes and the network invariant

There are two executor classes, and the boundary between them is part of the design.

| Class | Where it runs | What it is | Network | Effect credentials |
|---|---|---|---|---|
| **R, untrusted process and file execution** | A slot container | `bash`, `read`, `write`, `edit` and any other tool that spawns a process or opens a workspace file; `done_when` commands; scripts shipped in skills; scratch import and export ([§6.8](#68-the-workspace-of-a-parked-run)) | **Only the broker route** ([§1.8](#18-egress-route)), to destinations on the agent's allowlist, when the Run's egress profile is `broker`; nothing otherwise | **None.** The broker injects them |
| **H, trusted Harness-side tools** | The Harness process | Memory tools (`remember`, `forget`, `recall`, `search_sessions`), Human-request and Objective tools, `submit_result` and `publish_artefact`, the web tool stubs ("under development", [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)), Python **Extension** tools | Only through the clients in the table below | Not held. What the Harness does hold (data-layer token, model provider key, embedding and OTLP keys) is listed in [trust-and-egress.md §0.5](trust-and-egress.md#05-what-a-compromised-harness-can-and-cannot-do) |

The invariant that holds, and the only one claimed, is:

> **No process or file operation that a tool performs on content from a Run has direct network access. Its only route is the link to the credential broker, which applies the agent's destination allowlist and injects credentials. Every other network connection of the agent is made by a Harness-side client from the closed list below.**

Trusted network clients of the Harness process (closed list; adding a client is a design change recorded here, not a configuration option):

| # | Client | Peer | Credential | Configured by |
|---|---|---|---|---|
| N1 | Data-layer HTTP client | the data platform's data service, which routes by agent credential ([data-platform.md](data-platform.md), [ADR-0014](../adr/0014-data-service-contract.md)); direct, on the internal network | short-lived token from the bootstrap secret | deploy descriptor |
| N2 | LLM provider adapters | provider API, through the broker's tunnel listener (route profile `broker_tunnel`, the default) or directly (`direct`, an explicit deployment choice; [trust-and-egress.md §5.11](trust-and-egress.md#511-harness-egress-confinement)) | provider key (env var) | `agent.yaml` `model:` |
| N3 | Embedding client | an OpenAI-compatible endpoint, if configured; same route as N2 | key (env var) | `agent.yaml` |
| N4 | OTLP exporter | the configured collector; same route as N2 | optional | `agent.yaml` `telemetry:` |
| N6 | Extension code | anything it opens; under `broker_tunnel` its only route is the broker's tunnel listener, and it receives a broker client, not secrets | none held; Application's responsibility for anything it brings itself | `agent/extensions/` |
| N7 | Runner control client | slot supervisors only (Unix socket; in Kubernetes, mTLS TCP) | peer identity ([§1.7](#17-transport)) | deploy descriptor |

N6 is trusted in-process code and is outside any guarantee made here. The boundary claim of [ADR-0018](../adr/0018-one-data-platform-per-factory.md) and the "no general internet access" claim of [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md) hold for it only through the route profile: under `broker_tunnel` it has no route except the broker's. The link from a runner to the broker is not a Harness client; it is the class R route governed by [§1.8](#18-egress-route).

**The Harness has no inbound listener.** Triggers reach the agent only from the orchestrator and from `pukumahi run`, through the data service ([orchestration-and-operators.md](orchestration-and-operators.md)); outbound deliveries (Results and events) are made by the delivery module of the broker process ([data-platform.md](data-platform.md)). An Extension never adds inbound or outbound network code to the Harness.

Git, package registries and the orchestrator callback are reached by tools in a slot through the broker, with credentials injected there; nothing network-capable moves into the Harness.

### 1.2 Threat boundary

In scope: a prompt-injected model driving tools; hostile file contents; hostile subprocess behaviour (fork bombs, double-forking daemons, symlink and `/proc` traversal, same-host sockets, descriptor inheritance); an unprivileged-uid kernel-feature attack surface reduced by Docker's default seccomp profile.
Out of scope: a kernel or container-runtime escape; a compromised Harness (it holds provider keys, but no effect credential: those are held by the broker); Extension code.

### 1.3 Docker shape: static slot pool

**Why a static pool.** Creating a mount namespace per Run needs either `CAP_SYS_ADMIN` or a user namespace. Docker's default seccomp profile denies `clone`/`clone3` with any namespace flag, `unshare`, `setns` and `mount` unless the container has `CAP_SYS_ADMIN` (verified against [`default.json`](https://github.com/moby/profiles/blob/main/seccomp/default.json): the `clone` mask 0x7E020000 includes `CLONE_NEWUSER`, and `unshare`, `setns`, `mount`, `umount2` sit in the `CAP_SYS_ADMIN`-gated group). A per-Run container would instead need the Docker socket, which is host root in the hands of the process holding the provider keys. Neither is acceptable. So the workspace is realised without run-time mounting:

* The Compose file contains **S slot services** (`S = max_concurrent_runs`), `tool-runner-0 … tool-runner-(S-1)`.
* Each slot mounts **its own** scratch volume `scratch-N`, control volume `ctl-N`, and one volume `area-<id>-N` per declared area. A sibling's volumes are never mounted, so a tool has no path to another slot's scratch or areas, and a slot serves one Run at a time, so nothing inside a slot needs locking or gating.
* `max_concurrent_runs` and the area list are deploy-time quantities: `pukumahi deploy` generates the slot services and volumes from `agent.yaml`, and the Harness refuses to start if it finds fewer healthy slots than `S`. Adding an area is a redeploy of the slot services.

Per-slot container configuration (Compose keys; Kubernetes equivalents in [§1.7](#17-transport)):

| Setting | Value | Reason |
|---|---|---|
| Network | profile `broker` (default when the agent declares any allowed destination): its own network `egress-<agent>-<N>` shared only with the broker, with the isolation settings of [trust-and-egress.md §5.2](trust-and-egress.md#52-network-design). Profile `none` (no destination declared): `network_mode: none` | [§1.8](#18-egress-route); `none` leaves only a loopback device ([Docker none driver](https://docs.docker.com/engine/network/drivers/none/)) |
| `privileged`, `devices`, `pid`/`ipc`/`uts`/`network` host modes, Docker socket, any `/dev` bind | absent. Enforced by the supervisor self-check | no host namespaces, devices or daemon access |
| `cap_drop` / `cap_add` | `ALL` / `SETUID`, `SETGID` only | Strictly fewer than Docker's default set, which also holds `CHOWN`, `DAC_OVERRIDE`, `KILL`, `NET_RAW`, `SYS_CHROOT` and more ([moby defaults](https://github.com/moby/moby/blob/master/oci/caps/defaults.go)). `SETUID` starts tool processes under another uid; `SETGID` lets the supervisor create the control socket under group `G_ctl` (§1.4). Without `NET_RAW` a tool cannot forge source addresses toward the broker |
| `security_opt` | `no-new-privileges:true`; Docker's default seccomp profile, unchanged | Default profile already denies namespace creation and `mount` without `CAP_SYS_ADMIN`, and allows `setresuid`, `setgroups`, `landlock_*` and `openat2` |
| `read_only` | `true` (root filesystem) | Tools cannot modify the image |
| `init` | `true` | Reaps zombies, forwards signals |
| `pids_limit`, `mem_limit`, `cpus`, `ulimits.nofile` | set per slot | PID, CPU and memory limits |
| `stop_grace_period` | `shutdown_grace` + 30 s, generated by `pukumahi deploy` | [§3.5](#35-clean-shutdown-sigterm-drain) |
| `tmpfs` | `/areas` (1 MiB) | Holds the symlinks that give each area its model-visible name ([§2.3](#23-mounting-areas)) |
| Volumes | `scratch-N` at `/scratch`; `ctl-N` at `/ctl`; `area-<id>-N` at `/vol/<id>` for each declared area; optional read-only `agent/` at `/agent` | `agent/` is **not mounted by default**; only `:ro` is accepted, never writable |
| Image | `tool-runner`: toolchain plus the supervisor; contains no `pukumahi.harness` code, no `agent/` tree, no secrets | Nothing for a tool to steal |

Named volumes only; never host bind mounts for scratch, area and control volumes. With Docker Desktop on macOS the volume's mountpoint is inside Docker's Linux VM, not the host filesystem ([Docker docs](https://docs.docker.com/guides/docker-concepts/running-containers/sharing-local-files)), so uid and mode semantics are those of an ordinary Linux filesystem. A bind mount from the macOS host goes through the file-sharing layer, where uid-based isolation cannot be assumed, and is rejected by the self-check. **[INFERENCE]**: verified for Linux semantics, not yet on Docker Desktop; acceptance test S12.

Uid plan (illustrative values, fixed in the image):

| Principal | Uid / gid | Notes |
|---|---|---|
| Supervisor | 0 / 0 with caps `SETUID`, `SETGID` only; effective gid `G_ctl` while creating the socket | Dumpable off (`PR_SET_DUMPABLE 0`) |
| Tool processes | `T` / `T`, the same for every slot and every Run of the agent; no supplementary groups; no capabilities; `NO_NEW_PRIVS` | One uid per agent, so an imported stash is owned by the same uid whichever slot wrote it. A shared uid is safe because slots are separate containers (private PID namespaces) and no volume is shared between slots |
| Harness container | e.g. 10001 with group `G_ctl` | The only non-root principal that can traverse `/ctl` |

Rootless Docker or `userns-remap` change nothing in this design (container root maps to an unprivileged host uid) and are recommended where available.

### 1.4 Supervisor and control protocol

**Self-check (fail closed).** At start, and again at every `hello`, the supervisor verifies and reports each item. Any failure sets `ready=false` with the reason; the supervisor then rejects every operation except `hello` and `selftest`:

1. Own capabilities are exactly `{SETUID, SETGID}`; `NoNewPrivs: 1`; seccomp mode 2 (from `/proc/self/status`).
2. `/proc/self/mountinfo` contains only the allowed mounts: root read-only; `/scratch` read-write; `/areas` as `tmpfs`; `/vol/<id>` read-write for exactly the areas declared for this slot; `/ctl` read-write; optional `/agent` **read-only**; standard `/proc`, `/dev`, `/sys` (read-only). A writable `/agent`, a bind mount outside the allow-list, a volume of another slot, or a Docker socket path fails the check.
3. The network matches the profile. `none`: only the loopback interface (`/sys/class/net`). `broker`: exactly one non-loopback interface, and connection attempts to a public address, the host gateway, the subnets of other slots, the cloud metadata address and an external DNS name must all fail; no host service is reachable and the bridge has no host address ([trust-and-egress.md §5.2](trust-and-egress.md#52-network-design)); the broker answers an identity probe naming this agent and slot ([§1.8](#18-egress-route)). In Kubernetes the same probes run on the pod network.
4. cgroup limits are set (`pids.max`, `memory.max` not `max`).
5. Permissions, tried as uid `T` with **no** supplementary groups in a forked helper: `/ctl` and its socket are inaccessible; `/scratch/.pukumahi` and each area's `.pukumahi` are not writable.
6. Every identity file (scratch and each area) is present and well-formed, or the volume is empty and is initialised ([§5.5](#55-workspace-identity-and-incarnation-check)).
7. The reaper is alive and acknowledges a probe ([§1.6](#16-killing-processes-when-the-harness-connection-drops)).

**Isolation of the control channel from tools.** The socket lives in `/ctl/s/runner.sock` on a volume that exists for this purpose and is mounted only in this slot and in the Harness container. The supervisor creates `/ctl/s` and the socket while its effective gid is `G_ctl` (needs only `SETGID`, no `CHOWN`), mode `0750`/`0660`. Tool processes run as `T` without `G_ctl`, so they cannot traverse the directory (a lookup without search permission fails with `EACCES`, [path_resolution(7)](https://man7.org/linux/man-pages/man7/path_resolution.7.html)), and on Linux connecting to a stream socket also requires write permission on the socket file ([unix(7)](https://man7.org/linux/man-pages/man7/unix.7.html)). On accept the supervisor additionally checks `SO_PEERCRED` and refuses any peer whose gid is not `G_ctl`. The runner is server only: it never connects to anything. The control-volume contents are never visible to tool processes.

**Process visibility.** Slot containers have a private PID namespace. A tool can read world-readable `/proc/<pid>/` files of the supervisor but not its `environ`, `fd`, `mem` or `maps` (different uid, not dumpable, no `CAP_SYS_PTRACE`). **[INFERENCE]**: acceptance test S1.

**Operations.** Length-prefixed frames, one in-flight request id per call, streamed output, backpressure by window; the wire encoding is an implementation choice. Every operation except `hello`, `sweep`, `scratch.wipe` and `area.reset` is scoped to a bind and carries `(incarnation_id, run_id, epoch)`; `scratch.wipe` and `area.reset` carry `incarnation_id` only.

| Operation | Effect |
|---|---|
| `hello{incarnation_id, cursor_generation}` | Supervisor persists `(generation, max_incarnation)` and a list of **retired generations** in `/ctl`. A `cursor_generation` that differs from the recorded one (the first hello of a fresh runner, or a restore or import that has minted a new lineage; [data-platform.md](data-platform.md) mints the token and registration returns it to the Harness) **resets the controller state**: the recorded pair is replaced by the received one, the replaced generation is added to the retired list, and the previous controller is superseded as below, so a surviving runner whose remembered incarnation exceeds the restored allocator does not lock the new lineage out. A `hello` that carries a retired generation is refused: a lingering Harness of an earlier lineage cannot reset the controller, and a restore never makes an old generation current again. With the same generation a lower `incarnation_id` is refused; a higher value **supersedes** the previous controller: its connection is closed and all tool processes are swept (§1.6) before the reply. Returns build digest, self-check report, slot state `{idle\|held, bound_run, scratch identity, area identities}`. |
| `bind{run_id, epoch, scratch{expect?}, areas[{area_id, expect{incarnation, gen}}], egress, quotas}` | Slot must be `idle` (empty scratch) or `held` by the same `run_id`. Verifies the expectation of the scratch (resume only) and of **every** area of the slot against their `.pukumahi/identity` files; increments the `gen`s; sets the egress profile; returns the identities. A mismatch returns `identity_mismatch{which}` and changes nothing. |
| `exec{call_id, argv or shell, cwd, env_extra, stdin?, deadline, out_cap}` | Starts a process in a new session under uid `T`, with the constructed environment (below) and `close_range` on all inherited descriptors. **Deadline is enforced by the supervisor, not the Harness.** Output beyond `out_cap` is drained and discarded with a `truncated` flag. `call_id` is idempotent within a bind: a repeated id returns the recorded result or attaches to the running call; it never starts a second process. |
| `fs.read`, `fs.write`, `fs.stat`, `fs.list`, `fs.remove` | Executed by a short-lived helper process under `T`. A path resolves beneath one root: `/scratch/work` or an area's data directory (`/vol/<id>/data`), with `openat2(RESOLVE_BENEATH \| RESOLVE_NO_MAGICLINKS)`, so a symlink or `..` that leaves that root fails ([openat2(2)](https://man7.org/linux/man-pages/man2/openat2.2.html)). Size caps per call. |
| `signal{call_id, sig}` | Delivers a signal to that call's process group. |
| `unbind{mode}` | `wipe`: sweep, `syncfs` each area, delete the content of `/scratch/work` as `T`, slot becomes `idle`. `hold`: sweep, `syncfs`, keep scratch, slot stays `held`. `export{exclude_ignored}`: sweep, `syncfs`, stream a tar of `/scratch/work` omitting git-ignored paths (created by a helper under `T`), then `wipe` on `ack`; the stream aborts if it exceeds `max_stash_bytes` and the slot then stays `held` ([§6.8](#68-the-workspace-of-a-parked-run)). Reports bytes used per area. |
| `import{run_id, stream, sha256}` | Scratch only, into an `idle` slot, extracted by a helper under `T` with `--no-same-owner`; then `bind` as usual. |
| `scratch.wipe{incarnation_id}` | The slot must not be `Bound`. Sweeps, deletes the content of `/scratch/work` as `T`, gives the scratch a new empty identity (new `scratch_id`, `gen = 0`) and returns it; a `Held` slot becomes `idle`. Used by slot tasks ([§2.7](#27-slot-tasks)) |
| `area.reset{incarnation_id, area_id}` | The slot must not be `Bound`. Sweeps, deletes the content of `/vol/<id>/data` as `T` and recreates it empty, increments the area's `incarnation` in `.pukumahi/identity`, sets `gen = 0`, runs `syncfs` and returns the new identity, which the Data layer records in `slot_areas`. Slot tasks ([§2.7](#27-slot-tasks)), an operator reset (`pukumahi area reset`) and the over-quota reset ([§2.6](#26-size-limits)) all use it. |
| `sweep` | §1.6. |

**Environment of a tool process.** Built from scratch: `PATH`, `HOME=/scratch/work`, `TMPDIR=/scratch/work/.tmp`, `LANG`, `TERM=dumb`, plus, when the Run's egress profile is `broker`, the proxy variables that [trust-and-egress.md §5.3](trust-and-egress.md#53-how-tools-reach-it-the-options) defines (addresses, not secrets) and `npm_config_maxsockets` set to the broker's per-slot connection cap, 8 ([trust-and-egress.md §5.9](trust-and-egress.md#59-rate-limits-and-quotas)), so a default `npm ci` stays within it (the broker answers its own cap overflow with `503` and `Retry-After`, not a refusal), plus literal, non-secret values the Application declares under `runner.env`. The Harness's environment is never read or forwarded. No credential reaches a runner: git, registry and similar credentials are attached by the broker ([§1.8](#18-egress-route)).

**Resource and quota.** Process, CPU and memory limits are container limits. Workspace size limits are in [§2.6](#26-size-limits).

### 1.5 Slot state machine and workspace binding

```mermaid
stateDiagram-v2
    [*] --> Unready: container start
    Unready --> Idle: self-check ok, scratch empty
    Unready --> Held: self-check ok, scratch holds a bound Run
    Idle --> Bound: bind(run)
    Held --> Bound: bind(same run, identities match)
    Bound --> Held: connection lost / unbind(hold) / sweep after crash
    Bound --> Idle: unbind(wipe)
    Held --> Idle: scratch.wipe (slot task)
    Bound --> Idle: unbind(export) then ack
    Idle --> Unready: self-check fails
    Held --> Unready: self-check fails
```

* A slot is `Held` for the Work item that holds it (`work_items.slot_id` is set): a Run in `running`, `cancelling`, `recovering`, or `resumable` after a drain, outage or runner loss ([§3.2](#32-work-item-state-machine)), and a `parked` or `blocked` Run whose scratch could not be stashed ([§6.8](#68-the-workspace-of-a-parked-run)). Held slots are bounded by `S` because each is one of the `S` slots.
* A **parked** or **blocked** Run normally does not hold a slot: its scratch is exported to a blob and the slot is wiped ([§6.8](#68-the-workspace-of-a-parked-run)).
* Scratch of a previous Run is never visible to the next: `wipe` precedes `idle`, and `bind` refuses a non-idle slot of another Run. Areas are the slot's own persistent copy by design and are visible to every Run bound to the slot.
* The invariant any workspace model must meet, and this one does: *every tree visible to a tool process in a slot is the Run's own scratch or one of that slot's own area copies; this is checked at `bind` and by the self-check's mount allow-list.*

### 1.6 Killing processes when the Harness connection drops

Rule: **no tool process outlives the control connection that started it.**

Mechanism, "uid sweep": at slot start, before any tool runs, the supervisor forks the **reaper**. The reaper does `setresuid(T, T, T)` and then blocks reading a private pipe from the supervisor. To sweep, the supervisor writes to the pipe; the reaper calls `kill(-1, SIGKILL)`, then enumerates `/proc` (which needs no `fork`) for processes of uid `T` other than its own PID and repeats both until none remain or `sweep_timeout` expires, and then answers on the pipe. With pid `-1` the signal goes to every process the caller may signal, except process 1 and the caller itself ([kill(2)](https://man7.org/linux/man-pages/man2/kill.2.html)); with real uid `T` that means exactly the tool processes of this container, including double-forked and `setsid` daemons that escaped their process group, and it needs no `CAP_KILL`. The sweep is complete when no tool process remains, that is, no process of uid `T` except the reaper itself, which `kill(-1)` skips and the completion check excludes. Every slot is its own container with a private PID namespace, so the uid shared across the agent's slots cannot reach another slot. Nothing else in the container runs as `T`, so nothing else is hit.

Because the reaper exists before the tools do, a sweep needs no `fork`, and so still works when the PID cgroup is completely full of tool processes. The reaper runs under the tool uid, so a tool can signal it. The supervisor therefore watches it (`pidfd`): if the reaper has died, or does not answer within `sweep_timeout` (proposal 5 s), the supervisor forks a replacement; if that fork fails or the sweep still does not complete, the supervisor exits. PID 1 then ends and with it every process in the PID namespace; the container restart policy starts a fresh container, which passes the self-check and `hello` again. This fallback needs no Docker socket.

Triggers:

| Event | Action |
|---|---|
| Control connection EOF or reset (Harness exited, crashed, was killed) | Sweep; slot becomes `Held` |
| `hello` from a higher incarnation | Close the old connection, sweep, then serve the new one |
| `unbind` any mode | Sweep first |
| `sweep` request, `exec` deadline exceeded | Sweep (deadline: that call's process group first, then the uid sweep) |
| Epoch conflict (409) at the Harness ([§3.4](#34-fencing)) | Harness issues `sweep`, then stops the Run |
| Supervisor or container dies | All processes in the container die with it |
| Peer silence on the Kubernetes TCP transport | Kernel keepalive timeout closes the connection, which then counts as EOF ([§1.7](#17-transport)) |
| `unbind`, epoch revocation, crash registration, erasure hold | The binding the broker consults for this slot is closed in the Data-layer transaction that ends the Run's ownership ([§1.8](#18-egress-route)), so the ended Run's open and new connections are refused |

Ordering guarantee used by recovery: **a Run is not recovered, and its `unknown` calls are not inspected, until the `hello` reply for its slot has arrived.** The supervisor sends that reply only after the sweep has completed, so no orphan can still mutate the workspace while recovery inspects it.

A *stalled but alive* Harness keeps its connection, so its tools keep running until their own deadlines; there is no application-level ping from runner to Harness, because a six-minute event-loop stall must not kill tools (see [§3.4](#34-fencing)).

### 1.7 Transport

**Docker: a Unix domain stream socket on the per-slot control volume.** One socket per slot; the Harness holds one connection per bound Run. Peer authentication is file permission plus `SO_PEERCRED` (§1.4). The control channel needs no network; the broker link ([§1.8](#18-egress-route)) is the only network the container has. EOF is delivered by the kernel when the Harness process dies, whatever state its event loop was in.

**Kubernetes (a later milestone, but the choice is fixed now so the protocol does not change): one pod per slot, TCP with mutual TLS.** TLS is required here because the connection crosses a host boundary.

* **Pod per slot, not a sidecar:** a StatefulSet `tool-runner` of `S` replicas, one container each, with its own PVCs (`ReadWriteOnce`) for scratch and for each area copy. The Harness pod mounts none of them.
* **Why not a Unix socket:** a socket between two pods needs a shared host path or shared volume on one node. `hostPath` volumes are forbidden at the Pod Security *baseline* level ([PSS](https://kubernetes.io/docs/concepts/security/pod-security-standards/)).
* **Why not `kubectl exec`/the exec API:** processes started through exec are not killed when the client disconnects ([kubernetes/kubectl#1076](https://github.com/kubernetes/kubectl/issues/1076)), which is exactly the orphan problem of §1.6.
* **Why TCP is acceptable:** the runner pod gets a `NetworkPolicy` with `policyTypes: [Ingress, Egress]`. Its `egress` list admits only the broker's pod selector and port (profile `none`: an empty list, i.e. no outbound at all). Names are resolved by the broker through the proxy protocol, so no DNS egress is needed. One `ingress` rule admits only the Harness pod's selector on the control port; reply traffic for allowed connections is implicit ([NetworkPolicy semantics](https://kubernetes.io/docs/concepts/services-networking/network-policies/)). The cluster must run a CNI that enforces NetworkPolicy; the supervisor's self-check 3 (unexpected destinations must be unreachable) turns a non-enforcing cluster into `ready=false`, so the failure is closed.
* **Tool processes in the same pod can reach the control port** on the pod IP or loopback, because containers in a pod share a network namespace. They cannot use it: the port requires mTLS, the server key and CA are in a Secret mounted `0400` root-only, and the client key exists only in the Harness pod. Pre-authentication limits: 5 s handshake timeout, at most 4 pending handshakes.
* **Liveness without heartbeats:** the supervisor sets `SO_KEEPALIVE` with `TCP_KEEPIDLE`/`TCP_KEEPINTVL`/`TCP_KEEPCNT` and `TCP_USER_TIMEOUT` ([tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)); proposal 30 s / 10 s / 3 and 60 s. These are answered by the peer's kernel, so a stalled event loop does not trip them, while a dead node or partition does within about a minute, which then counts as EOF (§1.6).
* **Pod security:** the pod meets the *baseline* profile (capabilities `SETUID` and `SETGID` are both in the baseline allow-list; not the *restricted* profile, which allows only `NET_BIND_SERVICE`) with `runAsUser: 0`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, drop `ALL`, no host namespaces. Where the cluster supports Pod user namespaces (`hostUsers: false`), use them so container root is an unprivileged host uid.
* Scratch stashing goes through the blob store ([§6.8](#68-the-workspace-of-a-parked-run)), so a resumed Run can land in any slot without a shared scratch volume.

### 1.8 Egress route

The only network route of a slot is a link to the **credential broker**, a proxy that belongs to the data platform. The network design (one network per slot, identity by network position, isolated-bridge settings), the reverse endpoints per adapter, the `HTTPS_PROXY` tunnel for read hosts, `NO_PROXY`, the allowlists, credential injection and the approval and trust policy are specified in [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker) and are not repeated here. This section fixes what the execution design needs of it.

* **Docker:** each slot has its own network `egress-<agent>-<N>`; the broker is attached to every such network and to the outbound network. `pukumahi deploy` checks the daemon's `default-address-pools` against 20 agents × `S` networks and fails the preflight if the range is too small. Whether Docker's embedded DNS answers external names on an `internal` network is an **[INFERENCE]**; self-check 3 requires external resolution to fail in the runner (acceptance test S15).
* **Kubernetes:** the NetworkPolicy of [§1.7](#17-transport): egress only to the broker, ingress only from the Harness.
* **Profile.** An agent with no allowed destination runs with profile `none` and `network_mode: none`. A Run's egress profile is fixed at `bind`; it is a Run property, because a per-call network namespace needs privilege the runner does not have.

**What the execution design requires of the broker** (the execution side of the interface; [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker) specifies and confirms it):

| # | Requirement |
|---|---|
| E1 | **Binding follows ownership.** The data service publishes the slot's binding `{run_id, epoch, egress profile}` in the claim transaction and closes it in the transaction that ends the Run's ownership (unbind, crash registration, cancel, block, erasure hold), pushing both to the broker. The broker refuses connections with no open binding or a stale epoch, drops open connections when the binding closes, and takes every effect request through the data service's per-request authorisation, which carries the epoch guard of §3.4 ([trust-and-egress.md §5.6](trust-and-egress.md#56-request-lifecycle)). A Run whose ownership has ended therefore loses its network route at that moment. |
| E2 | **Allowlist and credential injection** per agent, in the broker only. A credential never appears in a request or response seen by the runner, the Harness or the model. |
| E3 | **Effect trail.** Before forwarding anything that is not a read (a `git push`, a non-idempotent HTTP method; the classification is in [trust-and-egress.md §2.4](trust-and-egress.md#24-effect-classes-and-the-egress-flag)), the broker has the data service write a row of `egress_log` ([trust-and-egress.md §5.7](trust-and-egress.md#57-the-request-log)) with `(agent, run_id, epoch, slot, destination, class, method, request_id, time)` in state `forwarded`, and completes it afterwards (`completed`, or `unknown` when no completion was recorded). If the write fails, the request is refused. Recovery reads these rows ([§5.3](#53-the-journal-unknown-state-and-what-recovery-does-with-it)); they are the independent evidence that lets a `bash` call that pushed to a remote be recognised as an external effect even though the Harness only sees `bash`. |
| E4 | **Fail closed.** If the broker is unreachable, egress fails inside the tool; the Run continues without network; a metric and alert fire ([trust-and-egress.md §5.10](trust-and-egress.md#510-failure-modes)). It is not a runner failure. |

### 1.9 Fail closed

| Condition | Behaviour |
|---|---|
| Self-check fails, a slot is unreachable, `hello` refused | The slot is `Unready`; no Run is bound to it. With fewer healthy slots than `S`, `/ready` is false and admission is halted; queued work waits, nothing is shed |
| All class-R tools needed by a Work item are unavailable | The Work item stays `queued`; a metric and alert fire. **There is no local-subprocess fallback** |
| A class-R call returns an internal runner error | The call result is an error (`is_error`), journalled as completed-with-error when its outcome is known, `unknown` otherwise (§5.3) |
| Connection to a slot is lost mid-call | Sweep happened; the call is `unknown` if it was side-effecting; the Run stops with stop reason `runner_lost` and becomes `resumable` (not a crash) if the Harness is alive, or is recovered as a suspect if the Harness died |
| The sweep cannot complete (reaper dead and not replaceable) | The supervisor exits and the container restarts (§1.6); the slot is `Unready` until it passes the self-check |
| The broker is unreachable, or refuses a connection (no binding, stale epoch, destination not allowed) | The tool sees a connection failure; the Run continues; not a runner failure. A metric and alert fire if the broker is unreachable (E4) |
| Unsupported isolation (no `no-new-privileges`, caps beyond the allowed set, writable `agent/`, an unexpected network route, a volume of another slot) | Self-check refuses; cannot be configured away |

### 1.10 Test-only runner fake

* The Harness depends on a `RunnerClient` interface (`hello`, `bind`, `exec`, `fs.*`, `signal`, `unbind`, `import`, `scratch.wipe`, `area.reset`, `sweep`). The production implementation is selected from the **deploy descriptor** written by `pukumahi deploy` (slot endpoints and transport), never from `agent.yaml`; the config schema forbids unknown keys and has no `runner` key. There is no entry-point or plugin lookup for runner backends.
* The fake lives in `tests/support/fake_runner/`, outside both import packages. It is in neither the wheel, the sdist nor the `agent` and `tool-runner` images; a `make test` test builds the wheel and asserts that.
* The fake reports `hello().kind = "fake"`. The data service refuses `bind` registration from a runner of kind `fake` unless the agent's database carries the `test_database` flag, which is set only by the testcontainers fixtures. Even a Harness constructed in code with the fake cannot operate against a real agent database.
* The fake runs commands in a temporary directory with a scripted or real subprocess, and offers fault injection: `drop_connection()` (the kill-on-EOF path), `lose_workspace()`, `restore_old_workspace()` and `swap_area_volume()` (identity mismatch for scratch and areas), `unready(reason)`, `slow_call()`, `crash_harness_at(step)` (for recovery tests), `broker_deny()` and `effect_trail(rows)` (the broker evidence of [§1.8](#18-egress-route) E3, for the recovery table of §5.3). It models areas as per-slot directories, but not the kernel permissions or the reaper, which only the real runner can prove.
* A **runner conformance suite** (`tests/runner_conformance/`) runs against the fake and against a real slot container, both under `make test`; `make check` is static (lint, typecheck) only. The fake is allowed to exist only because the same assertions pass on the real runner.

---

## 2. Workspace: persistent areas and scratch

### 2.1 Model and declaration

* **Areas** are persistent directories declared per agent in `agent.yaml` (long-lived clones such as `repos/main`, dependency caches). Each declared area is instantiated **once per slot**: the copy is private to that slot and persists across that slot's Runs. A slot serves one Run at a time, so a copy needs no lock, no gate and no scheduling rule, and a read-write cache needs no serialisation.
* **Scratch** is the per-Run area: empty at the start of every Run and deleted when the Run ends. Anything worth keeping becomes an **artefact blob** or a **commit pushed through the broker**.
* **Size limits** apply per area copy, per scratch and per agent ([§2.6](#26-size-limits)).

```yaml
workspace:
  areas:                         # one private copy per slot, persistent across that slot's Runs
    repos/main:                  # a long-lived clone
      max_bytes: 10GiB           # per copy; a copy over it is reset (§2.6)
      populate: [git, clone, "https://git.example.com/org/repo.git", .]   # optional; fills an empty copy by a population job (§2.8)
    cache/pip:
      max_bytes: 2GiB
  scratch: { max_bytes: 5GiB }   # per Run
  max_bytes: 120GiB              # per agent: every slot's areas + scratch in use + stashes; pukumahi deploy refuses quotas above it (§2.6)
```

Field names are finalised in code. Rules:

* **Every Run sees every area of its slot, read-write.** There is no attach list, sharing mode or per-Run entitlement. A Trigger payload, a tool call or the model cannot change which areas exist.
* **A copy is a convenience, never state.** A different slot holds a different copy, and any copy can be empty after an identity reset or a restore ([§5.5](#55-workspace-identity-and-incarnation-check)). What must survive belongs in an artefact blob, a commit pushed through the broker, or the Session.
* **Areas start empty.** A copy is empty when it is created and after every reset. An area with a `populate` command is filled by a population job ([§2.8](#28-area-population)), not by a Run; an area without one is filled by whichever Run needs it.
* **Names** are `[a-z0-9._-]+` with at most one `/` namespace; each copy has a stable `area_id`.
* **Continuity.** A later Run of the same Session does not see earlier scratch.

### 2.2 Area state and write records

Data-layer tables (indicative):

```text
slot_areas(slot_id, name)   area_id, state ('ok'|'mismatch'), incarnation int, gen bigint,
                            bytes_used, max_bytes, updated_at
```

* **Areas are always `external`.** An area carries no trust state: everything a tool reads from an area is `external` content, whoever wrote it, and everything a Run writes is `external` ([trust-and-egress.md](trust-and-egress.md)). Binding an area lowers nothing and changes no tool and no egress profile.
* **Provenance has no record of its own.** Which Runs could have changed a copy comes from `run_bindings` (slot, `bound_at`, `unbound_at`, `end`: `clean`, `swept`, `crashed` or `unknown`) and the `journal`: a Run may have written if the journal holds a call of Effect class workspace, external or destructive for its segment (every `bash` call is one), or if its binding ended `crashed` or `unknown`. A Run can reach every area of its slot, so this applies to every area copy in it. It is deliberately conservative: it is derived from the Harness's own journal, not from a filesystem scan.
* `state` is `mismatch` after a failed identity check ([§5.5](#55-workspace-identity-and-incarnation-check)); it excludes the slot from new claims until the copy is reset.
* `pukumahi area show <name>` lists, per slot, the bound Runs and whether they may have written, state, times, `gen` and bytes.

### 2.3 Mounting areas

What a slot container looks like (Docker; the Kubernetes analogue is in §1.7):

```text
/scratch                          scratch-N volume               root:root 0755
/scratch/.pukumahi/identity             root-owned, read-only to T
/scratch/work                     T:T 0755                       cwd and HOME of tool processes
/vol/<id>/                        area volume of this slot       root:root 0755
/vol/<id>/.pukumahi/identity            root-owned, 0755
/vol/<id>/data                    T:T 0755, the area content
/areas                            tmpfs (1 MiB)                  symlinks only
/areas/<name>                     symlink to /vol/<id>/data, created by the supervisor at start
```

* **`.pukumahi` cannot be replaced.** The volume root is root-owned and not writable by `T`; `T` owns only `data`, so it can neither rename nor remove `.pukumahi` or `data`.
* **Model-visible path.** `/areas/<name>` is a stable name, not a boundary; `fs.*` resolve beneath the area's data directory (§1.4).
* **`/scratch` is `root:root 0755`.** Tool processes (uid `T`) can traverse it to reach `/scratch/work` and cannot modify `.pukumahi`.

### 2.4 Areas across the Run lifecycle

* **Bind.** A bind verifies the identity of the slot's scratch (resume only) and of every area copy ([§5.5](#55-workspace-identity-and-incarnation-check)). A mismatch blocks the item.
* **Provenance.** One Data-layer transaction at each `unbind` (terminal, park, block) and at crash registration records `unbound_at`, `end` and the reported `bytes_used` on the Run's `run_bindings` row.
* **Park and resume.** A parked Run holds no area. Its resume lands in any free slot and sees that slot's copies, which may differ from those it used before the park; the recovery marker says so, so the model does not rely on stale file knowledge ([§5.4](#54-rebuilding-the-run)).

### 2.5 Scratch: empty at start, deleted when the Run ends

* **Empty at start.** A new Run's scratch is empty: a fresh `scratch_id`, `gen = 0` (§5.5). The slot was wiped before it became idle (§1.5).
* **Deleted when the Run ends.** At a terminal state (`done`, `failed`, `cancelled`, or an operator abandon) the Harness issues `unbind(wipe)`: the supervisor sweeps, deletes the content of `/scratch/work` as `T`, and the slot is idle. Nothing is kept: a finished Run's workspace cannot be read afterwards and no copy of it exists to erase. Later: opt-in debug retention, off by default.
* **A parked Run's stash** (§6.8) is a different thing: a blob, used to resume. A Run that ends while parked or blocked with no slot has no scratch; its stash is deleted when it is unpinned, in the terminal transaction, not left to blob GC. A Run that kept its slot has its scratch wiped like any ended Run.
* **What is worth keeping:** (a) an **artefact blob**: the Harness-side `publish_artefact` tool ([orchestration-and-operators.md §5](orchestration-and-operators.md#5-artefact-export)) reads a path with `fs.read` and stores a blob recording the Run and its trust. (b) A **commit pushed through the broker**: `git push` from a slot, an external effect covered by the effect trail of §1.8 (E3).
* **Trigger attachments** (blob parts of a Trigger) are written by the Harness into `/scratch/work/inputs/<name>` with `fs.write` before the first turn of the Run, and the Session records their digests. They are never written into an area.

### 2.6 Size limits

* **Per area copy** `max_bytes`, **per scratch** `scratch.max_bytes`, **per agent** `workspace.max_bytes` (every slot's area copies at `bytes_used`, scratch in use and stashes). With `S = 4` and the example above: 4 × 12 GiB of areas and 4 × 5 GiB of scratch is 68 GiB, within 120 GiB. **`pukumahi deploy` refuses** a configuration where `S` × (the sum of the area `max_bytes` + `scratch.max_bytes`) exceeds `workspace.max_bytes` (default 120 GiB), so the quotas alone can never fill the agent cap.
* **Hard where the storage can bound it:** a volume backed by a bounded filesystem (a `tmpfs`-type named volume with `size=`, which is memory-backed and so suits scratch only; an XFS project quota; a PVC capacity in Kubernetes).
* **Soft on the default Docker `local` driver:** the supervisor samples usage of scratch and the area copies (every 30 s while a Run is bound, and at unbind) and stops the running call when usage exceeds 110% of the limit (the call fails with `workspace_quota`). After unbind an area copy over its limit is **always reset**: the Harness issues `area.reset` on the now idle slot, so the copy returns empty under a new identity and the slot stays selectable. There is no blocking mode. A metric and alert fire. A write burst between samples can overshoot; the bound on that overshoot is the disk reserve of the platform ([data-platform.md](data-platform.md)), not this design.
* **Per agent:** a claim that would make the sum (stashes included) exceed `workspace.max_bytes` is refused with `workspace_full`; the Harness then resets the largest area copy on an idle slot (`area.reset`) and retries the claim. If the sum still exceeds the cap the item stays `queued` with reason `workspace_full`, a metric and alert fire, and intake is not rejected for that reason alone.

### 2.7 Slot tasks

Only the Harness can reach a supervisor ([§1.7](#17-transport)), yet erasure, restore, import and operator resets are data-service procedures. The data service therefore records **slot tasks** (`area.reset`, `scratch.wipe`) as desired state in the agent's database, beside `slot_areas`; schema, creation and the volume inventory (which stays in `pukumahi_control`) are in [data-platform.md §1.8](data-platform.md#18-slot-tasks-and-the-volume-inventory). The Harness side is:

* **Executed by the Harness:** `area.reset` and `scratch.wipe`. After the `hello` of every slot at start and at each wake of `GET /v1/work/stream`, the Harness polls `GET /v1/slot-tasks`, runs each task through the runner operation of the same name on **any slot that is not `Bound`** (an `Idle` or `Held` slot; a `Held` slot is not waited for), and acknowledges with `POST /v1/slot-tasks/{id}/ack`, carrying the new identity. The data service records the acknowledgement and the new identity (the area in `slot_areas`, or the slot's scratch identity) in **one agent-database transaction**, so a crash can never leave a task done with the old identity recorded. A task never takes scratch from a live Run: a `scratch.wipe` task exists only for a slot whose item has lost it (cancelled by the erasure hold, which creates the task in the same transaction as the cancel, §3.4, or blocked by a restore or import); an `area.reset` leaves scratch untouched, and a Run that later resumes in that slot finds the area copy empty, which the recovery marker states (§2.4).
* **Restore and import** revoke the agent's old bindings and clear `slot_id` on every item they block (`blocked(restore_review)`): they close every open `slot_bindings` row (the broker stops serving the old Runs, §1.8) and create an `area.reset` task for every area copy and a `scratch.wipe` task for every slot. A blocked item therefore pins no slot and counts against no `S`; the slot, still `Held` in the runner, is wiped by its task without waiting for the item. Unblocking a `restore_review` item starts a fresh scratch ([§5.5](#55-workspace-identity-and-incarnation-check)).
* **Erasure** creates an `area.reset` task for every area copy of every slot of **every** agent of the platform, held or not: areas cannot be scanned, so no agent is classed unaffected by inference. An agent that is not held keeps running; each task executes as soon as its slot is not `Bound`, and the slot is not claimed again until the task is acknowledged. A Run that is `Bound` when the tasks are created keeps reading its copy until it ends; the erasure's end condition waits for exactly the Runs that were non-terminal at that moment, a fixed set ([§3.4](#34-fencing)). A Run claimed afterwards binds only reset copies. Areas are written by Runs, so the reset is repeated where a copy may have been written since: the hold of an agent creates `area.reset` for every slot of that agent, and the transaction that unbinds a Run of the fixed set from a slot (park, drain, block) or ends it on one creates it again for that slot. The erasure ends only after every one of these tasks is acknowledged.
* **Volume deletion is not a slot task.** `pukumahi deploy` (a removed slot or area) and `pukumahi agent retire` delete the volumes they orphan directly; the Harness has no Docker access and the data service has no route to volumes. The tasks of what they remove end with it: `pukumahi deploy` closes every open slot task of a removed slot or area (a task for a volume that no longer exists could never be acknowledged and would hold an erasure open), and `pukumahi agent retire` cancels the agent's non-terminal Work items (an item with a correlation ID gets its Result) and closes its open tasks.
* **A slot with an open `area.reset` or `scratch.wipe` task is not selected by the claim** ([§4.1](#41-concurrency)), so no Run sees content that an erasure or restore has ordered gone.
* **Completion.** Erasure, restore and import report an agent `done` (or, for restore and import, ready to open) only after every task they created is acknowledged. A task open longer than the Run `max_minutes` plus 15 minutes raises an alert: an `area.reset` on a `Bound` slot legitimately waits for its Run to end, so a shorter threshold would fire on every erasure of a busy agent.

### 2.8 Area population

An area copy is empty after creation and after every reset ([§2.6](#26-size-limits), [§2.7](#27-slot-tasks), [§5.5](#55-workspace-identity-and-incarnation-check)). A copy of an area that declares `populate` (an argv list run in the area's data directory) is filled by an **area-population job**, not by whichever Run first needs it: a clone of several GiB does not fit inside one Run's egress cap, wall-clock Budget and cost limits, and a subject erasure resets every copy of every agent at once.

* **A maintenance job.** `kind='maintenance'`, `executor='harness'`, `scope_key = area:<slot>:<area>` ([§4.7](#47-maintenance-jobs)). It makes no model call and is outside every Run Budget. It runs in **its own pool of one** per agent, not shared with extraction (an extraction never waits behind a multi-GiB clone), so one copy is populated at a time, which also spreads the refill after a reset.
* **It binds the slot.** The job binds an idle slot with its own id as `run_id` (empty scratch, egress profile `broker`) and runs `populate` with `exec`. It sets `slot_id`, so it counts towards `S` (I5). The exclusion of a slot with a population job *running* on it applies to Runs, not to the job itself, which binds the slot it fills.
* **Egress.** The broker applies the population allowance of [trust-and-egress.md §5](trust-and-egress.md#5-the-egress-broker), not the per-Run egress cap. The M0.5 capacity model reconciles the allowance and the broker's daily caps with the sizes of the declared areas and with a full refill of every slot of an agent after an erasure.
* **When.** The Harness creates the job when a slot's copy is initialised and when an `area.reset` is acknowledged. A failure retries with backoff and raises an alert. "Open" means *running*: while a failed job waits for its backoff the slot stays selectable with an empty copy, since a copy is a convenience, never state, and the retry runs when that slot is idle. A job interrupted by a crash starts again from `area.reset`: a partial clone is never reused.
* **Not serialised against erasure.** Areas mirror upstream sources. An erasure resets the platform's copies; population is neither paused nor awaited. A refill from an upstream that still contains the subject is new ingestion, outside the erasure boundary ([data-platform.md §6.5](data-platform.md#65-the-guarantee-and-its-boundary)), and the operator must erase upstream. If repeated passes keep confirming hits from such a source, the operator fixes upstream or cancels the erasure.

---

## 3. Work items, ownership and fencing

### 3.1 Data model

Only what the protocol needs. Table and column names are indicative. All timestamps come from the database clock ([TD-16](technical-decisions.md)).

```text
agent_state(singleton)       current_incarnation_id, mode ('normal'|'recovery'), erasure_hold bool   -- `erasure_hold` is set in the hold transaction of an agent an erasure changes (confirmed hits, a redaction or `--session`) and lifted when that agent's purge commits (§3.4). `mode` is the only recovery flag: restore and import set `mode = 'recovery'` (import in its step 3), only `pukumahi recovery open` clears it, the claim refuses while it is set, and Harness start-up never writes it
agent_pauses(id PK)          started_at, ended_at, reason ('data_unavailable'|'recovery')   -- recorded by the data service
incarnations(id PK)          started_at, state ('live'|'closed'|'crashed'|'superseded'),
                             draining_since NULL, ended_at NULL, exec_identity jsonb
work_items(id PK)            kind ('run'|'maintenance'), executor ('harness'|'data_service'), session_id NULL, source_id, priority,
                             trust_ingress, provenance,
                             state, epoch bigint, owner_incarnation NULL, run_id NULL, segment int,
                             arrival_seq bigint, enqueued_at, ttl_at NULL,
                             suspect bool, solo_crashes int, recovery_active bool, blocked_reason NULL,
                             config_version, exec_identity jsonb,
                             active_ms bigint, hard_deadline NULL, retained_bytes bigint,
                             slot_id NULL,               -- set while the item holds a slot
                             scope_key NULL,
                             recovery_note jsonb NULL,   -- what the recovery marker will say, until it is appended (§5.4)
                             not_before NULL             -- a `resumable` item is not claimable before this time (provider breaker, §3.4)
session_locks(session_id PK) work_item_id, epoch
run_bindings(run_id, segment) slot_id, scratch_id, scratch_gen, areas jsonb [{area_id, incarnation, gen}],
                             bound_at, unbound_at NULL, end NULL ('clean'|'swept'|'crashed'|'unknown'), bytes_used jsonb NULL,
                             runner_kind, stash {sha256, bytes, pushes [{tool_use_id, commit, prerequisites}]} NULL
slot_areas                   see §2.2
slot_tasks                   data-platform.md §1.8 (agent database, beside slot_areas)
slot_bindings(slot_id)       run_id, epoch, egress_profile, open bool      -- read by the broker (§1.8 E1)
egress_log(id PK)            agent, run_id, epoch, slot_id, destination, class, method, request_id,
                             state ('forwarded'|'completed'|'unknown'), at     -- written by the broker; effect rows read by recovery (§1.8 E3, trust-and-egress §5.7)
journal(key PK)              work_item_id, run_id, epoch, call_id, tool, tool_version, effect_class,
                             idempotency ('none'|'key'|'reconcile'), args_hash, approval_id NULL,
                             attempt int, state ('started'|'completed'|'unknown'|'resolved'),
                             result_ref NULL, started_at, ended_at
human_requests(id PK)        work_item_id, run_id, segment, tool_use_id, args_hash, kind ('approval'|'question'), state, expires_at, ...   -- orchestration-and-operators §9.2
```

Each governed read is recorded in the read's `tool_result` Session entry (`origin.items`: the typed IDs of what the read returned), written by the data service in the serving transaction ([memory.md](memory.md)); the erasure cascade masks by those entries, and the Run needs no read set of its own: no Run is fenced by what it read, because the hold cancels every non-terminal Run of the agent (§3.4).

Mutual exclusion of a **Session** is the `session_locks` row (primary key on `session_id`), taken in the claim transaction and released in the terminal transition. It carries the same `epoch` as its Work item and changes with it in the same transaction.

### 3.2 Work item state machine

```mermaid
stateDiagram-v2
    [*] --> queued: intake accepted
    queued --> running: claim
    queued --> expired: TTL (not behind a parked Session)
    queued --> cancelled: control cancel
    running --> parked: park
    running --> resumable: release (drain, data_unavailable, runner_lost, provider_breaker)
    running --> recovering: crash registration
    running --> cancelling: control cancel
    running --> done: complete
    running --> failed: complete / budget backstop
    running --> blocked: workspace or area mismatch at bind
    cancelling --> cancelled
    recovering --> running: recovery complete (resume claim)
    recovering --> blocked: unknown effect, crash limit (correlated item), review
    recovering --> failed: crash limit (item with no correlation ID)
    recovering --> cancelled: control cancel
    parked --> resumable: all requests resolved
    parked --> cancelled: control cancel
    resumable --> running: claim (resume)
    resumable --> blocked: unknown effect, review
    resumable --> recovering: registration (repair needed)
    resumable --> cancelled: control cancel
    blocked --> resumable: operator unblock
    blocked --> failed: operator abandon
    blocked --> cancelled: control cancel
    done --> [*]
    failed --> [*]
    cancelled --> [*]
    expired --> [*]
```

* `queued`: no Run exists yet. `resumable`: a Run exists, is idle and waits for a slot (it came from a park, a clean drain, an outage stop, a runner loss or a provider breaker; a `resumable` item with a `not_before` in the future is not claimable until then). `recovering`: a Run that was running when its incarnation died; the new incarnation holds the recovery claim (§3.3) and repairs it before it runs again. `suspect` is a boolean flag, not a state.
* **Reserving states** (the Session lock is held): `running`, `cancelling`, `recovering`, `parked`, `resumable`, `blocked`.
* **Erasure hold.** Every non-terminal state that has a Run also has an edge to `cancelled` (`failed` for a correlated item) with reason `erased`, taken by the hold transaction (§3.4); it is not drawn. A `queued` item whose payload is erased also ends with reason `erased` (`failed` if it has a correlation ID, else `cancelled`); other `queued` items stay queued through a hold, which refuses claims.
* **`epoch` increments** on every transition *into* `running` except from `recovering` (whose epoch registration already advanced), and on every transition that takes ownership away from a live owner without its cooperation (crash registration, supersession, `blocked`, the erasure hold). It does **not** change on `cancelling` (so the Run can still write its closing records), `park` or `complete`, which end the owner's authority by state.
* **Blocked items** keep exactly their Session reservation and are released only by an operator (`pukumahi work unblock`, `pukumahi work retry`, `pukumahi work abandon`, or `pukumahi recovery review` after a restore), by cancel, or by an erasure hold, which ends the item `failed/erased` (`cancelled/erased` for an item with no correlation ID, [§3.4](#34-fencing)). Nothing else ends a block, and no timeout does. A blocked item is itself the operator review: no Human request is created for it. Reasons: `poison_review`, `unknown_effect`, `workspace_mismatch`, `area_mismatch`, `restore_review`, `session_review`. `blocked_result_timeout` does not end a block: it sends a non-terminal `blocked` event to the orchestrator and escalates to operators ([orchestration-and-operators.md §3.1, §3.6](orchestration-and-operators.md#31-one-result-per-work-item)); the item stays blocked.
* Terminal transitions release the Session lock, write the **Result** (which carries the **Outcome**) with its `deliveries` rows (one table; kinds `result`, `event`) in the same transaction ([orchestration-and-operators.md §3.5](orchestration-and-operators.md#35-data-model-and-the-terminal-transaction)), and make the next Session head eligible.
* A `blocked` or `parked` item holds a slot only while its stash failed (§6.8); `slot_id` is cleared when the slot is wiped, and by a restore or import for the items it blocks ([§2.7](#27-slot-tasks)).

### 3.3 Incarnations: identifying stale ownership

The owner of a running Work item is the **incarnation** recorded in `owner_incarnation`. There is no lease with a wall-clock expiry and no heartbeat between a live Harness and the Data layer.

Registration (`POST /v1/incarnations`, the first call after the Harness gets a token; the data service, which routes by agent credential to that agent's database, mints the id and binds it into the token claims, so it cannot be self-declared) takes the **recovery claim** on every Harness-executed item that needs recovery: items in `running`, items in `recovering` that an earlier incarnation owned (a crash during recovery), and `resumable` items that need repair (a journal row in `started` or `unknown`). An approved call of a parked continuation that was never started has no journal row and is not repair ([§5.4](#54-rebuilding-the-run)). Data-service-executed jobs ([§4.7](#47-maintenance-jobs)) have no incarnation owner and are outside the predicate:

```sql
BEGIN;
SELECT current_incarnation_id FROM agent_state FOR UPDATE;            -- serialises registrations
-- 1. close the previous incarnation
UPDATE incarnations SET state = 'crashed', ended_at = now()
 WHERE id = $prev AND ended_at IS NULL;                              -- a clean drain already set 'closed' and ended_at
-- 2. install the new incarnation
INSERT INTO incarnations ... RETURNING id;  UPDATE agent_state SET current_incarnation_id = $new;
-- 3. recovery claim: every such item now belongs to the new incarnation, state 'recovering', epoch + 1, recovery_active = false
SELECT id FROM work_items WHERE <the predicate below> ORDER BY id FOR UPDATE;   -- row locks in ascending ID (lock order, §3.4)
UPDATE work_items SET state = 'recovering', epoch = epoch + 1, owner_incarnation = $new, recovery_active = false, ...
 WHERE executor = 'harness'
   AND ((state IN ('running','recovering') AND owner_incarnation IS DISTINCT FROM $new)
     OR (state = 'resumable' AND <needs repair>));
UPDATE work_items SET state = 'cancelled', ... WHERE owner_incarnation = $prev AND state = 'cancelling';   -- a cancel already requested completes (terminal transaction)
UPDATE journal SET state = 'unknown' WHERE state = 'started' AND work_item_id IN (...);
UPDATE session_locks SET epoch = w.epoch FROM work_items w WHERE ...;  -- same transaction
UPDATE slot_bindings SET open = false WHERE run_id IN (...);           -- the broker stops serving the dead Runs (§1.8 E1)
-- 4. crash attribution (§5.2), charge of interrupted model calls (§5.6)
COMMIT;
```

Consequences:

* **Stale ownership at restart is recognised by identity, not by time:** any item whose `owner_incarnation` is not the current incarnation is stale, and registration is the only place that converts it.
* **I1.** At most one live incarnation per agent. A second Harness that registers supersedes the first; the first gets `409 stale_incarnation` on its next write and must kill its tools and exit; independently, the runner supersedes its controller on the higher `hello` (§1.4).
* While an item is `recovering`, the write guard accepts only **repair writes**: the closing `interrupted` tool-result entries, the recovery marker (only when no approved call of the turn is still pending, [§5.4](#54-rebuilding-the-run)), the stash registration of a parked or blocked Run ([§6.8](#68-the-workspace-of-a-parked-run); without it the item keeps its slot) and the transitions out of `recovering` (§3.4). The first repair write sets `recovery_active`. The item then moves to `running` (a resume claim, §4.1) or to `blocked`/`failed` (§5.2, §5.3).
* A long event-loop stall changes nothing: no timer in the Data layer is running against a live Harness, so the process cannot lose its own Runs. Whether the loop ever wakes is a process-liveness question, answered in §3.4.

### 3.4 Fencing

**Run-scoped writes.** These are: Session entry appends, journal `start` and `complete`, model-call records (each carries the call's charge), blob references, Human-request creation (`park`), stash registration, `release`, `block`, `complete`. Each is one domain operation (TD-5) whose first statement in the same transaction is:

```sql
SELECT 1
  FROM work_items w JOIN session_locks l ON l.work_item_id = w.id AND l.epoch = w.epoch
 WHERE w.id = $item AND w.epoch = $epoch AND w.owner_incarnation = $inc
   AND ( w.state IN ('running','cancelling')
      OR (w.state = 'recovering' AND $write_kind IN ('interrupted_result','recovery_marker','stash','transition')) )
   FOR SHARE OF w, l;
-- zero rows: RFC 9457 409 "stale-epoch"; nothing is written
```

`FOR SHARE` conflicts with the `FOR NO KEY UPDATE` lock that an `UPDATE` of the same row takes, so a concurrent ownership change waits until the write commits, and any later write sees the new epoch ([PostgreSQL row-level locks](https://www.postgresql.org/docs/current/explicit-locking.html)). **I2:** every run-scoped write is serialised against every ownership change; each write is either entirely before the change or rejected. While a Work item is `cancelling`, only `journal.complete`, tool-result entries and `complete` are accepted. While it is `recovering`, only the repair writes and transitions above are.

For `maintenance` items the guard has no `session_locks` join; it uses `scope_key` instead (§4.7).

**What 409 does.** On `stale-epoch`, `stale_incarnation` or `run_budget_exceeded` the Harness immediately issues `sweep` to the Run's slot (killing tool processes), stops the Run's task, makes no further writes for it, and logs the event. A Run ended by an erasure hold gets the ordinary `stale-epoch`; the cause is its terminal reason `erased`.

**The effect gate.** A journal `start` row is committed, under the guard above, *before* any call whose Effect class is workspace, external or destructive begins. The `start` for a gated call also names its `approval_id`; the data service checks that the approval is answered, unconsumed and bound to the same `args_hash`, and consumes it in the same statement (approval semantics themselves belong to [trust-and-egress.md §3](trust-and-egress.md#3-approvals-and-their-binding)). A Harness that has been fenced therefore cannot begin a new side effect. For effects that a class R process performs through the broker (a `git push` inside a `bash` call) the journal row cannot name the request; the fence there is the broker's: it refuses connections once the slot's binding is closed or stale (§1.8 E1), and its effect trail (E3) is what recovery reads. Fencing cannot undo a call already running downstream; that residue is handled by §5.3 (started actions are *unresolved*, never reissued without reconciliation, same idempotency key across attempts, block where downstream idempotency does not exist).

**The Session lock transfers atomically.** `session_locks.epoch` changes in the same statement block as `work_items.epoch` (registration, claim, block). A Session append joins on both (guard above).

**Erasure hold.** The procedure is a reviewed loop owned by [memory.md](memory.md); this is the execution side. Scan and operator review need no hold. **Every erasure kind holds the agent it changes:** a subject erasure holds each agent with **confirmed hits** (an agent with none is never held and its Runs keep running), and a redaction or a `--session` erasure holds the agent it acts on. The hold is one agent-database transaction that takes `agent_state` first and sets `erasure_hold`: (1) the revocation (memory.md); (2) every non-terminal Run of the agent (`running`, `cancelling`, `recovering`, `parked`, `blocked` or `resumable`) is cancelled under the item's row lock: its pending Human requests are cancelled (§6.4), its stash blob is unpinned and deleted, an item that was owned by an incarnation loses ownership (epoch + 1, slot binding closed, Session lock released), and the Run becomes terminal with reason `erased`, so every such Run is terminal and ownerless in this one transaction; (3) a `scratch.wipe` slot task ([§2.7](#27-slot-tasks)) is created for each slot a Run held, and an `area.reset` task for every slot of the agent, so the cancels and their tasks commit together. While `erasure_hold` is set the claim of §4.1, resume claims included, refuses. The purge, and the lifting of the hold when that agent's purge commits, are memory.md's; the hold has no human step inside it, and an alert fires when it has lasted 15 minutes. No further flag marks the cancelled Runs: the guard above, the Result write, journal `start` and the broker's permit authorisation (trust-and-egress.md [§3.6](trust-and-egress.md#36-permits)) check epoch, ownership and state under the same row lock, so each is entirely before the hold or refused with the ordinary `stale-epoch`. **The end condition waits for a fixed set of Runs.** On an agent that is not held, a Run keeps its scratch until it ends (deleted at Run end, §2.5) and its stash until it is unpinned (§6.8); a subject erasure does not end until every Run that was non-terminal when the `area.reset` tasks were created (at the first review's close) has ended. The set is fixed then, not re-evaluated per pass; a Run claimed later binds only reset copies, and any other source it copies from is scanned or its agent is held. A Run of the set that unbinds from a slot or ends on one has that slot's areas reset again in the same transaction (§2.7), because it may have written to them after the first reset; the end condition waits for those acknowledgements too. `pukumahi delete --force-cancel` (admin) cancels the set's Runs through the same cancel transaction as the hold instead of waiting, and `--agent <a>` scopes it to one agent. The `area.reset` tasks of §2.7 are created for every agent and gate `done`; they do not hold the hold.

**Cancel reasons and the Result.** Every Run cancelled by an erasure (by the hold or by `--force-cancel`) ends with the one reason `erased`, whatever it read. A correlated item ends `failed` with the reason and keeps exactly one Result, written by the terminal transaction; an item with no correlation ID (a schedule firing) ends `cancelled` with the same reason (the reason and the Result field are in [orchestration-and-operators.md](orchestration-and-operators.md)). A `queued` item whose payload is erased fails `erased`. The Result carries `input_erased: true` when the item's own Trigger payload was in the confirmed set; a Run cancelled only because its agent was held does not. The Result carries `effects_unknown: true` when the Run has a journal row of an external or destructive call in `started` or in `unknown` and not yet `resolved` (registration has already turned `started` into `unknown` on `recovering`, `resumable` and `blocked(unknown_effect)` items), or an effect row of the broker's `egress_log` in `forwarded` or `unknown`; the same flag is set on the Result of an item ended by `operator_abandoned` ([§5.3](#53-the-journal-unknown-state-and-what-recovery-does-with-it)). An orchestrator retries an `erased` item only when `input_erased` is absent: a held agent queues the retry, and a later pass may cancel it again. An item whose own input was erased is not retried, because the same input would be found again.

**Lock order** (global, owned here; a transaction that takes more than one of these takes them in this order): `agent_state` → `work_items` rows (ascending ID) → `human_requests` → `session_locks` → `budget_scopes` → `memory_epoch` → the `result_seq` counter (its own row, taken last). The claim, registration, the erasure hold, a purge batch and the terminal transaction all start at `agent_state` (in share mode unless they change it), so none of them can deadlock with another. Two rules keep the `work_items` step ordered: registration locks the rows it will update with `ORDER BY id FOR UPDATE` before its bulk `UPDATE` (§3.3), and the hold locks the item rows of the agent's non-terminal Runs the same way. A transaction that touches a Human request takes the request's **Work-item row first**: answer and expiry lock the `work_items` row, then the request row (§6.3), the same order as cancel, the hold and the terminal transaction. [memory.md](memory.md) and [orchestration-and-operators.md](orchestration-and-operators.md) follow this order and link here.

**Why there is no heartbeat, and what bounds a wedged process.** The purpose of a heartbeat is that a replacement never races a zombie owner. With one process per agent the owner is alive or dead:

* *Dead:* the container's exit closes the control connection, the runner sweeps, the next incarnation's registration revokes ownership. Nothing waits for a timer.
* *Alive and progressing:* it keeps its Runs. Nothing expires them.
* *Alive and wedged (an Extension blocks the loop for good):* the Harness arms `faulthandler.dump_traceback_later(loop_stall_exit, exit=True)` and a 1-second asyncio task that cancels and re-arms it. If the loop does not tick for `loop_stall_exit` (proposal 10 minutes), the process dumps all thread tracebacks to a file and exits ([faulthandler](https://docs.python.org/3/library/faulthandler.html)); the container restart policy starts a new incarnation and §5 recovers. The next start reads the traceback file into the recovery log. A stall exit is an unclean exit and is attributed by §5.2.
* *Run wall-clock Budget as an absolute bound:* each running item carries `hard_deadline = now + remaining_active_budget + grace` (grace 5 min), recomputed at every transition into `running`; parked time is not counted. The data service records each period in which the agent could not make progress (its own downtime, from its last written tick to its restart, and recovery mode) in `agent_pauses`; when a pause ends it adds the pause length to `hard_deadline` of every item that was running during it, so an outage never fails a Run for time it could not use. A run-scoped write after `hard_deadline` is rejected with `409 run_budget_exceeded`, and the item moves to `failed` with reason `wall_clock_budget` the first time that happens or when the data layer sees it expired with no writes for `grace`. This is a Budget limit, not a lease: it does not shorten a Run that is within its Budget, and it never fires for a Parked run.

**Data-layer downtime.** Because no timer expires ownership, nothing needs to be suspended after the data service's own downtime. The Harness retries idempotent writes with the same key (TD-7). If writes stay unconfirmed longer than `outage_window` (15 min), the Harness sweeps its slots, stops the Run with stop reason `data_unavailable` and, when the data layer returns, releases it as `resumable` without counting a crash. Human-request expiry is a business timer, not a lease: after a data-layer outage, requests that fell due during the outage get `outage_grace` (15 min) before their default applies.

**Provider breaker.** While the unknown-outcome breaker of [operations.md §1.7](operations.md#17-retries-are-harness-owned) is open, the Harness claims nothing, and a running Run stops at its next model call and is released `running → resumable` with `not_before` set to the breaker's reopen time, its slot held and no crash counted. The Run is not parked: there is no Human request whose resolution could resume it. Once `not_before` has passed the item is claimable like any `resumable` item (§4.2).

**Transaction scope.** Everything in §2 to §6 uses only transaction-scoped constructs: the row locks (`FOR SHARE`, `FOR UPDATE`) and the single-transaction domain operations above, with no advisory locks, session settings or prepared-statement state, so a connection pooler can be added later by configuration (the lint is in [data-platform.md](data-platform.md)). The Harness never holds a database connection; it receives control events by long-polling `GET /v1/work/stream`, which the data service wakes in process and backs with a database poll (about 1 s, backing off to 5 s when idle). There is no `LISTEN`, and correctness never depends on the wake-up.

### 3.5 Clean shutdown (SIGTERM drain)

One procedure, one timeout (`shutdown_grace`, proposal 60 s, measured from the receipt of `SIGTERM`), one end state.

1. On `SIGTERM` the Harness enters `draining`: it records `incarnations.draining_since` and stops claiming.
2. Each Run stops at its next turn boundary; in-flight tool calls may finish until `shutdown_grace` expires.
3. When the grace expires, the Harness sweeps; calls killed mid-flight are journalled `unknown`.
4. For each running item it writes `release` (`running → resumable`, slot `hold`, no crash), marks the incarnation `closed` and exits.

**End state:** every item that was running is `resumable` (slot held, no crash counted) and the incarnation is `closed`. Docker sends `SIGTERM` and then `SIGKILL` after the stop timeout (10 s by default on Linux, [docker stop](https://docs.docker.com/reference/cli/docker/container/stop/)); the generated Compose sets `stop_grace_period` to `shutdown_grace` + 30 s, so the Harness finishes first. A process killed before `closed` leaves `draining_since` set, which §5.2 uses to avoid counting deploys as crashes. [operations.md](operations.md) links here for the drain.

### 3.6 Invariants

| # | Invariant |
|---|---|
| I1 | At most one live incarnation per agent |
| I2 | Every run-scoped write is serialised against every ownership change; stale writes are rejected |
| I3 | No workspace, external or destructive call starts without a committed journal `start` carrying the current epoch |
| I4 | At most one Run per Session; the Session stays reserved from first claim to the terminal state |
| I5 | Items holding a slot ≤ `S` |
| I6 | A tool process exists only while the runner is bound to the Run's current incarnation; after the control connection ends, none survives the sweep |
| I7 | Workspace identity (scratch and every area copy of the slot) matches the Data layer at every `bind` of an existing workspace, or the item is `blocked` |
| I8 | Every exit from `parked` appends a `tool_result` for each pending call before the Run resumes; no foreign entry sits between a `tool_use` and its results |
| I9 | Parked obligations (Runs, reserved Sessions, retained bytes, per-Session backlog) are capped, checked where the obligation is created |
| I10 | A crash count increments only for a solo crash of a non-draining incarnation |

---

## 4. Admission and concurrency

Intake (rate limits, trust stamping) is specified elsewhere. This section specifies what happens to an accepted Work item.

### 4.1 Concurrency

* **Top-level Runs:** at most `max_concurrent_runs` (`S`, default 1) items hold a slot at any time: `running`, `cancelling` and `recovering` Runs, `resumable` Runs that kept their slot, `parked` or `blocked` Runs whose stash failed (§6.8), and an area-population job while it runs ([§2.8](#28-area-population)). Enforced twice: by the single admission task in the Harness, and in the claim transaction, which counts items with `slot_id` set and refuses a claim that would exceed `S`. Parked and blocked Runs that stashed hold no slot and are not counted.
* **Maintenance jobs** run in a separate pool of `max_concurrent_maintenance` (default 1) that uses no slots. **Area population** has its own pool of one, holds the one slot it fills and is not counted in `max_concurrent_maintenance` (§2.8, §4.7).
* **Claim transaction** (one per start or resume):

```sql
BEGIN;
SELECT 1 FROM agent_state WHERE current_incarnation_id = $inc FOR SHARE;       -- 0 rows: 409 stale_incarnation
-- erasure_hold set or mode = 'recovery' on that row: abort, no claim (§3.4); only `pukumahi recovery open` clears recovery
SELECT … FROM work_items WHERE id = $item AND state IN ('queued','resumable','recovering') FOR UPDATE;
INSERT INTO session_locks(session_id, work_item_id, epoch) VALUES ($sess, $item, $e)
  ON CONFLICT (session_id) DO UPDATE SET epoch = $e WHERE session_locks.work_item_id = $item;
-- 0 rows affected: another item holds the Session; abort
-- not_before in the future on the item: abort (§3.4)
-- probation: abort if another item may not run beside a running suspect (§5.2)
-- choose a slot: the item's own held slot, else an idle slot not held by another item, with no `mismatch` area, no pending slot task (§2.7) and no running population job (§2.8; a population job itself is exempt); none (S slot-holding items already): abort
-- publish the binding the broker consults: INSERT INTO slot_bindings(slot_id, run_id, epoch, egress_profile, open) …
UPDATE work_items SET state='running', slot_id=$slot, owner_incarnation=$inc,
       epoch = CASE WHEN state = 'recovering' THEN epoch ELSE epoch + 1 END,
       hard_deadline = now() + $remaining + interval '5 minutes' WHERE id=$item RETURNING epoch;
COMMIT;
```

The `FOR SHARE` on `agent_state` blocks a concurrent registration until the claim commits, so a claim and a supersession never interleave (I1, I2).

* **Session locks.** One Run per **Session**. With the default *fresh Session per Work item* strategy the lock is never contended. With keyed threads, items for one Session run in arrival order.
* **Concurrency of recovery:** while any suspect is running, total running Runs ≤ 1 ([§5.2](#52-suspects-serial-probation-and-solo-crash-counting)).

### 4.2 Selection: Session heads, then priority, then arrival

1. **Eligibility.** An item is eligible only if it is the head of its Session: no earlier-arrived non-terminal item of that Session exists (`arrival_seq`), and the Session lock is free or already held by this item (a continuation), and its `not_before`, if any, has passed. Priority never overtakes arrival order *within* a Session.
2. **Order.** Among eligible heads, claim by class first, then by arrival (`arrival_seq`, FIFO within a class). The classes, first to last: resume and recovery items (`resumable`, `recovering`), then `high`, `normal`, `low`.
3. **No aging.** Strict priority lets a sustained supply of higher classes keep a `low` item waiting. That is accepted: the wait is bounded only by the queue TTL (§4.4) and by the intake caps, and `pukumahi_work_oldest_ready_age_seconds` alerts on it (§4.6).

### 4.3 Per-source caps

Each agent claims only its own items (ADR-0015), so the only contention inside one agent is between **sources** (an authenticated ingress principal plus Trigger source). A per-source cap at intake keeps one source from filling the queue (§4.4: proposal 50% of `Q_cap`): a burst from one source is rejected with `429` once it holds its share, and other sources still find room. Inside the queue the order is the FIFO of §4.2. The time an accepted item waits is its queue position times the mean Run time divided by `S` ([§4.8](#48-capacity-at-the-decided-targets)); it does not count the wait of items queued behind a `parked` or `blocked` Session head, which lasts as long as the park ([§6.6](#66-session-reservation-and-successors)).

### 4.4 Bounded queue, rejection, TTL, schedule firings

* **Rejected at intake, before acceptance:** the Data layer refuses new ordinary items with `429` (rate or per-source share) or `503` (global `Q_cap` or the byte cap) with `Retry-After`, as RFC 9457 problem details. Nothing is accepted and then dropped, so the durability **Must** for Work items holds. `Q_cap` and the byte cap are per agent; a per-source cap (proposal 50% of `Q_cap`) stops one source filling the queue.
* **TTL:** a queued item may carry an operator-set TTL (per source or per schedule, default none). On expiry the Data layer moves it to `expired` and records an **Outcome** of kind `failed` with reason `expired` and delivers it like any Outcome. TTL does not apply to items queued behind a `parked` or `blocked` Session head.
* **Schedule firings** are Work items created by the Data layer at fire time (unique `(schedule_id, fire_time)`); schedules come from `agent.yaml` and from approved Objectives (M8) only ([memory.md](memory.md)). If the queue is full the schedule's missed-run policy decides: `skip` records a skipped fire and an Outcome; `run-once` keeps one `deferred` fire per schedule, retried at each admission tick; repeated firings collapse into it.
* **Not queued, so not capped:** answers, expiries, resumptions, cancellations and recovery act on items that already exist and create no new queued item; they are bounded by other means (§6.5). Schedule firings are the only items the Data layer creates on its own.

### 4.5 Controls outside Run slots; resumptions

Controls do not use Run slots at all, and resumptions take the next free ordinary slot ahead of everything else.

* **Controls** (cancel, answer or deny a Human request, expire, unblock) are not Runs and never enter the claim path. Their durable effect is one Data-layer transaction (the answer-exactly-once step of TD-5; the cancel transition; audit rows). Their in-process effect (stop a Run, kill its tools) is delivered over the Harness's existing `GET /v1/work/stream` and applied on the event loop. They have their own rate limit, are not counted in `Q_cap`, and work while every slot is busy. Every decision is audited with the actor.
* **Resumptions.** Items in the *resume* and *recovery* classes (`resumable`, `recovering`) are the first class of §4.2, so they go first at the next free slot; a Run that kept its slot resumes in it without waiting. With `S = 1` a resumption therefore waits for a running Run to finish, which is bounded by `T_run`.

### 4.6 Metrics (queue age)

`pukumahi_work_queue_depth{priority,source}`, `pukumahi_work_oldest_ready_age_seconds{priority,source}`, `pukumahi_work_wait_seconds` (histogram, acceptance to claim), `pukumahi_work_source_slot_seconds_total{source}`, `pukumahi_work_rejected_total{reason}`, `pukumahi_runner_slots{state}`, `pukumahi_slots_held_by_stash_failure`, `pukumahi_suspects`, `pukumahi_probation_seconds_total`. Alert rule examples: oldest ready age above a per-priority threshold for 5 minutes; rejection rate sustained; any slot held by a parked or blocked Run.

### 4.7 Maintenance jobs

Maintenance jobs (extraction, re-embedding, area population) are `work_items` rows with `kind='maintenance'`: epochs and incarnation ownership like Runs, no Session lock, and no slot except area population ([§2.8](#28-area-population)), which sets `slot_id` for the slot it fills. **One writer per scope:** a partial unique index `ON work_items(scope_key) WHERE kind='maintenance' AND state='running'`. Extraction and re-embedding run in a pool of `max_concurrent_maintenance` at the lowest priority; area population has its own pool of one (§2.8). Their recovery follows §5 including crash attribution (a poison maintenance job can crash the process as well as a Run). Budget floors and release times for maintenance are outside this document.

**Kinds and executors.** Two maintenance families share the table, told apart by `executor`. *Harness-executed* jobs (extraction, re-embedding, area population) are owned by an incarnation and use the Harness's maintenance pools. *Data-service-executed* jobs need no model and no runner: `erasure` ([data-platform.md §6.2](data-platform.md#62-protocol)) is executed by the data service itself under the same epoch and one-writer-per-scope rules (`scope_key` is the erasure scope; one erasure is active per platform, so the scope is the platform), is not counted in `max_concurrent_maintenance`, has no incarnation owner and so is excluded from the registration predicate of §3.3, and runs in recovery mode: recovery mode holds the Harness-facing surface (claims, intake, delivery, spending), not jobs the data service runs itself.

### 4.8 Capacity at the decided targets

The capacity targets set, per agent: up to 500 Runs a day, about 20 model calls per Run (10,000 a day), up to 4 concurrent Runs, bursts of 10 Triggers a second; up to 20 agents on one platform. The arithmetic the execution design depends on follows. The capacity model and the load test confirm or correct it; values marked as assumptions are not measured.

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

* **The queue cannot absorb a sustained burst, and is not meant to.** `Q_cap` bounds the wait: at `Q_cap = 100` (proposal) the tail of a full queue waits about 100 × 250 s / 4, roughly 1.7 hours. Beyond `Q_cap`, intake rejects with `429`/`503` and the orchestrator retries. Intake itself must sustain 10 requests a second including the rejection path (data platform).
* **Slots:** `S = 4` is 4 runner containers per agent, so 80 slot containers and 80 egress networks for 20 agents, each with its own area volumes. The idle footprint of a slot is **[INFERENCE]** tens of megabytes; the M0.5 capacity model measures it, and the platform sizing belongs to [data-platform.md](data-platform.md).
* **Parked Runs:** if 10% of Runs park (50 a day) with a 7-day maximum, up to 350 could be parked at once. `max_parked_runs = 100` is therefore a deliberate cap with a defined denial path (§6.5), not a limit expected never to bind.
* **Connections:** every Run-scoped write is one short transaction, and the number of concurrent data-layer operations per agent is on the order of `S` plus maintenance, so the per-agent connection allocation is small (sized in the platform design).
* **The load test uses the real runner and the broker**, not only the faux provider and a fake runner. A test that fakes them measures Postgres and omits the slots.

---

## 5. Recovery

### 5.1 Startup sequence

1. Start with no claiming, `/ready` false. Obtain a token; `POST /v1/incarnations` (§3.3). The response lists the items now `recovering`, the crash attribution result and the agent's cursor generation, which the Harness sends in every `hello` (§1.4).
2. `hello{incarnation_id, cursor_generation}` to every slot. Each supersedes its previous controller and sweeps before it replies. Slots that cannot be reached are `Unready` (§1.9).
3. For each `recovering` item, in claim order (§4.2) and subject to the probation rule (§5.2), run the per-item recovery (§5.3 to §5.5). It ends in `running` (a resume claim), `blocked` or `failed`.
4. Begin admission, under the probation rule (§5.2); `recovering` and `resumable` items come first (§4.5). Start-up never writes `agent_state.mode`: the claim transaction refuses while `mode = 'recovery'`, which only `pukumahi recovery open` ends ([data-platform.md §5.6](data-platform.md#56-recovery-mode-fail-closed-per-agent)).

### 5.2 Suspects, serial probation and solo crash counting

Problem: with several Runs in the process, a crash cannot be attributed. Counting it against all of them fails innocent items.

At registration (§3.3), with `n` = number of items (any kind) under the dead incarnation that were `running`, `cancelling` or in **active recovery** (`recovering` with `recovery_active` set, §3.3):

| Previous incarnation | `n` | Effect |
|---|---|---|
| `closed` (clean drain) | any | Released items are plain `resumable`, or `recovering` where repair is needed (§3.3); no count, no suspect flag |
| `draining_since` set, then killed (deploy killed after grace) | any | Plain `recovering`; no count (a deploy is not evidence against an item) |
| unclean, not draining | 1 | `solo_crashes += 1`; `suspect = true`. This includes a crash during the solo recovery of one item |
| unclean, not draining | ≥ 2 | **No count.** All `n` items get `suspect = true` |

* If `solo_crashes ≥ N` (`crash_limit`, default 3): the item is not resumed. An item with a correlation ID moves to `blocked(poison_review)`, so that it keeps exactly one Result and its Session stays reserved; the blocked item is the operator review (no Human request), resolved by `pukumahi work retry`, `unblock` or `abandon`, and it gets its Result when the operator abandons it. If it stays blocked past `blocked_result_timeout`, the orchestrator receives a non-terminal `blocked` event and operators are escalated to; the item does not fail on its own ([orchestration-and-operators.md §3.1, §3.6](orchestration-and-operators.md#31-one-result-per-work-item)). Any other item moves to `failed` with an **Outcome** of kind `failed`. `pukumahi work retry <id>` applies to `blocked` items only: it resets the count and returns the item to `resumable` (operator action, audited). A `failed` item is terminal: the operator resubmits the Trigger, and a correlated item needs a new correlation ID.
* **Serial probation.** While any item with `suspect = true` is `running` or in active recovery, the claim transaction allows no other item to run (ordinary or maintenance) and the Harness starts no other item's recovery. Suspects are resumed one at a time in claim order; the others wait in `recovering` or `resumable`. A suspect stays suspect until its resumed segment ends by `parked`, `done`, `failed` or `cancelled`; then the flag clears. A suspect that is released by a clean drain keeps its flag.
* **Solo by construction.** If the process crashes while a suspect is the only item running or in active recovery, that is a solo crash and increments its count. A poison item cannot hide behind concurrency: it either completes or parks without killing the process (cleared), or crashes alone and reaches `N` after at most `N` solo crashes. The cost to innocent items is bounded: each is delayed by at most `k·T_run`, where `k` is the number of suspects on probation, and none is charged.
* Unclean exits not caused by an item (host reboot, `docker kill`, out-of-memory by a neighbour) are indistinguishable and can charge a solo item up to `N - 1` times; the operator can reset the count. This is accepted and stated.
* Items in `parked` are not running and are never suspects.
* Maintenance jobs follow the same rule.

### 5.3 The journal, unknown state, and what recovery does with it

A journal row is written at `start` (with the Run's epoch, committed before the call, §3.4) and completed with the result. The **idempotency key is deterministic**: `key = sha256(session_id ‖ tool_use_entry_id ‖ tool_use_id)`. It derives from the durable assistant entry, so every attempt at that call, in any incarnation, has the same key. `attempt` counts attempts.

Which calls are journalled: every call whose Effect class is workspace, external or destructive, and every call with an off-host (egress) declaration. Pure reads with no egress are not journalled; an interrupted one is closed with an `interrupted` tool result and may simply be repeated. Memory-class calls are Data-layer domain operations that commit their effect and their journal completion in one transaction (TD-5), so they are never `unknown`.

Registration marks every `started` row of a revoked Run `unknown` (**I3** guarantees no later `start` raced it); recovery acts per class. The model is told in a Harness-written `recovered after interruption` marker entry that lists each unknown call by key.

| Effect class and declaration (operator-declared, bound to tool name and schema hash; undeclared is `none`) | Recovery action |
|---|---|
| workspace | `unknown`. No block; the identity checks (§5.5) guarantee that the scratch and the area copies are the ones the Run left. The model inspects with read tools |
| external or destructive, `idempotency: key` (the downstream deduplicates on the key) | `unknown`; a re-issue of the same tool with the same canonical arguments in the resumed Run is assigned the *same key* (attempt + 1), under the normal approval policy |
| external or destructive, `idempotency: reconcile` (the tool declares a read-only status query) | At the start of the resumed segment, before its first model call, the Harness runs the declared query as a journalled read, records its answer as the resolution, and tells the model |
| external or destructive, `idempotency: none` | **Recovery is blocked** for that item: it moves to `blocked(unknown_effect)`, which is the operator review (no Human request). The blocked item shows the call, its arguments from the stored Session entry, and the time. For each unknown call the operator records `happened` (a synthetic result, no re-run) or `not_happened` (a re-issue is allowed under a **new** key and a new approval) with `pukumahi work unblock <id> --resolve <key>=happened\|not_happened`, or runs `pukumahi work abandon` (fails the item `operator_abandoned`; its Result carries `effects_unknown: true` while any of its calls is unresolved). Audited. Nothing is re-run automatically |
| a class R call (`bash`, a script) interrupted in a Run whose egress profile was `broker` | Read the effect rows of the broker's `egress_log` for that Run and epoch since the call's `started_at` (§1.8 E3). No state-changing request: treat as `workspace`, above. One or more: treat the call as `external` with `idempotency: none`, unless its tool declaration says otherwise, so recovery is `blocked(unknown_effect)` and the blocked item shows the trail (destination, method, request id, completed or not). A row left in `forwarded` or `unknown` with no completion is the half-done case; the operator decides `happened` or `not_happened` as above |

A block created by recovery is not a Human request, so the admission caps of §6.5 do not apply to it (at most `S` per crash; after a restore, one per item that had started); it counts towards `max_blocked`.

### 5.4 Rebuilding the Run

For an item in `recovering` (or a `resumable` item with `unknown` rows): rebuild the Context from the Session log; append `interrupted` result entries only for calls that were in flight: a call with a `started` journal row (now `unknown`), and an ungated read call, which is not journalled, that has no result. **An approved call of a parked continuation that has no `started` row is not interrupted**: its `tool_use` stays open with its answered approval, and the resumed segment runs it through the normal resume path ([§6.2](#62-turns-with-several-tool-calls) step 4). **The recovery marker is appended only after every pending approved call of that turn has its result**, because I8 rejects every other entry while a `tool_use` is open. With no such call the marker is one of the repair writes of this paragraph. Otherwise the marker's content (the unknown calls by key, the deployment-changed note, the area note) stays in `work_items.recovery_note`, the item is claimed without a marker, and the resumed segment runs the pending calls first; the transaction that appends the last result appends the marker and clears the note, and the Context builder emits the marker after the tool results (§6.2 step 5), before the first model call. The repair writes, the only writes the guard accepts while the item is `recovering` (§3.4), are the `interrupted` results, the marker when nothing is pending, and the stash registration; then carry forward Budget totals (a model call interrupted by the crash is charged at its worst case at registration, §5.6); record the new `exec_identity`; then claim (§4.1), which moves the item to `running`. The marker also tells the model that persistent areas are those of the slot it now runs in, and, after a park, that git-ignored files of its scratch were not preserved.

**Execution identity is recorded, not required to match** (routine deploys must not strand Runs). `exec_identity` = Harness and runner image digests, Extension versions, config hash, policy hash, price-table version. If it differs from the one in the Run's last claim, the Harness re-checks policy against the *new* configuration (a tool now denied is not run; the pending result says so) and adds a "deployment changed" note to the marker. Matching of the **workspace** is a different matter and is mandatory (§5.5).

### 5.5 Workspace identity and incarnation check

Every workspace tree has an identity `(id, incarnation, gen)` in a root-owned file `.pukumahi/identity` at the root of its volume, which tool processes cannot write (§2.3): `/scratch/.pukumahi/identity` for scratch (`id` is the `scratch_id`, new for every Run) and `/vol/<id>/.pukumahi/identity` for each area copy (`id` is the `area_id`, created when the volume is first initialised). `incarnation` increments when the volume's content is replaced by an operator reset or a restore; the supported commands must do this and write the new value to the Data layer. `gen` increments at every `bind`. The Data layer records the scratch identity in `run_bindings` and the area identities in `slot_areas` (`incarnation`, `gen`) from the values the supervisor returns at `bind`.

At every `bind` (a new Run: areas; a resume or a recovery: scratch and areas), the Harness passes the recorded values as `expect` and the supervisor compares them with the files:

| Situation | Result |
|---|---|
| Equal | Proceed |
| Different `id` (volume recreated or replaced, empty or foreign) | `identity_mismatch` |
| Same `id`, lower `incarnation` or `gen` than recorded (volume restored from an older state) | `identity_mismatch` |
| Same `id`, higher than recorded (Data layer restored to an older point than the volume) | `identity_mismatch` |

* **Scratch mismatch.** The item moves to `blocked(workspace_mismatch)`, the Session stays reserved, the blocked item is the operator review (no Human request), and the Run is **not** resumed and not replanned silently. The operator may explicitly authorise replanning with `pukumahi work unblock <id> --workspace-reset`: the slot is wiped and given a new `scratch_id`, a system entry tells the model that the scratch was lost and which files it had created, and the external-effect history (journal) is kept untouched, so unknown external calls still need reconciliation (§5.3). Areas are not affected by a scratch reset.
* **Area mismatch.** The slot's copy gets state `mismatch`, so no claim selects that slot, and the item bound to it becomes `blocked(area_mismatch)`. The operator, audited, runs `pukumahi area reset <name> --slot <n>` (`area.reset`, §1.4): the copy is emptied under a new identity, populated again ([§2.8](#28-area-population)) and the slot is selectable again. The blocked item is then unblocked.
* **After a restore or an import** ([data-platform.md §5.6](data-platform.md#56-recovery-mode-fail-closed-per-agent)). The procedure closes the agent's slot bindings, clears `slot_id` on the items it blocks, deletes every stash blob, and creates an `area.reset` slot task for every area copy of every slot and a `scratch.wipe` task for every slot ([§2.7](#27-slot-tasks)), so each volume is re-created empty under a new `incarnation` and the new identities are recorded in the Data layer; nothing relies on rollback detection, and areas are re-populated by population jobs ([§2.8](#28-area-population)). Items in `blocked(restore_review)` have no workspace to resume and no stash: unblocking one starts a fresh scratch as `--workspace-reset` does, and the journal's `unknown` handling (§5.3) reconciles anything after the restore point. A pending push bundle that travelled in a stash is gone with it; its approval was invalidated by the restore.

Detection is guaranteed at bind granularity: any rollback to a state older than the last `bind` is caught. A volume replaced by one restored from after that point is indistinguishable from the live state, and then the journal's `unknown` handling is what reconciles. The supported reset and restore commands **must** replace volumes through a command that assigns a new `incarnation` and records it, so that they always produce a mismatch rather than relying on rollback detection.

A parked Run's stash carries its identity inside the blob record (`{scratch_id, gen, sha256, bytes}`); `import` verifies the digest and the Data layer's record before the slot is bound.

### 5.6 Interfaces to other designs

* **Budget:** each model call is charged when it settles, with its Session entry, and a Run stops when its spend reaches `run.max_cost_usd` ([operations.md](operations.md) owns the accounting). At registration the Data layer charges every model call that the dead incarnation had started and not settled at its worst case, idempotently, and marks it `estimated`: unknown spend stays charged. This document requires the hook and the ordering.
* **Restore:** after a restore, [data-platform.md §5.6](data-platform.md#56-recovery-mode-fail-closed-per-agent) puts the agent in recovery mode, in which every non-terminal item that has a Run (`running`, `recovering`, `parked`, `resumable`, and `blocked` under its old reason) becomes `blocked(restore_review)`, an item in `cancelling` is completed as `cancelled` (its cancel was already decided), `queued` items stay `queued`, and Harness-executed maintenance items are not blocked: registration recovers them as usual (§3.3) and they resume after `pukumahi recovery open`. Open questions are held, approvals are invalidated, and intake, schedule catch-up, delivery and spending are held. `pukumahi recovery review` resolves the blocked items in bulk; they are not Human requests. This document supplies the `blocked` state, its reason codes and the unblock path (§5.5); the restore procedure is data-platform.md's.
* **Telemetry:** a span per `running` segment, linked to the previous segment; recovery attributes (`suspect`, `solo_crashes`, `exec_identity_changed`, `workspace_check`).

### 5.7 Failure handling

| Failure | Handling |
|---|---|
| Crash with 1 Run | §5.2: counted, probation, `failed` or `blocked` at `N` |
| Crash with several Runs | §5.2: serial probation, no counts |
| Crash during recovery step 3 | The next registration takes a new recovery claim; items stay `recovering` (a crash during the solo recovery of one item counts toward its `crash_limit`, §5.2) |
| Runner slot unreachable at recovery | Item stays `recovering`; admission for it waits; `/ready` reflects slot health |
| Workspace mismatch | §5.5 |
| Unknown external call, no idempotency | §5.3 `blocked` |
| Session log unreadable or an entry fails validation | `blocked(session_review)`; operator action |
| Policy now denies the item's pending tool | Result `denied: policy changed`; Run continues with a note |
| Two Harnesses started (compose recreated while old one lingers) | I1: the older one gets `409 stale_incarnation`, sweeps and exits; the runner refuses its lower incarnation |

---

## 6. Parked runs

### 6.1 Identity, Budget, vocabulary

A **Parked run** is a Run whose Work item is in state `parked`. The Run keeps its `run_id` and its Work-item row across parking. Each stretch of execution is a **segment** (`segment` counter, incremented at each transition into `running` from `parked`). The answer is not a new Run: it is the `parked → resumable` transition of the same Work item, as the glossary's **Parked run** entry says. No new `work_items` row is created, which keeps one Result per Work item.

**Budget across segments:** turns and cost accumulate over the whole Run; wall-clock Budget counts **active time** only (`active_ms`), paused while `parked`. Parking happens at a turn boundary after a model response, so no model call is in flight at park time.

### 6.2 Turns with several tool calls

When a model response contains tool calls `C = U ∪ G` (`U` ungated by policy, `G` needing a Human request; an `ask_user` call is always in `G`):

1. Run all of `U` first (journalled, results appended). Nothing in `G` starts.
2. If `G` is non-empty, the Harness stashes the scratch (§6.8), then **one** park transaction creates one Human request per call in `G` (kind `approval`, bound to the stored `tool_use` entry and its `args_hash`; kind `question` for `ask_user`, [orchestration-and-operators.md §9.1](orchestration-and-operators.md#91-two-kinds)) and moves the item to `parked`. A stash that cannot be taken never prevents the park (§6.8).
3. Each request is resolved independently (answer, deny, expiry, cancel, invalidation). The Run stays `parked` until **every** request of the park is resolved ("resume waits for all requests").
4. At resume the Harness executes the approved calls that have no result (each a journalled start that consumes its approval, §3.4; an approved call that had not started before a restart is still pending and runs here, [§5.4](#54-rebuilding-the-run)) and appends their results; denied, expired, cancelled and invalidated calls already have their result entries (§6.4).
5. The Context builder emits one user message with all `tool_result` blocks in `tool_use` order, then any answer text after them, as the provider requires: results must immediately follow the assistant's tool-use message with nothing between, and text goes after all results ([Anthropic: handle tool calls](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls), [parallel tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/parallel-tool-use)). Result *entries* may be appended in any order; the builder reorders. The append-only Session is unchanged.

**I8, enforced by the Data layer:** while the Session's last assistant entry has unresolved `tool_use` ids, the only entries it accepts are `tool_result` entries for those ids. Audit and operator records go to the audit tables, not the Session. This is what makes a long park safe against the provider's ordering rule.

### 6.3 State machine

Work item side is in §3.2. Human-request side:

```mermaid
stateDiagram-v2
    [*] --> open: park transaction
    open --> answered: answer (approve)  [CAS on state=open]
    open --> denied: answer (deny)       [CAS]
    open --> declined: the answerer declines (question only) [CAS]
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

* All transitions out of `open` are one compare-and-set on `state='open'` in a Data-layer transaction that also writes the audit row and (for non-approvals) the `tool_result` entry. This single step is the "atomic timeout transition": an answer and an expiry racing resolve to exactly one winner, and an answer consumed once cannot be replayed.
* **The last open request** of a park moves the Work item `parked → resumable` in the same transaction.
* **Expiry is applied by the Data layer** with its own clock, whether or not the Harness is running. A Harness that is down simply finds the item `resumable` when it starts. After a Data-layer outage, `outage_grace` applies (§3.4).
* **Lock order.** Answer, expiry and cancel each lock the request's `work_items` row first, then the `human_requests` row, then apply the compare-and-set above ([§3.4](#34-fencing) lock order); the erasure hold takes the same order, so none of them can deadlock with another.

### 6.4 Every exit appends a tool result

| Exit | Who writes the result, and what | Run after |
|---|---|---|
| Approved answer | Harness at resume, after executing the call: the real result | Resumes |
| Denied | Data layer, in the answer transaction: `{is_error: true, "denied by an operator"}`; the answer's free text is *not* in the result, and the principal is recorded in the audit row, not in the Session | Resumes |
| Expired | Data layer, in the timeout transaction: the configured default (deny) as above, reason `expired` | Resumes |
| Cancelled by Run or Session control | Data layer, in the cancel transaction: `{is_error: true, "cancelled"}` for every pending call | Item becomes `cancelled`, Session released |
| Cancelled by an erasure hold | Data layer, in the hold transaction: `{is_error: true, "cancelled"}` for every pending call | A correlated item becomes `failed` with reason `erased`, an item with no correlation ID `cancelled` with reason `erased` ([§3.4](#34-fencing)); Session released |
| Config or policy mismatch found at the resume check | Harness: `{is_error: true, "approval invalidated: policy or deployment changed"}`; may open a new request (a new segment parks again) | Continues |
| Workspace or unknown-effect block | Not an exit from `parked` (those are `recovering` or `resumable` items) | See §5 |
| Question answered | Data layer, in the answer transaction: the answer text as a data block stamped at the answering credential's ceiling (`operator`) | Resumes |
| Question declined | Data layer: `{is_error: false, "the user declined to answer"}` | Resumes |
| Question expired, `on_timeout: no_answer` | Data layer, in the timeout transaction: `{is_error: false, "no answer was given within <duration>"}`; with `cancel_run` the item is cancelled instead | Resumes, or the item becomes `cancelled` |

Results written by the Data layer carry trust `system`; they are static text from the transaction, never model- or user-supplied.

**The answer's free text cannot satisfy an effect gate.** A question answer enters the Context as a data block stamped at the answering credential's ceiling (`operator`) ([orchestration-and-operators.md R8](orchestration-and-operators.md#05-invariants)) and an approval's comment at the approver's authenticated trust; neither text can satisfy an effect gate.

### 6.5 Resource bounds on parked obligations

Parking releases an execution slot, which `max_concurrent_runs` does not count. Four separate bounds cover the population the slots no longer limit; each applies per agent and per source and is enforced **where the obligation is created**.

| Bound | Counted | Default (proposal) | Enforced at | Over the bound |
|---|---|---|---|---|
| `max_parked_runs` | items in `parked` | 100 total; 20 per source | the park transaction | The gated call is **denied** immediately: `tool_result` `{is_error: true, "approval capacity exhausted"}` is appended, audited, and the Run continues; no obligation was created |
| `max_reserved_sessions` | Sessions with a reserving item (`running`, `cancelling`, `recovering`, `parked`, `resumable`, `blocked`) | 100 | claim of a new Session | New Sessions are not claimed; intake refuses new keyed-thread Sessions with `503` |
| `session_backlog_max` | items queued behind one Session head | 10 (5 when the head is `parked` or `blocked`) | **intake** | `429` for the source, problem type `session-busy`, naming the parked Run |
| `max_parked_bytes` | `retained_bytes` summed over parked items: pending tool-call arguments, request payloads, successor payloads | 2 GiB | the park transaction and intake of successors | Park denied as above; successor refused with `503` |

* `retained_bytes` is maintained per item in the transaction that changes it. Scratch stashes are not part of it and never cause a denial: a stash that cannot be taken leaves the Run holding its slot instead (§6.8).
* **Maximum lifetime.** `human_requests.max_timeout` (default 7 days) caps every request's `expires_at`; configuration with a longer `default_timeout` fails validation. A parked Run is thus guaranteed to leave `parked` within that time.
* **Exemptions are bounded.** Items queued behind a `parked` Session head are exempt from TTL and crash counts: they still count towards `session_backlog_max`, `max_parked_bytes` and `Q_cap`.
* **Nothing accepted is dropped.** Everything above is explicit rejection (`429`/`503`) or an explicit audited denial, never an accepted-then-dropped item.
* **Blocked items** are also capped: at `max_blocked` (default 20) admission of new Runs halts, `/ready` stays true and `/status` shows `degraded: operator_review_backlog`, because blocked items cannot be rejected after the fact.

### 6.6 Session reservation and successors

* The Session lock is held from the first claim through every `parked`, `recovering` and `resumable` period until the continuation reaches a terminal state. No Run can interleave into a parked thread, which is what keeps I8 true.
* A Run is cancelled by `POST /v1/work/{cid}/cancel`, a **control** (§4.5): authorised for the original principal or an operator, audited, never queued. It cannot approve anything. Cancelling by a "cancel that" message on a keyed thread is M8, with keyed-thread Sessions.
* Claiming a `resumable` Run goes through the claim transaction (§4.1), which checks the epoch and the incarnation, so a resumed Run is fenced like any other.

### 6.7 Operator-visible expiry and cancel

All of these are operator-surface operations on the data service, audited with the operator principal; the `pukumahi` CLI names are provisional.

| Operation | Effect |
|---|---|
| `GET /v1/operator/agents/{a}/parked`, `pukumahi parked list` | Each parked Run: `run_id`, source, Session, age, `expires_at`, requests with kind and tool, `retained_bytes`, whether it holds a slot, number of queued successors, and the oldest successor's age |
| `pukumahi parked expire <run>` | Apply the configured default now to all open requests (same CAS as timeout) |
| `pukumahi parked cancel <run>` | Cancel path of §6.4 |
| `pukumahi parked sweep --older-than 3d --action expire\|cancel [--source S]` | Bulk form; dry-run by default |
| `/status` | `parked_runs`, `reserved_sessions`, `parked_bytes`, `blocked`, each with its cap, and `oldest_parked_age` |

Metrics and alerts: `pukumahi_parked_runs`, `pukumahi_parked_retained_bytes`, `pukumahi_reserved_sessions`, `pukumahi_parked_oldest_age_seconds`, `pukumahi_park_denied_total{reason}`, `pukumahi_session_backlog_rejected_total`; alert on any park denial within 5 minutes, on usage above 80% of any cap, and on `oldest_parked_age` above 80% of `max_timeout`.

**Authority.** Every operation above is an operator-surface call by an individual operator principal holding the role it needs ([orchestration-and-operators.md §8.2, §8.5](orchestration-and-operators.md#85-the-authorisation-function)); a `service` credential can cancel only its own correlated work. The answer transaction records the principal and checks its authority for the request kind: approvals by an `approver` or `admin`; questions by any `approver` or `admin` ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)).

### 6.8 The workspace of a parked Run

A parked or blocked Run must not pin a slot for up to days, and its files must survive.

* **Scratch is stashed.** At park (after the `U` calls finish) and when an item with a live scratch moves to `blocked`: `unbind(export{exclude_ignored})` streams the **stash**, the scratch excluding git-ignored paths (dependency directories, build output), as a tar to the Harness, which writes it as a content-addressed blob (pinned until the Run is terminal, deleted when it is unpinned) and registers `{scratch_id, gen, sha256, bytes}` in `run_bindings`; then the slot is wiped and freed (`slot_id` cleared). The Harness never parses the archive. At resume the claim picks a free slot, `import` extracts under uid `T`, identity is verified against the record, and the Run continues; it may land in a different slot, so the areas it sees are that slot's copies (§2.4), and the recovery marker says that git-ignored files were not preserved. Because the stash is a blob it is covered by the Data layer's retention, backup and erasure machinery, and it works across Kubernetes pods without a shared scratch volume. A `blocked(workspace_mismatch)` item has no valid scratch to stash. A restore or import deletes every stash blob ([§5.5](#55-workspace-identity-and-incarnation-check)).
* **Pending pushes travel with the stash.** For each pending effect that has a `commit` argument (a `git_push`), the Harness first runs in the slot, in the call's `cwd` (an area or scratch path, one of the `git_push` arguments in [trust-and-egress.md §3.6](trust-and-egress.md#36-permits)), a bounded `git bundle` of that commit relative to the target branch (only the commits the push would add) and writes it to `/scratch/work/.pukumahi-stash/<tool_use_id>.bundle`; the stash records `{tool_use_id, commit, prerequisites}`, the prerequisite commits the bundle needs. The export always includes `.pukumahi-stash/`, whatever the ignore rules say, so the bundle is part of the stash and counts against `max_stash_bytes` and `workspace.max_bytes`; over the cap the Run keeps its slot (next bullet). The `cwd` is bound by `args_hash` but is not part of the canonical operation. At resume the slot may not hold that clone, so, after `import`, the approved call starts (its journal `start` consumes the approval) and the push runs from a scratch-local bare repository: the Harness builds `/scratch/work/.pukumahi-stash/<tool_use_id>.git` from the bundle plus the recorded prerequisites fetched from the remote through the broker, and pushes from it. If the repository cannot be built or the push fails, the approval stays consumed and the call returns an error result; the model may request the push again, which needs a new approval.
* **A stash never denies the Human request or the block.** If the stream exceeds `max_stash_bytes` (proposal 256 MiB), or would push the agent over `workspace.max_bytes`, no stash is taken: the Run stays `parked` or `blocked` and **keeps its slot**, scratch intact (slot `Held`, `slot_id` set). It counts against `max_concurrent_runs` (I5), the metric `pukumahi_slots_held_by_stash_failure` increments, and a warning is raised. When it resumes, it rebinds the same slot with no import.
* **Cancel, or expiry that ends the Run:** the stash blob is unpinned and deleted at once, not left to blob GC; a Run that kept its slot has its scratch wiped like any ended Run (§2.5).

---

## 7. Parameters

All are configuration with the stated defaults as proposals. Capacity targets are decided ([§4.8](#48-capacity-at-the-decided-targets)); the values below follow from them and are confirmed by the capacity model and the load test. Slot-count, network and TLS values live in the deploy descriptor, not in `agent.yaml`.

| Parameter | Default | Section |
|---|---|---|
| `max_concurrent_runs` (S) | 1 | §4.1 |
| `max_concurrent_maintenance` | 1 | §4.7 |
| area-population pool | 1 (fixed, its own pool) | §2.8 |
| Claim order: resume and recovery, `high`, `normal`, `low`; FIFO within a class | fixed | §4.2 |
| `Q_cap`, per-source share, byte cap | 100, 50%, set by the capacity model | §4.4, §4.8 |
| `crash_limit` (N) | 3 | §5.2 |
| `loop_stall_exit` | 10 min | §3.4 |
| `shutdown_grace`, container `stop_grace_period` | 60 s, `shutdown_grace` + 30 s (derived) | §3.5 |
| `outage_window`, `outage_grace` | 15 min, 15 min | §3.4 |
| Budget backstop grace | 5 min | §3.4 |
| `sweep_timeout` | 5 s | §1.6 |
| `max_parked_runs` (total / per source) | 100 / 20 | §6.5 |
| `max_reserved_sessions` | 100 | §6.5 |
| `session_backlog_max` (normal / behind parked) | 10 / 5 | §6.5 |
| `max_parked_bytes` | 2 GiB | §6.5 |
| `max_stash_bytes` | 256 MiB | §6.8 |
| `human_requests.max_timeout` | 7 d | §6.5 |
| `max_blocked` | 20 | §6.5 |
| Runner `out_cap`, per-call deadline default | 10 MiB, from tool policy and Budget | §1.4 |
| Kubernetes keepalive idle / interval / count / user timeout | 30 s / 10 s / 3 / 60 s | §1.7 |
| `workspace.scratch.max_bytes` (per Run) | 5 GiB | §2.6 |
| `workspace.max_bytes` (per agent), area `max_bytes` (per copy) | 120 GiB, set per area | §2.6 |
| Soft-quota sampling interval, overshoot grace | 30 s, 110% | §2.6 |

---

## 8. Acceptance tests and verification plan

The M0.5 sandbox spike must show each of the following on Linux and Docker Desktop (macOS) before the design is called proven; each is a test in the conformance suite afterwards. Failures change the design, not the test.

| # | Test |
|---|---|
| S1 | As `T` with no supplementary groups: `connect()` to the control socket fails; `ls /ctl` fails; `/proc/<supervisor>/{environ,fd,mem}` unreadable; the supervisor creates the socket under effective gid `G_ctl` without `CHOWN` |
| S2 | As `T`: `unshare -U`, `unshare -m`, `mount`, `setns`, `ptrace` of the supervisor, and `connect()` to any address other than the broker all fail |
| S3 | A sibling slot's volumes do not exist in this container; the Docker socket path does not exist; no `/dev` entries beyond the default set |
| S4 | Self-check refuses to become ready when: a capability is added, `no-new-privileges` is off, `agent/` is mounted writable, a bind mount is present, a volume of another slot is mounted, an unexpected interface or route exists, the reaper is dead |
| S5 | Harness `kill -9` at a random moment: within 2 s no tool process exists in any slot (no process of uid `T` other than the reaper itself), including double-forked, `setsid`, fork-bomb and **completely full PID cgroup** cases; the reaper acknowledges the sweep without hitting `sweep_timeout`; when the reaper has been killed first, the container restarts and the slot returns idle; the `hello` reply arrives only after the sweep; the slot bindings are closed and the broker's connections for those slots are dropped |
| S6 | A higher-incarnation `hello` supersedes and sweeps; a lower one with the same cursor generation is refused; a `hello` with a different cursor generation resets the runner's recorded `(generation, max_incarnation)`, adds the replaced generation to the retired list, and supersedes and sweeps; a later `hello` carrying a retired generation is refused and the controller is untouched |
| S7 | `fs.*` operations refuse symlink and `..` escapes (`RESOLVE_BENEATH`), including a symlink from scratch to `/scratch/.pukumahi` or `/ctl` |
| S8 | `exec` deadline is enforced with the Harness event loop blocked |
| S9 | Workspace identity, for scratch and for an area copy: recreate, restore-older and restore-newer volume cases each yield `identity_mismatch`; `T` cannot rename, replace or delete `.pukumahi` or `data` |
| S10 | `export` then `import` into a different slot reproduces the tree without git-ignored paths; a tampered archive is rejected by digest; an over-cap export aborts and leaves the slot `held` |
| S11 | Scratch deletion: after `unbind(wipe)` the slot's scratch is empty and the next Run sees none of the previous Run's files; `scratch.wipe` on a `Held` slot does the same under a new `scratch_id`; `T` cannot modify `/scratch/.pukumahi` |
| S12 | S1 to S11 and S14 to S16 on Docker Desktop for macOS (Linux VM) |
| S13 | Kubernetes (later): with and without a NetworkPolicy-enforcing CNI, self-check 3 passes and fails closed respectively |
| S14 | Quota: a scratch over its limit stops the call with `workspace_quota`; an area copy over its limit is reset after unbind (new identity, empty) and its slot stays selected |
| S15 | Broker route: from a slot only the broker is reachable (a public address, the host gateway, a sibling slot's subnet, the metadata address and an external DNS name all fail); the source network identifies the slot; a closed binding or a stale epoch is refused; with the broker down the tool sees a failure and the Run continues |
| S16 | Slot tasks: an `area.reset` and a `scratch.wipe` task are executed only on a slot that is not `Bound`, acknowledged with the new identity, and the slot is not claimable while one is pending; the same tasks run on a `Held` slot without waiting for its item (restore and import leave no item with `slot_id` set; unblocking a `restore_review` item starts a fresh scratch); an erasure creates `area.reset` for every agent of the platform and reports `done` only after every task is acknowledged; the hold of an agent creates `area.reset` for every slot of that agent; a Run of the fixed wait set that unbinds from a slot (drain, park, block) or ends on one gets that slot's areas reset again, and `done` waits for it (a Run that writes into an area copy after the first reset leaves no content once the erasure is `done`); restore and import report ready to open only after every task is acknowledged |

Recovery and fencing, tested with the fake runner and real Postgres: a stale write after an ownership change is rejected and not applied; a write and an ownership change racing (many iterations) never leave a write applied after the change; in `recovering` only repair writes are accepted; `kill` at each step of the claim, registration, park, answer, expire and complete transactions; two Harness instances; crash counting under 1, 2 and 4 running items; probation order; the `SIGTERM` drain end state (all running items `resumable`, incarnation `closed`) and drain then `SIGKILL`; scratch and area identity mismatches; each row of §5.3, including the effect-trail row; an erasure hold racing a Result write, a journal `start`, a permit authorisation, a claim, a registration and a terminal transaction (many iterations, no deadlock under the lock order of §3.4), with every non-terminal Run of the agent cancelled (`erased`, and `effects_unknown` on the Result of a Run with a started effect or an unresolved `unknown` call) and a queued item with an erased payload failing `erased`, for a subject erasure, a redaction and a `--session` erasure alike; registration racing the hold (many iterations, no deadlock: both start at `agent_state` and lock item rows in ascending ID); an agent with no confirmed hits never held; the erasure's end condition waiting for exactly the Runs that were non-terminal when the `area.reset` tasks were created (a Run on a `Held` slot with pre-reset scratch included; a Run claimed afterwards not waited for and bound only to reset copies), `--force-cancel` ending them, and `--force-cancel --agent` ending only one agent's; `pukumahi deploy` closing the open tasks of a removed slot or area, and `pukumahi agent retire` cancelling the agent's non-terminal items; answer, expiry, cancel and the hold racing on one item (many iterations, no deadlock under the lock order); a claim refused while `mode = 'recovery'` after Harness start-up and after an import before `pukumahi recovery open`; `hard_deadline` extended across a recorded pause; park and block with a stash over the cap (the Run keeps its slot, counts against `S`, the Human request is still created); the parked-bounds table under a source that parks continually (the denial path, no accepted-then-dropped item); expiry versus answer race; a Session never receiving a foreign entry while its tool results are pending; the claim order of §4.2 (priority, then FIFO, and the per-source caps of §4.4); a crash during a solo recovery counted toward `crash_limit`, a crash during a multi-item recovery counted against no one; registration after a crash in `recovering` and with a `resumable` item needing repair; registration with a `resumable` item whose only open call is an approved, unstarted one (no `interrupted` entry; the resumed segment executes the call exactly once); a turn with two approved calls, one started and one not, interrupted by a crash (the started call closes `interrupted`, the unstarted one runs exactly once on resume, the recovery marker follows the last result, and no entry ever sits between a `tool_use` and its results); a stash written in `recovering`; a pending `git_push` commit carried across park by its bundle and pushed after resume from the scratch-local bare repository in a slot whose copies lack the base commits, and a failed push that consumes the approval and returns an error; `area.reset` on restore, erasure and an over-quota copy, each followed by a population job that runs outside Run Budgets and the per-Run egress cap, in its own pool of one (an extraction never waits behind it), not serialised against an erasure, leaving its slot selectable while it waits in backoff, and starting again from `area.reset` after a crash; a slot task acknowledgement and its recorded identity committing together (a crash between them leaves neither); a `hello` with a new cursor generation against a runner remembering a higher incarnation, and a `hello` with the retired generation refused afterwards; a provider-breaker release leaving a `resumable` item with `not_before` that no claim takes early; a stash blob deleted at unpin and by restore and import; a `git_push` with `cwd` in an area bundled at park; a reaper sweep that completes only when `/proc` shows no tool process (no process of uid `T` other than the reaper).

Erasure hold, tested with real Postgres: after the hold transaction every cancelled Run is terminal and ownerless, and its later Session append, journal `start`, Result write and permit authorisation each fail with the ordinary `stale-epoch` (no separate code), many iterations racing the hold; a Result of an item whose own Trigger payload was in the confirmed set carries `input_erased: true`, and a Result of a Run cancelled only because its agent was held does not.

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
| A Compose network with `internal: true` is externally isolated | [Compose networks](https://docs.docker.com/reference/compose-file/networks/) |
| A path lookup without search permission on a directory fails with `EACCES` | [path_resolution(7)](https://man7.org/linux/man-pages/man7/path_resolution.7.html) |
| The Docker daemon has a `--default-address-pool` option for network subnets | [dockerd reference](https://docs.docker.com/reference/cli/dockerd/) |

Not verified against a primary source (**[INFERENCE]**): Docker Desktop for macOS behaves as Linux for uid and mode semantics on named volumes; `/proc` visibility under every supported kernel and Yama setting; the effective-gid socket-creation trick on every volume driver; whether Docker's embedded DNS resolves external names on an `internal` network; the number of Docker networks the daemon's address pools allow; the sweep's behaviour under a sustained fork storm at the configured `pids_limit` and with a completely full PID cgroup (the pre-forked reaper, S5). Each is an acceptance test in §8.

---

## 10. Decisions, open items and the erasure inventory

### 10.1 Decisions

| Decision | Applied in |
|---|---|
| Workspace: persistent areas, one private copy per slot, plus per-Run scratch deleted when the Run ends (nothing retained); artefact blobs and commits through the broker; size limits per area copy, scratch and agent, an over-quota copy always reset | §2, §1.3, §1.5, §5.5, §6.8 |
| Egress: the runner's only route is the credential broker with per-agent allowlists; credentials never in the runner or the Harness | §1.1, §1.8, §5.3 |
| Capacity per agent: 500 Runs a day, about 20 model calls per Run, 10,000 a day, 4 concurrent Runs, bursts of 10 Triggers a second, 20 agents per platform; controls bypass slots and resumptions go first at the next free slot | §4.5, §4.8, §6.5, §7 |
| Topology: one data service routing by agent credential, one Postgres with a database per agent | §3.3, §3.4, §0 |
| Trust gated at sinks, per-credential ceilings ([trust-and-egress.md](trust-and-egress.md), [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md), [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)). There is no per-Run exposure: everything a Run writes and every area is `external` | §1.1, §1.8, §2.2, §6.4 |
| Orchestrator contract and operator principals: correlated Work items end in one Result; a blocked item ends only by an operator or an erasure hold, and is itself the operator review; two Human-request kinds, `approval` and `question`; individual operator principals; service credentials never approve ([orchestration-and-operators.md](orchestration-and-operators.md), [ADR-0019](../adr/0019-orchestrator-contract-and-operator-principals.md)) | §3.2, §5.2, §6.2 to §6.4, §6.7 |
| Erasure complete inside the platform ([data-platform.md §6](data-platform.md#6-erasure-inside-the-platform)), as a reviewed loop: every erasure kind holds the agent it changes (a subject erasure only agents with confirmed hits), and the hold cancels every non-terminal Run of that agent (one reason `erased`, `effects_unknown` where an effect may have started), deleting its scratch and stash and resetting its slots' areas; a subject erasure ends only when every area copy of every agent has been reset by slot tasks the Harness executes on any slot that is not `Bound` and acknowledges (again for a slot a waited-for Run unbinds from or ends on), and every Run that was non-terminal when those tasks were created has ended | §2.7, §3.4, §4.7, §10.3 |
| Zero-pause backup with a fail-closed recovery mode; after a restore or import every item that had started is blocked (`queued` items stay queued), bindings are revoked, `slot_id` cleared, stashes deleted, and every slot's area copies are reset and scratch wiped by slot tasks; the claim refuses in recovery mode until `pukumahi recovery open` ([data-platform.md §5](data-platform.md#5-backup-and-restore)) | §2.7, §5.5, §5.6 |
| Triggers come only from the orchestrator and `pukumahi run`; the Harness has no inbound listener | §1.1 |
| Slot tasks (desired state per slot in the agent database beside `slot_areas`, executed and acknowledged by the Harness); area population as a maintenance job in its own pool of one, outside Run Budgets and the per-Run egress cap; one global lock order `agent_state` → `work_items` → `human_requests` → `session_locks` → `budget_scopes` → `memory_epoch` → `result_seq`; the provider breaker releases to `resumable` with `not_before` | §2.7, §2.8, §3.4 |

### 10.2 Still open

| Item | What is left open here | Designed to work either way because |
|---|---|---|
| Sandbox spike (M0.5) | Linux and Docker Desktop results for every **[INFERENCE]** acceptance test of §8, including the isolated-bridge behaviour on Docker Desktop | Failures change the design, not the test |
| Numbers: `S`, `Q_cap`, parked bounds, stash and scratch sizes, the idle footprint of a slot, the area-population allowance against clone sizes and the broker's daily caps | The capacity model (M0.5) and the load test with the real runner and broker | The mechanisms do not depend on the values |
| Kubernetes | Pod-per-slot transport and per-slot volumes (a later milestone) | §1.7 fixes the protocol now; S13 is repeated there |
| MCP servers | Later; hosting and credentials are specified in [trust-and-egress.md](trust-and-egress.md) when built | The runner has no MCP class |

### 10.3 Data classes for the erasure inventory

[data-platform.md §6.1](data-platform.md#61-reach) lists these in the platform's erasure inventory. Stashes are ordinary Data-layer blobs and follow its rules.

| Data class | Erasure |
|---|---|
| Live scratch of Runs holding a slot | The erasure hold cancels every non-terminal Run of a held agent, and a `scratch.wipe` slot task for each slot it held deletes the scratch ([§2.7](#27-slot-tasks)). On any other agent the scratch is deleted when its Run ends (§2.5), and a subject erasure waits for every Run that was non-terminal when its `area.reset` tasks were created (§3.4) |
| Stash blobs of parked and blocked Runs (§6.8) | The hold cancels those Runs, which unpins and deletes their stashes; on an agent that is not held a stash is deleted when its Run ends, and the erasure waits for that Run if it is in the set of §3.4; a restore or import deletes every stash blob; a stash is deleted when unpinned, not at GC |
| Area contents | Erasure creates an `area.reset` slot task for every area copy of every agent of the platform (§2.7), held or not, and again for every slot of a held agent and for the slot a fixed-set Run unbinds from or ends on (§3.4); nothing is searched or reviewed per path; population jobs refill the copies afterwards (§2.8). A refill from an upstream that still contains the subject is new ingestion outside the erasure; the operator erases upstream |
| Area provenance (`run_bindings`, journal) | Run and Work-item IDs, no content; removed with the Run's records |
| Effect rows of the broker's `egress_log` | In the cascade; paths can contain personal data ([trust-and-egress.md §5.7](trust-and-egress.md#57-the-request-log)) |
| `recovered` marker entries | Session entries; follow Session redaction |
| Runner-buffered output | Never persisted |
| A slot's scratch after `wipe` | Deleted at wipe; nothing remains |
