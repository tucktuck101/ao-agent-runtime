# Trust, approval and egress

Design for how an always-on agent decides what it may send where, who must approve, how trust crosses agents, and how credentialed network effects are enforced when the runtime itself is untrusted. The decisions are in [§0.2](#02-adopted-decisions) and are recorded in [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md) and [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md). Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md); terms new to this document are defined in [§0.4](#04-new-terms).

Nothing here is implemented. Names of tables, endpoints, files and metrics are indicative; the owner of each component finalises them in code. Numbers marked *proposal* are defaults to be confirmed by the capacity model and the load test. External facts were checked against the sources in [§11](#11-external-facts-relied-on); statements not checked against a primary source are tagged **[INFERENCE]** and are named acceptance tests in [§10](#10-acceptance-tests).

Companion designs: [execution.md](execution.md) (tool runner, journal, Parked runs), [memory.md](memory.md) (provenance capture, the `forget` rule, deletion), [operations.md](operations.md) (scrubbing, tool declarations, credentials), [orchestration-and-operators.md](orchestration-and-operators.md) (Results on the wire, operator principals, Human requests) and [data-platform.md](data-platform.md) (one data service routing by agent credential, one Postgres with a database per agent; what this design needs from it is in [§9.1](#91-what-this-design-needs-from-the-data-platform)).

## Contents

0. [Scope, premises and vocabulary](#0-scope-premises-and-vocabulary)
1. [Provenance model](#1-provenance-model)
2. [Sink gating](#2-sink-gating)
3. [Approvals and their binding](#3-approvals-and-their-binding)
4. [Trust across agents](#4-trust-across-agents)
5. [The egress broker](#5-the-egress-broker)
6. [Later: MCP](#6-later-mcp)
7. [Memory implications](#7-memory-implications)
8. [Approval volume: metric and load test](#8-approval-volume-metric-and-load-test)
9. [Interfaces and parameters](#9-interfaces-and-parameters)
10. [Acceptance tests](#10-acceptance-tests)
11. [External facts relied on](#11-external-facts-relied-on)
12. [Open items](#12-open-items)

---

## 0. Scope, premises and vocabulary

### 0.1 What this document owns

| § | Area | Not owned here |
|---|---|---|
| 1 | What provenance is stamped and by whom, and the rule that everything a Run writes is `external` | Capture of per-entry provenance in Memory items (memory.md MEM-8.1, which this design reuses) |
| 2 | Destination allowlists, effect classes with egress, the sink decision table, and the rule that authenticated outbox deliveries are outside it | The delivery protocol for Results and events ([orchestration-and-operators.md §4](orchestration-and-operators.md#4-delivery-protocol)); intake rules ([orchestration-and-operators.md §2](orchestration-and-operators.md#2-trigger-api)) |
| 3 | What an approval binds (including the exact outbound operation), who enforces it, argument display, immutable file snapshots, "allow once" and "always allow" | The Human-request state machine and Parked runs (execution.md); who may approve ([orchestration-and-operators.md §8](orchestration-and-operators.md#8-operators-and-service-credentials)) |
| 4 | Ceilings per ingress credential, the intake stamp, Results as external content, credential separation | Trigger and Result wire forms and intake ([orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents)); principals ([§8 there](orchestration-and-operators.md#8-operators-and-service-credentials)) |
| 5 | The egress broker, its credential store, slot egress configuration, request log, journal and idempotency interplay, failure modes | Postgres topology, backup and restore, TLS policy ([data-platform.md](data-platform.md)) |
| 6 | The chosen shape of MCP when it is built (Later) | |
| 7 | How Memory shows and restricts external-derived content | Memory schema, the `forget` rule and deletion (memory.md) |
| 8 | The approvals-per-agent-per-day metric and how the load test measures it | The load test harness itself (roadmap M7) |

### 0.2 Adopted decisions

1. **Trust model A.** Provenance is stamped on every Session entry everywhere, but low trust does not by itself block a tool. Gating happens at **sinks**: per-agent operator allowlists of destinations (orchestrator callback, git organisation, Slack channel, registries). Reads from allowlisted sources pass. Every credentialed action that is not listed in the destination's `auto_effects` asks for human approval, whether or not the Run has seen external content; sending to a destination that is not on the allowlist is refused or asked per [§2.2](#22-two-layers-reachable-hosts-and-destination-entries). External-derived Memory is labelled and quoted as data, not hidden. Approvals per agent per day (target: under 5 in steady state) is a design metric measured in the load test.
2. **Trust across agents.** A trust ceiling per ingress credential kind, and the ceiling is the stamp: there is no declared trust and no per-part trust. The orchestrator's `service` credential has a fixed ceiling of `external`, so one agent's Result reaches the next as ordinary external content: there is no reference to a stored Result and no cross-database read at intake. Everything a Run writes (Memory items, Results) is `external`; `operator` trust comes only from the operator surface ([§1.4](#14-run-writes-are-external)). The orchestrator's routing credential is separate from operator authority. There are no signed attestations; cross-platform provenance is Later ([§4.5](#45-cross-platform-provenance-later)).
3. **Egress and credentials.** An egress proxy with a credential broker, part of the data platform. The tool runner's only network route is the broker, which allows only per-agent allowlisted destinations. Credentials are injected by the broker; neither the tool runner nor the Harness holds effect credentials (the Harness keeps only its model-provider key and data-service token). The broker refuses credentialed effects that need approval unless an active permit for that exact operation exists, and for a credentialed HTTP effect it builds the outbound request itself from the canonical operation ([§3.10](#310-exact-operation-binding)); reads from allowlisted sources pass; every request is logged against the Run. "No general internet access" is the invariant ([ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)).
4. **Topology A.** One data service routing by agent credential; one Postgres with a database per agent.
5. **`auto_effects` is empty by default; every credentialed action not in it asks.** It is configurable per destination, but until an operator chooses otherwise every credentialed action asks for human approval, regardless of what the Run has read. The approval offers "allow once" (the intended default: one permit) and, to an `admin` approver and only for an effect inside a routine shape ([§2.5](#25-the-decision-table)), "always allow", which adds that effect shape to the destination's `auto_effects` as a new version of the agent's egress config: an audited change attributed to that principal and committed in the agent's database together with the answer. A destructive effect always asks and is never always-allowed ([§3.9](#39-allow-once-and-always-allow)). Approvals will be higher at first and fall as operators choose "always allow" ([§8](#8-approval-volume-metric-and-load-test)).
6. **An approval of an egress tool call binds the exact outbound operation** ([§3.10](#310-exact-operation-binding)): the canonical operation is pure templating over the stored arguments and the declaration, in the shared contracts module; the data service computes it when it creates the Human request and the broker recomputes it at send. The broker builds every credentialed HTTP effect request from it and checks a git push against it, and refuses any request whose digest differs. Approvals of tool calls that are not egress tools (installing a skill, proposing an Objective) bind `args_hash` of their arguments and have no canonical operation.
7. **Triggers come only from the orchestrator and from `pukumahi run`.** There are no built-in inbound adapters and no connector containers; webhook and polling sources (GitHub, Slack, email) are handled by the orchestrator, which calls the data service's intake listener on the orchestrator network. The ceiling stays fixed per credential kind.
8. **Delivery runs in the broker process** as a separately scheduled, bounded module that holds the callbacks' signing secrets. Authenticated outbox delivery is not subject to the tool sink rules ([§2.7](#27-result-and-event-deliveries)).
9. **No internal PKI or TLS on single-host Compose.** TLS is required on every connection that crosses a host boundary and on all traffic to providers and upstreams ([§5.2](#52-network-design)). The default Harness route profile is `broker_tunnel` ([§5.11](#511-harness-egress-confinement)).
10. **MCP is Later** ([§6](#6-later-mcp)).

Already adopted elsewhere and relied on: the tool runner is Docker-only with no network by default and no credentials (execution.md); approvals are answered only through an operator surface whose credentials the runtime never holds; secrets are scrubbed before the model sees them and before storage (operations.md §4); declarations are operator-owned and bound to a definition hash (operations.md §5).

### 0.3 Threat model

| # | Adversary | Capability assumed | Defended here |
|---|---|---|---|
| A1 | **Content adversary** (prompt injection) | Controls text the model reads: issues, mail, web pages, repository files, Memory it planted earlier. Cannot run code outside the model's tool calls | Yes. Sink gating, approvals, quoting |
| A2 | **Untrusted runtime** | A bug or compromise in the Harness process or an Extension: arbitrary code in the Harness container, holding the model-provider key and data-service token | Partly, by design: effect credentials and approval consumption sit outside the Harness ([§0.5](#05-what-a-compromised-harness-can-and-cannot-do)) |
| A3 | **Compromised tool runner** | Arbitrary code as the slot's tool uid, including attacker-chosen credentials and URLs inside a command | Yes: no credentials, one route (the broker), per-request authorisation |
| A4 | **Compromised orchestrator credential** | Can submit Triggers and read Outcomes as the routing credential | Yes: ceiling, no approval or deploy authority |
| A5 | **Malicious operator, compromised data platform, host or kernel** | Full control | No. The data platform and the operator surface are the trusted computing base ([§0.5](#05-what-a-compromised-harness-can-and-cannot-do)) |

The orchestrator itself is *inside* the trusted computing base for routing (it decides which agent sees which Trigger and holds routing credentials for all agents) but *outside* it for content and authority: it can cause work at the credential's ceiling and read Outcomes, nothing more ([§4.6](#46-credential-separation-and-the-orchestrators-place)).

### 0.4 New terms

The glossary carries **Sink**, **Broker**, **Destination allowlist**, **Permit** and **Ceiling**; the other terms are used in this document.

| Term | Meaning |
|---|---|
| **Sink** | Any place where data or effects leave the agent's boundary: a broker request, a Result or event delivery |
| **Egress broker** (**broker**) | The data-platform component that is the only network route of the tool runner, holds all effect credentials, injects them, enforces sink rules per request, and hosts the delivery module |
| **Destination entry** | One operator-declared destination identifier for an agent (a git organisation, a Slack channel, a callback path) with the effects that need no approval |
| **Effect request** | A broker request whose class is `external` or `destructive` (not `read`) |
| **Permit** | A short-lived, scoped, server-side record created when a journal `start` consumes an approval. It carries the expected operation digest. The broker allows an effect request that needs approval only against an active permit whose digest matches the request |
| **Canonical operation** | The method, URL and canonical body (or repository, git ref and commit) of the outbound request an approval authorises, derived by the shared contracts function from the stored tool arguments and the declaration ([§3.10](#310-exact-operation-binding)) |
| **Ceiling** | The highest **Trust level** an ingress credential may stamp |

### 0.5 What a compromised Harness can and cannot do

This table is the reason approvals and credentials live outside the Harness. It states what the design guarantees against A2. "Cannot" rows are acceptance tests T1 to T6.

| Capability | Compromised Harness |
|---|---|
| Hold or read an effect credential (git, registry, Slack tokens) | **Cannot.** It holds the model-provider key and its data-service token only |
| Perform an effect on an allowlisted destination within that entry's `auto_effects` | **Can.** That is what the allowlist authorises. Keep entries narrow ([§2.3](#23-the-allowlist-format)) |
| Perform an effect that needs approval without one | **Cannot.** The broker needs a permit; a permit exists only after the data platform consumed an answered approval bound to the call's arguments and its exact outbound operation |
| Widen a permit, or obtain one for a different operation | **Cannot.** Scope comes from the operator's declaration, not from the request; the operation digest must match. The broker builds an HTTP effect request itself from the canonical operation and forwards no caller-supplied header, and checks a git push's repository, ref and commit against it |
| Answer or forge an approval | **Cannot.** Answers need operator credentials it never holds |
| Mislabel what it writes | **Cannot.** The data service stamps everything a Run writes `external` at write; no Harness-supplied value can raise it ([§1.4](#14-run-writes-are-external)) |
| Extension code | Trusted in-process code, outside the guarantees of the other rows ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)); under the default route profile it has no network route except the broker's either |
| Raise a ceiling, set a Result's trust, edit the egress policy or declarations | **Cannot.** Policy is held by the data platform and the operator |
| Reach a host not on the network allowlist | **Cannot**, when the Harness runs with the default route profile `broker_tunnel` ([§5.11](#511-harness-egress-confinement)). With `direct` it can reach any host but still holds no effect credential |
| Exfiltrate the agent's own data | **Can**, to any allowlisted sink within `auto_effects`, to the model provider, and (profile `direct` only) anywhere. This is the residual risk; it is why allowlists are per agent and narrow |
| Spend the model budget | **Can**, up to the provider-side limits and the Run's cost cap (operations.md) |

---

## 1. Provenance model

### 1.1 What is stamped

| Object | Stamp | Section |
|---|---|---|
| **Session** entry | `origin` (kind, source reference, ingress source and credential, work item, run, `trust_at_ingress`, context pointer, Memory read ids): the structure in memory.md MEM-8.1, unchanged | [§1.2](#12-who-stamps-what) |
| Work item | `trust_ingress`, the ceiling of the credential kind that submitted it | [§4.3](#43-intake-stamping) |
| Memory item (Fact, Run note) | `trust`: `external` for everything a Run writes, `operator` only from the operator surface (memory.md MEM-8.1) | [§7](#7-memory-implications) |
| Objective checklist entry | the writer's provenance (memory.md MEM-8.3), unchanged: entries are rendered as labelled data blocks, never as instructions | [§7.7](#77-objective-checklists-and-objective-creation) |
| Broker request | Run, epoch, journal key, destination entry, class, decision and reason, permit, operation digest | [§5.7](#57-the-request-log) |
| Result | No trust field: every Result is `external` by construction | [§4.4](#44-result-trust) |

### 1.2 Who stamps what

The runtime is untrusted (A2), so each field has one authoritative stamper, and it is never the Harness. The Harness supplies no trust value that the platform uses.

| Field | Authority | The Harness's part |
|---|---|---|
| Ingress trust, ceiling, credential, source | Data service at intake, from the authenticated credential | None |
| `origin.kind` for `operator_input`, `schedule`, `import` | Data service, from the Work item row | None |
| `trust_at_ingress` of a `tool_result` | Data service: `external` (a tool result is content a Run produced) | Names the tool |
| `model_output` context pointer (`context_head_seq`) | Reported by the Harness, recorded by the data service for lineage (which Session entries a Memory item was derived from, memory.md) | Reports; **never an input to trust** |
| Trust of everything a Run writes (Memory items, Result) | Data service: `external`, at write ([§1.4](#14-run-writes-are-external)) | None |

Consequence: a lying Harness can misreport the context pointer of an entry, which affects lineage in Memory only. It cannot change any trust, because no trust value is derived from what the Harness reports.

### 1.3 Trust levels

Levels, ordered: `operator > external`. `system` is used only for static text the data service writes (execution.md) and compares as `operator`. A trust value is a stamp set by the data service from the authenticated credential or the operator surface, never computed from content, and a stamp may not exceed the ceiling of the credential that introduced it.

Meaning of each level is as in the glossary's **Trust level** and [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md): `operator` is the people who own the deployment and `external` is everything else (mail, issues, webhooks, fetched pages, repository content, other agents' output by default, and everything a Run itself writes). There is no `user` level in v1: an answer entered through `pukumahi answer` is `operator`.

The level does nothing about tool availability. It feeds two places only: Memory labelling and quoting ([§7](#7-memory-implications)) and the stamp intake gives a Trigger's input parts ([§4.3](#43-intake-stamping)). It never removes a tool and never decides whether a credentialed action asks.

### 1.4 Run writes are external

Everything a Run writes is `external`: Memory items (Facts, Run notes, Objective checklist entries), its Result and the Session entries it produces. The data service sets the stamp when it stores the item, and nothing the Harness sends can raise it. The rule is fixed, not derived: the platform keeps no trust level per Run, and a Memory read, a broker response or an area bind changes no stamp. A Run that read only operator content writes exactly what a Run that read a hostile page writes.

`operator` trust enters only through the operator surface: Memory items an operator adds (`pukumahi memory add`) or creates by promotion ([§7.6](#76-promotion)), and the input parts of an operator-authenticated Trigger, as stamped at intake ([§4.3](#43-intake-stamping)).

What follows:

- Labelling and quoting depend on the stored item's trust alone ([§7](#7-memory-implications)).
- A Run may `forget` or supersede only `external` items ([§7.5](#75-forget-restrictions)).
- Nothing about tool availability or approval changes: every credentialed action not in `auto_effects` asks, whatever the Run has read ([§2.5](#25-the-decision-table)). The approval view shows why it asks (the reason code) and the canonical operation, not what the Run has seen ([§3.4](#34-argument-display-from-stored-entries)).

### 1.5 How the model sees provenance

- External content is placed in delimited **data blocks** ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). The block delimiter carries a per-Run random nonce stated in the situation block (the latest message, which already changes every call), not in the stable system prompt, so prompt caching of the prefix is unaffected. Delimiters reduce but do not eliminate injection; this is stated, not claimed away **[INFERENCE: effect size is an eval question]**.
- The situation block states the one-line consequence ("every credentialed effect that is not in the destination's `auto_effects` will ask an operator").
- Memory items carry their trust label; external-derived items are quoted ([§7.2](#72-rendering)).

### 1.6 Invariants

| # | Invariant | Enforced by |
|---|---|---|
| T-I1 | No trust stamp or ceiling used in a decision comes from a Harness-supplied field | Data service sets every stamp; contract tests |
| T-I2 | Everything a Run writes is stamped `external` | Set by the data service at write; no Run-scoped input carries a higher value |
| T-I3 | Trust never changes which tools a Run may call | Tool list fixed at Run start |
| T-I4 | The Harness and tool runner hold no effect credential | Secret inventory ([§5.5](#55-credential-store-and-injection)), tests T1 to T3 |
| T-I5 | A credentialed effect that needs approval is forwarded only against an active permit whose operation digest equals the digest of the request actually sent | Broker ([§5.6](#56-request-lifecycle), [§3.10](#310-exact-operation-binding)) |
| T-I6 | No stamp exceeds the ceiling of the credential that introduced the content | Computed in the data service at intake |

---

## 2. Sink gating

### 2.1 What is a sink

| # | Sink | Who sends | Passes through |
|---|---|---|---|
| S1 | Network requests of class-R processes (`git`, `pip`, `npm`, `curl` in the runner) | Tool runner slot | Broker, decision table ([§2.5](#25-the-decision-table)) |
| S2 | Harness-side tool effects (Extension tools that call out, Slack or mail send tools) | Harness | Broker (the Harness has no other effect route), decision table |
| S3 | **Result and event deliveries** (callbacks to the orchestrator: Results, events including `human_request.opened`) | Delivery module (broker process); the Harness sends none itself | Outbox-row authorisation ([§2.7](#27-result-and-event-deliveries)) |

The model provider and the data service are not sinks in this sense: prompts go to the provider by design, and the data service is the platform. Their routes are fixed by [§5.11](#511-harness-egress-confinement).

**Not sinks, and stricter than any sink rule:** creating an Objective, promoting a Memory item and installing a skill bind the agent's future behaviour rather than move data out. A Run-created Objective is `proposed` and needs an operator's approval (`pukumahi approve`) of the tool call that proposes it, bound to its content by `args_hash`, for every Run (memory.md MEM-8.3); installing a skill is likewise an approval of the installing tool call (M8), bound to its arguments by `args_hash`; neither is an egress tool, so neither has a canonical operation ([§3.10](#310-exact-operation-binding)), and neither offers "always allow" ([§3.9](#39-allow-once-and-always-allow)). Promoting a Memory item is an operator action in the `pukumahi memory review` queue, not a Human request; this document adds no weaker rule.

### 2.2 Two layers: reachable hosts and destination entries

- **Layer 1, network (hard wall).** The operator lists the **hosts** the broker may reach for an agent (`github.com`, `registry.npmjs.org`, the orchestrator, `slack.com`, a private registry). A request to any other host is refused outright. There is no approval path, because widening it is a deployment change, not a Run's decision. Layer 1 applies to deliveries as well.
- **Layer 2, destinations (the allowlist).** Inside a reachable host, the operator lists **destination entries**: identifiers such as a git organisation prefix, a callback path, a Slack channel. Each entry says what may be read and which effects need no approval (`auto_effects`).

An effect to an identifier that matches no entry (a different organisation on a reachable host, another Slack channel) is "sending elsewhere". It is never covered by `auto_effects`. For a host the operator has marked `off_list_effects: ask` it needs approval, for every Run; otherwise it is refused (default `refuse`, fail closed).

### 2.3 The allowlist format

Operator-owned file `egress.yaml`, loaded into the data platform by `pukumahi deploy` with an audit row, like `grants.yaml` and `tool-declarations.yaml`. Deploy writes each agent's slice of it (the hosts, credential records without secret values and destination entries that agent uses) as a new **egress config version** in the agent's own database and makes it that agent's current version ([§3.9](#39-allow-once-and-always-allow)); the data service and, through it, the broker read the current version from there. The Harness, the runner and `agent.yaml` can neither read secrets from it nor write it. The hash of each host record and destination entry, **excluding its `auto_effects` list**, is part of every approval's effect identity ([§3.3](#33-account-and-deployment-identity)): the list decides whether an effect asks, not what the effect is, so adding to it never invalidates an approval already given. Every destination starts with `auto_effects: []`; an operator, or an `admin` approver choosing "always allow" ([§3.9](#39-allow-once-and-always-allow)), adds to it. Indicative shape:

```yaml
version: 1

credentials:                         # records only; secret values are mounted in the broker container
  gh-factory:
    kind: github_app                 # github_app | static_token | basic
    secrets: { private_key: pukumahi_gh_app_key }   # Docker secret names, never values
    app_id: 123456
    installation_id: 7890123
    account: { kind: github_org, id: 9988776, login: acme }   # the immutable id is what approvals bind (§3.3)
    verify: whoami                   # how the broker establishes the account at load and rotation
  slack-bot:
    kind: static_token
    secrets: { token: pukumahi_slack_bot_token }
    account: { kind: slack_team, id: T0123ABCD }
    verify: auth.test

hosts:                               # layer 1
  github:
    upstream: https://github.com
    adapter: git-smart-http          # also serves REST through a second host entry
    credential: gh-factory
    mode: reverse                    # reverse | tunnel (tunnel: no credential, no inspection, read-only hosts only, §5.12)
    off_list_effects: refuse         # refuse | ask
  github-api:
    upstream: https://api.github.com
    adapter: http
    credential: gh-factory
    mode: reverse
    redirect_hosts: [objects.githubusercontent.com]   # redirects followed to these hosts only, without credentials (§5.4)
    static_headers: { User-Agent: "acme-pukumahi-factory" } # literal, non-secret; joins the closed header set for reads and effects (§3.10, §5.4)
    classify:                        # request class; default: GET/HEAD read, POST/PUT/PATCH external, DELETE destructive
      - { method: PUT, path: "^/repos/[^/]+/[^/]+/pulls/\\d+/merge$", class: destructive }
  npmjs:
    upstream: https://registry.npmjs.org
    adapter: npm-registry
    credential: null
    mode: reverse
    methods: [GET, HEAD]             # read-only host: any other method is refused
  pypi:
    upstream: https://pypi.org
    adapter: pypi-simple             # rewrites file links, GET only (§5.4)
    files_upstream: https://files.pythonhosted.org
    credential: null
    mode: reverse
  orchestrator:
    upstream: https://n8n.example.internal
    adapter: http
    credential: n8n-callback
    mode: reverse
  slack:
    upstream: https://slack.com/api
    adapter: http-json
    credential: slack-bot
    mode: reverse

# the entries below show a steady state, after operators chose "always allow" for the routine effects;
# a new destination starts with auto_effects: [] and every credentialed effect asks, for every Run
agents:
  coder:
    base: "sha256:9f2c…"             # written by pukumahi egress export: the content hash of the version this slice was exported from (§3.9)
    destinations:                    # layer 2
      - id: acme-repos
        host: github
        match: { path_prefix: "/acme/" }          # repositories acme/*
        read: true
        auto_effects:                # the only effects that need no approval
          - { verb: git.push, refs: ["refs/heads/agent/*"] }   # no ref deletion by schema; history rewrite within the pattern is a stated residual (§2.4)
      - id: acme-pr-comments
        host: github-api
        match: { path_prefix: "/repos/acme/" }
        read: true
        read_paths: ["^/repos/acme/[^/]+/(issues|pulls)(/\\d+)?$"]   # GET/HEAD only; required on http and http-json hosts
        auto_effects:
          - { verb: http.post, path: "^/repos/acme/[^/]+/(issues|pulls)/\\d+/comments$" }
      - id: factory-callback
        host: orchestrator
        match: { path_prefix: "/webhook/factory-coder/" }
        role: outcome_callback       # a registered callback's URL must fall under such an entry (§2.7); the role authorises the delivery, not a Run's own tool call
      - id: factory-slack
        host: slack
        match: { json_field: { pointer: "/channel", values: ["C0FACTORY1"] } }
        auto_effects: [ { verb: http.post, path: "^/chat\\.postMessage$" } ]
      - id: registries
        host: npmjs
        read: true
```

Schema rules, enforced when `pukumahi deploy` loads the file (reject, not warn):

- `auto_effects` is empty unless the operator lists effects in it or an `admin` approver chooses "always allow" ([§3.9](#39-allow-once-and-always-allow)). It lists effects of class `external` only: a destructive verb (`git.push_delete`, `http.delete`, anything matched by a `classify` rule as destructive) is rejected by the schema in a hand-written entry, and "always allow" never adds one. A destructive effect always asks ([§2.5](#25-the-decision-table)).
- `match` kinds are `path_prefix` (anchored; the broker normalises the path, rejects `..`, encoded slashes and duplicate slashes before matching), `json_field` (a JSON Pointer into a request body of at most 1 MiB with an allowed value list), and `host` (the whole host is one destination; stated as coarse in the entry's audit view). A host reached through a protocol the broker has no adapter for can only be matched at `host` granularity ([§5.4](#54-protocol-adapters)).
- Every `credential` must name a record whose `account` the broker can verify; an unverifiable record is accepted only with `verify: none`, which makes all its approvals single-use and marks them "account unverified" ([§3.3](#33-account-and-deployment-identity)).
- `off_list_effects: ask` is allowed only on hosts whose adapter can *name* the effect's destination (git, http, http-json). Elsewhere it is rejected.
- `mode: tunnel` is allowed only on hosts the operator marks `read_only_host: true` and only without a credential ([§5.12](#512-slot-egress-configuration)).
- `read: true` on a destination of an `http` or `http-json` host requires `read_paths`: a list of anchored path patterns, normalised like `match`, for `GET` and `HEAD` only. An entry without it is rejected. Git and registry adapters define their reads themselves.
- `static_headers` on a host record are literal, non-secret values. The names `Authorization`, `Cookie`, `Proxy-Authorization`, `Host`, `Content-Length` and any method-override header (`X-HTTP-Method-Override`, `X-HTTP-Method`, `X-Method-Override`) are rejected.
- A `role: outcome_callback` destination must exist for every callback registered for the agent ([§2.7](#27-result-and-event-deliveries)).

### 2.4 Effect classes and the egress flag

[Effect classes](../../GLOSSARY.md) (read, workspace, memory, external, destructive) model integrity. They omit whether arguments or data leave the host. In this design:

- Every broker request has `egress = true` by construction; the class says what it does *there*.
- Every tool declaration carries `egress` ([operations.md §5.2](operations.md)). A tool with `egress: true` is journalled even when its class is `read` (execution.md), and its destination is evaluated at the sink.
- The broker assigns the request class from the host's adapter and `classify` rules, **not** from the caller:

| Adapter | Read | External | Destructive |
|---|---|---|---|
| `git-smart-http` | `info/refs?service=git-upload-pack`, `git-upload-pack` POST | `git-receive-pack` whose commands create or update refs | `git-receive-pack` with any command that deletes a ref (new id all zeros). Any command list with `push-cert`, or any shape the broker does not recognise, is refused as unsupported ([§5.4](#54-protocol-adapters)) |
| `http`, `http-json` | `GET`, `HEAD` (built by the caller) on a `read_paths` match | `POST`, `PUT`, `PATCH` (built by the broker) | `DELETE` (built by the broker), plus operator `classify` rules |
| `npm-registry`, `pypi-simple` | `GET`, `HEAD` | not allowed (methods are filtered) | not allowed |

**The broker builds every HTTP effect request itself.** For `http` and `http-json` the class, the `classify` rules and the `auto_effects` match are evaluated on the canonical operation ([§3.10](#310-exact-operation-binding)), because the caller sends only a tool name and its arguments and the broker constructs the method, URL, body and headers. The `/http/<host-id>/` reverse endpoint therefore serves `GET` and `HEAD` only; a caller-built `POST`, `PUT`, `PATCH` or `DELETE` there is refused `unsupported_request_shape`.

**Reads on `http` and `http-json` hosts are constrained, not built.** A read is a caller-built `GET` or `HEAD`, the one request on these hosts the broker does not construct. So the path must match the destination's `read_paths` (otherwise `read_destination_not_allowed`, and no credential is touched); the credential is injected only on a listed read path; and only a closed read header set is forwarded: `Accept`, `If-None-Match`, `If-Modified-Since`, `Range`, the injected `Authorization` and the host's `static_headers`. Every other caller header, method-override headers included, is dropped, and so is any request body: a `GET` or `HEAD` reaches the upstream without one. An upstream that mutates on `GET` is a residual on the paths an operator lists: list only paths whose upstream behaviour is read-only (a Slack Web API method that accepts `GET` is not read-only because it can be called with `GET`).

**Git push preliminaries.** A push starts with `info/refs?service=git-receive-pack`, and a body larger than git's `http.postBuffer` is preceded by a probe `POST` to `git-receive-pack` whose body is a flush packet only ([INFERENCE: from git's `remote-curl.c`; test T8](#10-acceptance-tests)). Neither carries a ref update. The discovery request is allowed only while a live permit for the same repository exists or the destination's `auto_effects` has a `git.push` entry; it does not spend the permit. The flush-only probe is answered by the broker without forwarding it upstream, under the same check, and does not spend the permit. Anything else on `git-receive-pack` is the push itself.

**The broker cannot tell a fast-forward from a forced update.** It sees ref names and object ids in the command list, not commit ancestry, and the client decides whether to force. So the controls on git push are: the ref pattern in `auto_effects` or in the permit, no automatic ref deletion, and the repository host's own rules, which must be on for the namespaces the agent can write (protected branches or rulesets, and rejection of non-fast-forward updates; [§5.4](#54-protocol-adapters)). History rewriting inside an allowed pattern such as `refs/heads/agent/*` is a stated residual, acceptable only because that namespace is the agent's own.

### 2.5 The decision table

Inputs for a request `R`: class `c` (read, external, destructive); destination match (`on_list(E)`, `off_list` on a reachable host, `host_unreachable`); whether `R` is covered by `E.auto_effects`; the operator's **static policy** for the tool or class (`tools.approval` in `agent.yaml`). What the Run has read is not an input: it does not decide whether to ask.

The table applies to **tool traffic**: requests made on behalf of a Run by a runner slot or by the Harness. Authenticated outbox deliveries are outside it ([§2.7](#27-result-and-event-deliveries)).

Rules, first match wins. The same function runs in the Harness (to park early and give the model a useful error) and in the data platform (authoritative), from one shared module in the contracts package with golden tests.

| # | Condition | Decision | Reason code |
|---|---|---|---|
| 1 | Host not in the agent's `hosts` | **Refuse** | `host_not_allowed` |
| 2 | `c = read`, destination `on_list(E)` with `read: true` and, on `http` and `http-json` hosts, a path matching `E.read_paths` | **Pass** (logged) | |
| 3 | `c = read`, destination `off_list`, `on_list(E)` with `read: false`, or (`http`, `http-json`) a path outside `E.read_paths` | **Refuse** | `read_destination_not_allowed` |
| 4 | `c = external`, `on_list(E)`, covered by `E.auto_effects` (empty by default) | **Pass.** If static policy says ask: approval | `static_policy` |
| 5 | `c = external`, `on_list(E)`, not covered | **Approval** for every Run: allow once, or always allow when the effect falls inside a routine shape ([§3.9](#39-allow-once-and-always-allow)); allow once only otherwise | `effect_uncovered` inside a routine shape; `effect_unshaped` for any other |
| 6 | `c = destructive`, `on_list(E)` | **Approval**, for every Run. Allow once only: a destructive effect is never always-allowed | `destructive` |
| 7 | `c` is external or destructive, `off_list`, host `off_list_effects: ask` | **Approval**, for every Run (allow once only: there is no entry to add the effect to) | `destination_off_list` |
| 8 | `c` is external or destructive, `off_list`, host `off_list_effects: refuse` | **Refuse** | `destination_off_list_refused` |

"Static policy" is the existing `tools.approval` setting by Effect class and tool. It can only add an ask; it never lets a credentialed action pass, because rules 5 to 7 already ask for everything not in `auto_effects`. The **shipped default** for the static layer is `external: never`, since the sink rule is what asks for credentialed actions; a destructive effect asks by rule 6 whatever the static layer says ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)).

An approval answer is not the end of the decision: the approved effect is forwarded only if its exact operation matches the one approved ([§3.10](#310-exact-operation-binding)). An effect that has no canonical operation has no approval path: a caller-built HTTP effect and raw tunnel traffic are refused, and a `git push` typed into a shell passes only if `auto_effects` covers it.

**Default and approvals.** Rule 4 passes only what the operator listed in `auto_effects`, and the default is the empty list, so on a new destination every credentialed effect falls to rule 5 and asks, whether or not the Run has seen external content. For each approval the approver chooses "allow once" (the intended default); an `admin` approver is also offered "always allow" when the ask is inside a routine shape, which makes the effect shape pass from then on as an audited egress-config change ([§3.9](#39-allow-once-and-always-allow)). A destructive effect is never offered it. An operator who wants every credentialed effect to keep asking simply never chooses "always allow".

**Routine shapes.** A routine shape is what a declared effect tool's `effects:` template ([§3.6](#36-permits)) yields when generalised only as far as its own constraint patterns allow ([§3.9](#39-allow-once-and-always-allow)): for example `git.push` to `refs/heads/agent/*` from a `git_push` whose `branch` pattern is `^agent/`. An ask inside a routine shape has reason `effect_uncovered`; choosing "always allow" removes it, so it counts as avoidable. An ask inside none (the declaration gives no pattern to generalise from, so the only candidate would be the one approved call; or no declaration describes the effect) has reason `effect_unshaped`, offers allow once only and counts as mandatory ([§8.1](#81-the-metric)).

**Steady state of a typical factory agent, once operators have chosen "always allow" for the routine effects.** Passes without approval: clone and fetch from the organisation, install dependencies, push branches matching `agent/*`, comment on PRs, post to the factory channel. Asks: a comment on a repository outside the organisation, a merge, a branch delete, a message to a new channel or recipient. Refused: a push to another ref pattern, because the declared `git_push` accepts only its branch pattern and a `git push` typed into a shell cannot obtain a permit ([§3.6](#36-permits)). Reads pass from the first day (rule 2) and the report to the orchestrator is a delivery (§2.7); the credentialed tool effects ask until someone chooses.

### 2.6 Static policy and undeclared tools

- Undeclared tools are always withheld from the model (operations.md §5.7): an undeclared tool has no derivable canonical operation ([§3.10](#310-exact-operation-binding)), so it cannot be approved and creates no approvals. There is no setting that offers one to the model.
- Approval volume is bounded by the parked-Run cap (`max_parked_runs`, execution.md §6.5): every open approval belongs to a parked Run.

### 2.7 Result and event deliveries

Results and events (including `human_request.opened`) are the only deliveries ([orchestration-and-operators.md §4](orchestration-and-operators.md#4-delivery-protocol)). They are sent from the outbox by the **delivery module**: a separately scheduled, bounded module in the broker process ([data-platform.md](data-platform.md), the broker process). It claims outbox rows through the data service's internal API (the broker's `internal` credential), holds the callbacks' signing secrets (message-authentication keys, not effect credentials) and has no Harness code, no model and no database credentials. The module has its own concurrency bound and timeouts, so a slow receiver cannot starve the broker's request path. The Harness sends no delivery itself and an Extension cannot add one.

**Authenticated outbox delivery is not subject to the tool sink rules.** The module authorises each send against its outbox row (callback, destination entry, payload hash) as the data service holds it, never against a caller's say-so, and does not evaluate the decision table of [§2.5](#25-the-decision-table). Layer 1 still applies: the destination host must be on the agent's `hosts`. Tool traffic is different: a Run's own request to the same callback URL carries a Run identity, not an outbox row, and follows the ordinary rules 1 to 8 (with empty `auto_effects` it asks).

- **The callback destination is fixed by the operator.** A Trigger may name `callback: {id}` and never supplies a URL; the id must name a callback registered in `grants.yaml` ([orchestration-and-operators.md §4.1](orchestration-and-operators.md#41-callbacks)), and `pukumahi deploy` requires each callback's URL to fall under a destination entry of the same agent with `role: outcome_callback`, so the delivery is authorised by that entry. This removes the Trigger-supplied-callback exfiltration route and gives the orchestrator contract one terminal callback per accepted Trigger ([orchestration-and-operators.md §3, §4](orchestration-and-operators.md#3-result)). The module signs with the callback's signing secret; a header credential the receiver requires is a broker credential record bound to that destination entry and injected by the broker.
- **Result and event deliveries are always sent.** A factory Run that touched a repository still delivers its Result without a human.
- **People are notified by the orchestrator, not by the platform.** It learns of a Result from its delivery and of a Human request from the `human_request.opened` event ([§4.2](#42-credentials-roles-and-ceilings)). The event is built from the stored request, never from Harness-supplied prose ([§3.4](#34-argument-display-from-stored-entries)). No destination comes from content: the callback is a registered one, and the model cannot add one.

---

## 3. Approvals and their binding

### 3.1 Where each part lives

| Function | Component | Why there |
|---|---|---|
| Decide early that a call needs approval, park, give the model a useful error | Harness policy (the shared sink function) | UX and cost only; it is **advisory** |
| Derive the canonical operation and its digest | The shared contracts module (a pure function), called by the data service when it creates the Human request and by the broker at send ([§3.10](#310-exact-operation-binding)) | One derivation with two call sites kept in step by golden tests; creating a Human request needs no broker call |
| Create the Human request, hold it, take the operator's answer, consume it once, issue the permit | Data service (execution.md) | Operator-surface credentials and the Run's epoch fence live here |
| **Enforce**: forward a credentialed effect only against an active permit whose digest matches the request | **Broker** | It is the only holder of effect credentials and the only network route |

If the Harness skips the question, the effect is refused at the broker with `approval_required` and recorded. If the Harness asks but the request differs from what was approved, the digest does not match and the broker refuses it. The enforcement point is not the component the approval was built to distrust.

### 3.2 What an approval binds

One record. Fields are set by the data service from stored data, never from the Harness's request body.

```
approval(
  id, human_request_id, run_id, work_item_id, tool_use_entry_id, journal_key,
  approver:  { principal_id, role },                                          -- the person who answered; never a service credential
  decision: allow_once|always_allow|deny, answered_at, state: open|answered|consumed|denied|expired|cancelled|invalidated,

  tool:      { kind: runner_command|harness, name, definition_hash },
  args_hash: sha256(JCS(tool identity, definition_hash, scrubbed_arguments)),   -- operations.md §4.5
  operation: { canonical, digest },                                             -- the exact outbound operation, §3.10
  files:     [ { arg, sha256, size, blob_ref } ],                               -- immutable snapshots, §3.5
  scope:     [ { destination_id, verbs, constraints } ],                        -- from the declaration, §3.6
  credential:{ credential_id, version, account_id },                            -- the identity it acts as
  effect_identity_hash,                                                         -- §3.3
  deployment_id,                                                                -- audit; see §3.3
  consumed_by_journal_key, consumed_at )
```

| Bound element | Binding |
|---|---|
| Operator identity | `approver.principal_id` (a person) and the role that granted the right. An approval always names a person: a service credential can never approve, and the orchestrator's routing credential has no operator rights at all ([§4.6](#46-credential-separation-and-the-orchestrators-place)) |
| Immutable deployment identity | `effect_identity_hash` ([§3.3](#33-account-and-deployment-identity)) |
| Immutable account identity | `credential.account_id`, verified by the broker ([§3.3](#33-account-and-deployment-identity)) |
| Tool identity | `tool.*`, including the definition hash (operations.md §5) |
| Argument hash | `args_hash` over the exact scrubbed arguments stored in the Session entry, computed once and reused for display, journal, approval and execution (operations.md §4.5) |
| Exact outbound operation | `operation.digest`, derived by the shared `canonical_operation` function from those stored arguments and the declaration ([§3.10](#310-exact-operation-binding)) |
| Immutable snapshots of referenced files | `files[]` ([§3.5](#35-referenced-files-snapshots-or-rejection)) |
| Ask again when identities cannot be established | [§3.3](#33-account-and-deployment-identity) |

An approval is **single-use** and consumed in the same statement as the journal `start` that carries it (execution.md). Free text in an answer never raises trust (execution.md).

The record above is the approval of an egress tool call. An approval of a tool call that is not an egress tool (installing a skill, proposing an Objective) binds the tool identity and `args_hash` of its arguments; it has no `operation`, `scope`, `credential` or `files`, because nothing leaves the platform, and it offers allow once and deny only: `always_allow` is never offered.

### 3.3 Account and deployment identity

**Account identity.** A credential record in `egress.yaml` declares the immutable identifier of the account it acts as (GitHub organisation or installation numeric id, Slack team id, registry account id), not a name. The broker establishes it by calling the destination's identity endpoint with the credential (`verify: whoami`, for example `GET /app/installations/{id}` and the installation's `account.id` for a GitHub App, or `auth.test` for Slack) at load, at rotation, and at each permit use when the cached verification is older than `verify_ttl` (proposal 15 minutes). The approval stores `account_id`. A rotation that keeps the account keeps approvals valid; a credential that now resolves to another account invalidates every approval bound to the old one.

**Deployment identity.** `pukumahi deploy` records a `deployment_id` (a content hash of the deployed descriptor: Harness, runner and broker image digests, `agent.yaml`, `egress.yaml`, declarations). Binding every approval to the whole `deployment_id` would invalidate every parked approval at every routine deploy. The approval therefore binds the **`effect_identity_hash`**, the hash of exactly the parts that determine what the effect is and does:

```
effect_identity_hash = sha256(JCS({
  tool_definition_hash, runner_image_digest (for runner_command tools),
  egress_entry_hash (the destination entry without its `auto_effects` list, and its host record),
  credential_ref { credential_id, account_id },
  declaration_hash }))
```

`deployment_id` is stored for audit. On resume, the data service recomputes `effect_identity_hash` from the **current** operator-controlled records; a mismatch invalidates the approval (execution.md: tool result "approval invalidated: policy or deployment changed", a new request may be created). A change to a destination's `auto_effects` alone, for example by "always allow" ([§3.9](#39-allow-once-and-always-allow)), is not a mismatch.

**Cannot be established → ask again.** If the account cannot be verified (the destination's identity endpoint is down, or the record has `verify: none`), the broker refuses to use the approval and the approval is `invalidated` with reason `identity_unverified`; with `verify: none` the platform instead treats every approval for that credential as single-use at the exact `args_hash` and renders "account unverified" to the approver. Nothing is cached across an unverifiable gap.

### 3.4 Argument display from stored entries

The operator surface renders a request **only from the stored Session `tool_use` entry** fetched by the data service, the scrubbed argument object, and these server-derived facts:

- why approval is needed (the reason code);
- the destination entry, host, class and credential account display name;
- **the canonical operation** ([§3.10](#310-exact-operation-binding)): method, URL and canonical body for an HTTP effect; repository, ref and commit for a git push. This is what the permit will authorise;
- snapshot content for `files[]`, fetched by blob hash and rendered as untrusted data.

Text supplied by the model or Harness (a "justification", a summary) may be shown, clearly marked as agent-written and untrusted, but it is never part of the hash and never the only thing displayed. The `human_request.opened` event is built from the same stored data ([§2.7](#27-result-and-event-deliveries)).

### 3.5 Referenced files: snapshots or rejection

"No check-then-use race" is met by letting an approved tool read only the **approved bytes**, not a path the model can change:

- A declared tool lists `file_args` (arguments that name workspace files). For each, at park time the Harness reads the file through the runner (`fs.read`), the data service stores it as a content-addressed blob, and `files[]` records `{arg, sha256, size}`. The blob is pinned by the approval until the approval is resolved.
- At execution the tool receives the **content**, inline in the argument or on standard input, not the path. The argument object hashed for the approval is the one with the content digest in place of the path.
- A runner-command tool whose file dependency cannot be delivered inline or on stdin is **rejected at declaration time** by `pukumahi deploy` ("unsupported mutable dependency"). Git is the principal exception and is safe: a commit, tree or blob is addressed by its id, so an argument `commit: <40-hex>` is immutable by construction. The `git_push` effect tool takes explicit `repository`, `commit` and `branch` arguments, and the permit constrains the push to exactly that update and to the objects reachable from its new id ([§3.6](#36-permits)). It also takes a `cwd` argument naming the clone the push runs in, limited to a path under an area or the scratch area: `cwd` is inside `args_hash` (a different clone is a different approval) and outside the canonical operation, because it selects where the commit is found, not what is sent.
- Directory arguments and glob arguments are not accepted.

### 3.6 Permits

A **permit** exists only between the journal `start` that consumed an approval and the call's completion.

```
effect_permits(permit_id, run_id, work_item_id, epoch, journal_key, approval_id,
               tool_identity_hash, scope jsonb,   -- [{destination_id, verbs, constraints}]
               operation_digest,                  -- expected digest of the canonical operation, §3.10
               uses_max, uses_done, state active|spent|expired|revoked, not_after)
```

- **Created** by the data service inside the journal-start transaction (so it is fenced by the Run's epoch: a Harness whose Run was made terminal and ownerless, by an erasure hold or otherwise, cannot start the call, execution.md).
- **Scope** comes from the operator's tool declaration `effects:` (below), instantiated with the approved arguments, never from the request. Example: `git_push(repository, branch, commit)` yields `[{destination_id: acme-repos, verbs: [git.push], constraints: {repository: "https://github.com/acme/shop", updates: [{ref: "refs/heads/agent/x", new_id: "<commit>"}]}}]`.
- **Constraints and digest** are checked by the broker against the actual request. For `git-receive-pack` the broker takes the repository from the request path and parses the command list at the front of the POST body (documented as `old-id new-id name`, flush-terminated, then `PACK`, [gitprotocol-http](https://git-scm.com/docs/gitprotocol-http)), recomputes the canonical operation `{destination, repository, verb, updates}` from them, checks the pack against the new ids (next bullet), authorises it, and then forwards the pack. An update to another ref, a different new id or a different repository is refused. For an HTTP effect the broker computes the canonical operation from the tool arguments it received, with the shared function, and builds the request from it ([§3.10](#310-exact-operation-binding)). A digest that differs from `operation_digest` is refused `operation_mismatch`; a refused request does not spend the permit.
- **The approval covers the pack's objects, not only the command list.** Equal command lists say which ref moves to which id; they do not say what else the pack carries, and a valid pack can hold an unrelated object (a sensitive blob) next to the approved commit's own. For every push, approval-backed or covered by `auto_effects`, the git adapter therefore spools the request body to a scratch file on the broker (bounded by the largest `receive-pack` body, [§5.9](#59-rate-limits-and-quotas); memory stays bounded), indexes the received pack, and refuses the push `pack_object_not_approved` unless **every object in the pack is reachable from the new ids of the command list**, following a commit to its parents and tree, a tree to its entries and a tag to its target through objects that are in the pack. A link to an object that is not in the pack (an existing parent, tree or blob) is not followed and need not be present, and a thin-pack delta base outside the pack is not part of the approved set. The approval therefore covers exactly the object set derived from the approved new ids. The check runs before `authorize`, so a refused pack forwards nothing and spends no permit; an accepted pack is forwarded from the spool byte for byte. [INFERENCE: a delta whose base is outside the pack is resolved the way `git index-pack --fix-thin` completes a thin pack, from the upstream repository through the broker's read path; test T8](#10-acceptance-tests)
- **Validity** `not_after = the call's exec deadline + 60 s`; `uses_max` defaults to 1 effect request (git push discovery and the flush-only probe do not use it, [§2.4](#24-effect-classes-and-the-egress-flag)); the permit is `spent` at the first use and `revoked` when the Run's epoch changes.
- **Revoked at fencing**: the broker's per-request authorisation checks the epoch in the same transaction as the use ([§5.6](#56-request-lifecycle)).
- **After a restore** (fleet restore or per-agent import) no permit is active and every open or answered approval is invalidated. Items are `blocked(restore_review)` in any case; operators approve again. No record of consumed approvals is kept across a restore.

Declaration additions (extending operations.md §5.2):

```yaml
tools:
  - name: git_push
    kind: runner_command             # runs argv in the Run's slot; the broker is the only route
    cwd: "{cwd}"                     # working directory of the process: a clone in an area or in scratch
    argv: ["git", "push", "{repository}", "{commit}:refs/heads/{branch}"]   # explicit URL, never a named remote
    args:
      repository: { type: string, pattern: "^https://github\\.com/acme/[A-Za-z0-9._-]+(\\.git)?$" }   # an allowlisted repository URL
      commit: { type: string, pattern: "^[0-9a-f]{40}$" }
      branch: { type: string, pattern: "^agent/[A-Za-z0-9._/-]+$" }
      cwd: { type: path, roots: ["/areas", "/scratch"] }   # normalised absolute path under one of the roots; ".." is rejected
    effect_class: external
    egress: true
    effects:                         # what the permit authorises
      - { destination: acme-repos, verb: git.push, constraints: { repository: "{repository}", ref: "refs/heads/{branch}", new_id: "{commit}" } }
    idempotency: natural             # §5.8
    credential: gh-factory           # which record the broker uses
    file_args: []
    declared_by: alice

  - name: slack_post
    kind: harness                    # Harness-side tool; the request goes through the broker
    args:
      channel: { type: string, pattern: "^C[A-Z0-9]+$" }
      text: { type: string, max_length: 3000 }
    effect_class: external
    egress: true
    effects:
      - { destination: factory-slack, verb: http.post, path: "^/chat\\.postMessage$" }
    operation:                       # how the canonical operation is templated from the arguments (http, http-json); the broker sends exactly this
      method: POST
      path: /chat.postMessage
      body: { channel: "{channel}", text: "{text}" }
    idempotency: none
    credential: slack-bot
```

Runner-command tools make a git push approvable; an HTTP effect is a Harness-side tool whose request the broker builds ([§3.10](#310-exact-operation-binding)). **A bare `bash` call cannot obtain a permit**: `git push` typed into `bash` reaches the broker without one, and is refused (`approval_required`) unless the push falls inside `auto_effects`.

### 3.7 Who may approve

Who may answer an approval is decided by [orchestration-and-operators.md §8](orchestration-and-operators.md#8-operators-and-service-credentials): an individual operator principal holding the `approver` role (or `admin`), answering through `pukumahi approve`; the viewer is read-only. Choosing "always allow" needs `admin` ([§3.9](#39-allow-once-and-always-allow)). A service credential never approves, and no approval can exist without a person. The data service checks authority at the decision; the Harness never sees the rules. This design needs only `principal_id` and the role, and records them in the approval ([§3.2](#32-what-an-approval-binds)).

### 3.8 When the broker refuses an effect

| Refusal | Returned to the caller | Harness behaviour |
|---|---|---|
| `approval_required`, `effect_uncovered`, `effect_unshaped`, `destination_off_list` | 403 with the reason; body names the declared effect tool if one covers the destination | The tool result is an error with that text. The Harness does **not** auto-create a Human request from a broker refusal, because a runner command has no approvable argument object. The model may call the effect tool, which parks |
| `operation_mismatch` | 403 | Error result; the request differed from the approved operation. Counted; it indicates a bug or a compromised caller |
| `pack_object_not_approved` | 403 | Error result; the pack carried an object not reachable from the approved new ids ([§3.6](#36-permits)). Nothing was forwarded and no permit was spent. Counted; it indicates a bug or a compromised caller |
| `host_not_allowed`, `read_destination_not_allowed` | 403 | Error result. Counted; a burst raises `pukumahi_broker_refused_total` alerts, which are the injection-attempt signal |
| `stale_epoch` | 409 | execution.md: sweep, stop the Run. A Run cancelled by an erasure hold gets this too: the hold made it terminal and ownerless, and its terminal reason is `erased` |

A refusal that the Harness's own policy should have predicted (a Harness-side tool call that went to the broker without a permit it should have requested) increments `pukumahi_policy_divergence_total` and alerts: it indicates a bug or a compromised Harness.

### 3.9 Allow once and always allow

An approval request for an effect on a destination entry offers the approver allow once and deny. An approver holding the `admin` role is also offered always allow, and only when the ask has reason `effect_uncovered` ([§2.5](#25-the-decision-table)).

| Answer | Effect |
|---|---|
| **Allow once** (the intended default) | The approval is consumed by the one journal `start` it is bound to, which creates one permit ([§3.6](#36-permits)). Nothing about the destination's configuration changes |
| **Always allow** (`always_allow`) | In one transaction in the agent's database, the data service records the answer, writes a new egress config version for that agent (the effect shape appended to the destination entry's `auto_effects`) and makes it the current version. The approved call proceeds under its own permit as for allow once. From the next request the effect passes under rule 4 ([§2.5](#25-the-decision-table)) for every Run. Never offered for `destructive`, `effect_unshaped`, `destination_off_list` or `static_policy` asks, for credentials with `verify: none`, or for approvals that are not egress effects (installing a skill, proposing an Objective) |

Rules.

- **What is added** is the effect *shape*: destination plus operation class, not the digest of the approved call. It is shown to the approver before they confirm: the declared effect of the tool (the `effects:` template of its declaration, [§3.6](#36-permits)) instantiated with the approved call's destination and verb and generalised only as far as the declaration's own constraint patterns allow (a `git_push` whose `branch` pattern is `^agent/…` yields `refs/heads/agent/*`). It is never wider than the declaration. A declaration whose patterns give nothing to generalise has no routine shape: its ask has reason `effect_unshaped` and offers allow once only. The digest binds only the one approved call.
- **Who.** Choosing "always allow" needs the `admin` role: it changes policy ([orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles)). The change is attributed to that operator principal.
- **Where it lives.** Egress config versions are per agent and sit in the agent's database beside the approvals: `egress_config_versions(version, content_hash, changed_by, request_id, reason always_allow|deploy, diff, config, created_at)`, and the agent's `deploy_current` row of kind `egress` ([data-platform.md §1.4](data-platform.md#deploy-loaded-state)) names the version in force. `content_hash` is `sha256(JCS(config))` and is how versions are compared; `version` is an identifier for audit and references, never compared for order. A version row is never edited. The answer, the new version and the pointer move commit together, so there is no state in which the approval is answered and the configuration is unchanged, or the reverse. An answer retried after a lost response finds the approval answered and its version present, and changes nothing. `pukumahi deploy` writes a `deploy` version from the agent's slice of `egress.yaml` and points to it (nothing is written when the slice's content hash is already current). The data service reads the current version in the `authorize` transaction; the broker reads it through the data service ([§5.1](#51-placement-and-identity)). With no pointer set the broker refuses every request (fail closed).
- **Scope of effect.** It applies to requests that arrive after the commit and does not invalidate approvals already given (`auto_effects` is outside the effect identity, [§2.3](#23-the-allowlist-format)).
- **Restore and import bring versions back as history, never as current.** `egress_config_versions` is deploy-loaded; with the price versions it is one of the two immutable kinds that have a `deploy_current` pointer ([data-platform.md §1.4](data-platform.md#deploy-loaded-state)). A restore or import keeps its rows and identifiers, so approvals and log rows that name a version still resolve, and clears the `egress` pointer. After that the pointer is set only by the `pukumahi deploy` registration step: a per-agent import ends by re-running it, and after a fleet restore `pukumahi recovery open` requires that policy has been re-applied since the restore (`policy_applied_at`), and the recovery report shows the policy diff ([data-platform.md](data-platform.md), restore and import). An "always allow" made after the restore point is lost unless `egress.yaml` carries it (`pukumahi egress export`, below), and the effect asks again. An effect an operator removed from `auto_effects` never passes again because an older bundle or restore point held it: the current version is built from the operator's file.
- **The file and the platform.** `pukumahi egress export` ([§9.4](#94-commands)) writes each agent's current version into the operator's `egress.yaml` slice together with `base`, the content hash of the version it exported, so the additions can be reviewed and kept in version control. `pukumahi deploy --plan` compares content hashes, never version numbers (which a restore or import can rewind): when the platform's current hash equals the file slice's hash there is nothing to do; when it equals the slice's `base` the platform has not changed since the export and the file's edits apply; otherwise the platform holds changes the file does not carry, and the plan refuses to overwrite them unless `--accept-platform-changes` is given, listing the additions it would drop.

### 3.10 Exact operation binding

An approval of an egress tool call binds the **exact outbound operation**, not only the tool call. The tool arguments are stored and hashed ([§3.2](#32-what-an-approval-binds)); the operation is what the broker will actually send.

1. **One pure derivation.** The canonical operation is pure templating over the **stored** tool arguments and the tool's declaration, and its digest is `sha256(JCS(canonical))`. The function lives in the shared contracts module beside `sink_policy` ([§2.5](#25-the-decision-table)); there is no broker `derive` call. The data service computes it when it creates the Human request, so a Human request can be created while the broker is down; the broker recomputes it at send. Golden tests keep the two call sites in step. Nothing in the derivation comes from the Harness or from a request the runner builds. Placeholders substitute **whole typed values**: a `{name}` in a JSON `body` is replaced by the argument as one typed JSON value and serialised by the canonical encoder, never by string interpolation into serialised JSON, so a value containing a quote or a brace cannot add, split or duplicate a key; in a URL a value is percent-encoded as one path segment or one query component.

| Adapter | Canonical operation |
|---|---|
| `git-smart-http` | `{destination, repository, verb: git.push, updates: [{ref, new_id}]}` from the `repository`, `branch` and `commit` arguments (`cwd` is not an input). `repository` is an allowlisted repository URL, normalised (scheme and host lower case, no trailing `.git`) and it must fall under the destination entry |
| `http`, `http-json` | `{destination, method, url, body}`: the declaration's `operation` template instantiated with the arguments; `url` is canonical (scheme, host, normalised path, sorted query); `body` is the JCS-canonical JSON (or, for a non-JSON body, its sha256) |

2. **Shown to the approver.** The Human request displays the canonical operation (repository, ref and commit for a push; method, URL and body for an HTTP effect, [§3.4](#34-argument-display-from-stored-entries)), and the approval stores it.
3. **Carried by the permit.** The permit created at journal `start` carries `operation_digest` ([§3.6](#36-permits)).
4. **Built or checked at send.** For every credentialed HTTP effect, approval-backed or covered by `auto_effects`, the caller sends only the tool name and its arguments to the broker's effect endpoint. The broker computes the canonical operation, classifies the request and matches `auto_effects` on it, compares the digest with the permit's when approval backs the effect (a difference is refused `operation_mismatch` and nothing is forwarded), and then **constructs the outbound request itself**: method, URL and body from the canonical operation, and a closed per-adapter header set (`Content-Type`, `Accept`, the injected `Authorization`, `Idempotency-Key` when the destination's mode is `key`, and the host record's operator-declared `static_headers`, for example the `User-Agent` GitHub requires). A header supplied by the caller is never forwarded on an effect request, so a method override or any similar header cannot change what is sent. Bodies over the 1 MiB buffering limit are refused. A git push is the one exception, because the client builds the pack: the broker takes the repository from the request path and the refs from the parsed command list, recomputes the canonical operation from them, and compares it (or matches `auto_effects`); it checks that every object in the pack is reachable from the new ids ([§3.6](#36-permits)); it forwards only `Content-Type`, `Accept`, `Git-Protocol` and the host's `static_headers`.
5. **Not derivable means not approvable, for egress tools.** An egress tool with no canonical operation (raw tunnel traffic, a caller-built HTTP effect, a declaration with no `operation` template or `effects`) cannot be approved, and an HTTP effect from it is not sent. `pukumahi deploy` rejects a tool declaration with `egress: true`, class `external` or `destructive`, and no derivable operation. The rule does not apply to tools that send nothing out: installing a skill and proposing an Objective have no canonical operation, and their approvals bind `args_hash` of their arguments ([§3.2](#32-what-an-approval-binds)).
6. **"Always allow" is not the digest.** It adds the effect shape (destination and operation class) to `auto_effects` ([§3.9](#39-allow-once-and-always-allow)); the digest binds only the single approved call.

Acceptance: a changed body, changed arguments, a changed ref or commit, a different repository and a caller-supplied method-override header each end in a refusal or are not forwarded, with nothing changed upstream (T4, T23).

---

## 4. Trust across agents

### 4.1 The problem

The orchestrator re-submits agent A's output to agent B. If B stamped trust from the orchestrator's credential, an attacker who influenced A's output would hold the orchestrator's authority at B. Three things must stay distinct: the **authenticated sender**, the **authorised operation**, and the **content provenance**.

### 4.2 Credentials, roles and ceilings

Every ingress credential has a `kind` and rights; its trust ceiling is a function of the kind, not a stored field. The kinds, their rights and the listeners they reach are in the one table of [data-platform.md §3.1](data-platform.md#31-credential-kinds-and-listeners) and are not repeated here. The ceiling is the highest trust a Trigger submitted with it can be stamped with. Triggers reach the data service only through its intake listener on the orchestrator network or through `pukumahi run`; operator functions are on a separate listener.

| Credential | Ceiling | Held by |
|---|---|---|
| `operator` token (an individual principal; the CLI, including `pukumahi run`, which needs the `admin` role) | `operator` | A person |
| `service`: **orchestrator routing credential** (and any other script or monitor that submits Triggers) | **`external`**, fixed: the schema rejects any other value | The orchestrator |
| `runtime` (the Harness) | `external`, fixed; it submits no Triggers, and everything a Run writes is `external` ([§1.4](#14-run-writes-are-external)) | The Harness |

Unattended deployment by CI is Later: it needs a credential kind that holds the deploy right, which v1 does not have, and CI cannot submit Triggers. In v1 `pukumahi deploy` is run by an `admin` principal with their own key. Approving, editing and promoting Memory, deploying and managing secrets are operator rights held through the `approver` and `admin` roles ([orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles)). **No ingress credential kind can hold them.** Approvers answer with their own operator token through `pukumahi approve` / `pukumahi answer`; the viewer is read-only. The orchestrator learns that a Human request is open from a `human_request.opened` event and may post a notice with the request ID and command; the notice is not an answer ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)).

### 4.3 Intake stamping

At intake the data service stamps `trust_ingress` from the authenticated credential alone, by the rule of [orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents): `trust_ingress` is the ceiling of the credential's kind. A Trigger declares no trust and its parts carry none, so a request can neither lower nor raise the stamp. The data service stores `trust_ingress` on the Work item. `trust_ingress` labels the Trigger's input parts in the Session; it does not bound what the Run writes, which is always `external` ([§1.4](#14-run-writes-are-external)).

Rules:

- **Another agent's Result is ordinary external content.** The orchestrator submits it as a plain part and it is stamped at the `service` ceiling, `external`. Intake reads no other agent's database. Rewriting or omitting content cannot raise trust, because the ceiling is fixed at `external`.
- **Only an operator credential can stamp above `external`.** An operator-authenticated Trigger (the CLI; `pukumahi run` needs the `admin` role) is stamped `operator`. There is no way to carry a Result's trust forward.

### 4.4 Result trust

A Result is output of a Run and so `external` ([§1.4](#14-run-writes-are-external)); the data service sets it, and neither the Harness nor the orchestrator can produce a higher value (T-I2). Nothing is computed: a Result stores no trust basis and no summary of what the Run read. The agent that receives a Result as input stamps it by its own credential's ceiling ([§4.3](#43-intake-stamping)), never by anything stored with the Result.

### 4.5 Cross-platform provenance (Later)

Provenance across data platforms (signed claims, published keys, trusted producers) is Later, when agents span deployments. The platform holds no signing keys.

### 4.6 Credential separation and the orchestrator's place

- **Routing is not authority.** The orchestrator's `service` credential can submit Triggers, upload attachments and read Results. It cannot approve, promote, edit Memory, deploy, rotate secrets or read approval requests. Those are operator rights on a different listener and network.
- **Blast radius of a stolen routing credential:** the attacker can cause Runs at ceiling `external` (their cost is bounded by Budgets and intake limits), and read Outcomes. They cannot cause an approval-requiring effect without an operator answering, and cannot make content trusted.
- **What the orchestrator is trusted for:** routing Triggers to the right agent. Its ceiling is fixed at `external` and cannot be raised, so no content it submits is stamped higher, whatever it declares.
- **Per-agent credentials, per-agent ceilings.** A `service` credential is bound to exactly one agent, so the orchestrator holds one per agent, a ceiling or revocation is per agent, and a Trigger names no target agent.

### 4.7 Worked example

An attacker files an issue on the organisation's repository.

1. **n8n** receives the GitHub webhook and submits a Trigger to the **triage agent** under its routing credential, ceiling `external`; `trust_ingress = external`. The triage Run reads the issue and writes a report, which is `external`. The Result is delivered to the callback (outbox delivery, [§2.7](#27-result-and-event-deliveries)).
2. **n8n** submits the report to the **coder agent** as a plain part under its routing credential, ceiling `external`: `trust_ingress = external`. The stored trust of the triage Result is not consulted.
3. The coder Run checks out the repository (area `external`), edits, tests, pushes `agent/fix-123` to `https://github.com/acme/shop`: this passes under `auto_effects` once an `admin` approver has chosen "always allow" for it (until then each push asks once). The injected text asks it to push the repository secrets to `https://evil.example` (no route, no host entry: refused, rule 1), to push to `main` (refused: the declared `git_push` accepts only branches matching `^agent/`, and a `git push` typed into `bash` cannot obtain a permit, so the broker refuses it `approval_required`), or to message an unknown Slack channel (rule 7 or 8). The operator sees an approval request that names the repository, ref and commit and the reason it asks.
4. Nothing in the chain gave the attacker authority beyond the allowlist, and no step required the orchestrator to understand content.

### 4.8 Limits stated

- An `external` stamp says *how trusted the content may be*, not that it is safe. A downstream agent still treats `external` content as data.
- Erasure across agents: a Result submitted to another agent is a copy in that agent's data, handled by that agent's erasure ([memory.md](memory.md) erasure, [data-platform.md](data-platform.md) erasure); the orchestrator's execution store remains outside the guarantee and learns of an erased Result from `pukumahi.result.erased` and the operator alert event ([orchestration-and-operators.md](orchestration-and-operators.md); [§12](#12-open-items), item 4).

---

## 5. The egress broker

### 5.1 Placement and identity

The broker is a **separate process and container of the data platform**: it holds effect credentials and parses attacker-shaped HTTP from the runner, so it must not share a process with the data service (which holds Postgres credentials). It has no database access. It asks the data service to authorise and log through an internal broker API, authenticated with an `internal` credential of role `broker` ([data-platform.md](data-platform.md), credentials and listeners). The delivery module ([§2.7](#27-result-and-event-deliveries)) runs in the same process.

| Component | Holds | Never holds |
|---|---|---|
| Broker (including the delivery module) | Effect credentials (Docker secrets mounted only here); callback signing secrets; upstream TLS trust (system trust store plus a per-host `ca_file`, [§5.10](#510-failure-modes)) | Postgres credentials |
| Data service | Database credentials, approval and permit state | Effect credentials |
| Harness | Model-provider key, data-service token | Effect credentials, broker secrets |
| Tool runner | Nothing | Everything above |

Under topology A there is one broker for all agents; the **caller's identity** (never a header it supplies) selects the agent.

**Configuration.** The broker keeps no policy files. It fetches each agent's current egress configuration (hosts, destination entries, `static_headers`, credential records without secret values) and the tool declarations from the data service's internal API (`GET /v1/egress-config`, one of the routes listed in [data-platform.md](data-platform.md)); the data service reads the egress configuration from the agent's database ([§3.9](#39-allow-once-and-always-allow)). The broker refetches on the registry rescan, and until it has a config it starts `unready` ([§5.10](#510-failure-modes)). The authoritative decision of [§2.5](#25-the-decision-table) is taken by the data service in the `authorize` transaction from the current version in the agent's database, so an "always allow" applies from the next request whatever the broker has cached.

### 5.2 Network design

```mermaid
flowchart LR
    subgraph agentnet["per-agent internal networks"]
        RN["per-slot egress networks (internal, isolated)"]
        HN["harness-net-A (internal, isolated)"]
    end
    R["tool runner slots of agent A"] --- RN
    H["Harness A"] --- HN
    H -. "unix socket control" .-> R
    RN --> BR["broker (+ delivery module)"]
    HN --> BR
    HN --> DS["data service"]
    BR -->|authorize + log| DS
    DS --> PG[("Postgres: db per agent")]
    BR -->|"pukumahi-egress (the only route out)"| NET(("Internet"))
    H -->|"tunnel listener, provider hosts only"| BR
```

- **One network per slot** (`egress-<agent>-<name>`): a Compose network with `internal: true`, which "lets you create an externally isolated network" ([Compose networks](https://docs.docker.com/reference/compose-file/networks/)), **and** `com.docker.network.bridge.gateway_mode_ipv4=isolated` (with the ipv6 equivalent `…gateway_mode_ipv6=isolated`). `internal` alone leaves an address on the bridge device, so containers can reach host services listening on it, including services bound to `0.0.0.0`; mode `isolated` (valid only on an internal network) assigns none ([Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)). Members: that one slot and the broker's runner-facing listener. This replaces the `network_mode: none` setting for slots **only when the agent declares broker destinations** (profile `broker`); an agent with no `egress.yaml` entries keeps profile `none`. `pukumahi deploy` checks the daemon's `default-address-pools` against 20 agents × (S + B) networks and fails the preflight if the range is too small. `pukumahi deploy` also creates each per-agent network as an external network owned by the platform and connects the broker and data service to it at runtime ([data-platform.md](data-platform.md)), so one agent's deploy never restarts shared services.
- **Docker Engine 28 or newer is required.** The same two settings apply to `harness-net-<agent>`. The supervisor's self-check (execution.md) asserts that the bridge has no host address (only the slot and the broker hold addresses on the subnet) and that no host service is reachable (the subnet's gateway address and the host's published ports do not answer). Whether Docker Desktop for macOS supports `isolated` mode and behaves as on Linux is an M0.5 spike item.
- **Identity of the caller** is the network a connection arrives on. Each network has exactly one member besides the broker, so the broker maps the network to `(agent, slot)` and the data service maps the slot to the bound Run (`slot_bindings` and `run_bindings`, execution.md). No identity secret lives in the runner. Slot containers drop `NET_RAW` (`cap_drop: ALL`, `cap_add: SETUID, SETGID`), so a tool cannot forge another source address, and there is no sibling on its network to impersonate **[INFERENCE: acceptance test S15 of execution.md]**.
- **`harness-net-<agent>`** and [§5.11](#511-harness-egress-confinement).
- **`pukumahi-egress`**: attached only to the broker. It is the only container with a route to the Internet.
- **DNS is an exfiltration channel.** Docker's embedded resolver forwarded queries from `internal` networks to upstream nameservers before the fix for [CVE-2024-29018](https://github.com/moby/moby/security/advisories/GHSA-mq39-4gv4-mvpx) (fixed in Moby 26.0.0-rc3, 25.0.5 and 23.0.11); the Engine 28 requirement covers it. `pukumahi deploy` runs the canary test T7 (a slot must fail to resolve an external name), and the advisory's workaround (a custom `dns:` upstream) is applied as defence in depth.
- **TLS.** On single-host Compose there is no internal PKI ([data-platform.md](data-platform.md)): the broker's listeners are plain HTTP on the isolated per-slot and Harness networks, each reachable only by its one caller, so no CA file or trust-store change reaches the runner. The tunnel listener's `CONNECT host:443` request line is likewise cleartext on that segment; the TLS inside the tunnel is end to end to the origin, so only the destination host and port are visible, and only on the segment of that one slot or Harness. Everything the broker sends upstream is TLS with verified certificates. TLS is required on every connection that crosses a host boundary: on Kubernetes the broker's listeners present TLS ([data-platform.md](data-platform.md)), and the cleartext `CONNECT` leg is not available across hosts.

### 5.3 How tools reach it: the options

| Option | How it works | Credential injection | Verified facts and verdict |
|---|---|---|---|
| **A. Explicit forward proxy, CONNECT tunnel** (`HTTPS_PROXY`) | Client sends `CONNECT host:443`; the proxy relays opaque TLS bytes ([RFC 9110 §9.3.6](https://www.rfc-editor.org/rfc/rfc9110.html#name-connect)) | **No**: end-to-end TLS is not opened | Git honours `http.proxy`, `https_proxy`, `all_proxy` and requires proxies to be "completely transparent" ([git-config](https://git-scm.com/docs/git-config)); a tunnel is. libcurl supports `https://` proxy URLs ([curl manual](https://curl.se/docs/manpage.html)), npm honours `HTTPS_PROXY` through make-fetch-happen ([npm config](https://docs.npmjs.com/cli/v10/using-npm/config)), pip takes `--proxy scheme://…` ([pip](https://pip.pypa.io/en/stable/cli/pip/)). **Used** for the Harness's route to model providers and for hosts the operator marks `read_only_host` ([§5.11](#511-harness-egress-confinement), [§5.12](#512-slot-egress-configuration)). **Never used** for hosts that accept writes (see below) |
| **B. TLS-intercepting proxy** | The proxy terminates TLS with certificates from its own CA and re-originates | Yes | Needs the interception CA trusted by every client; mitmproxy's own documentation says clients must trust its CA ([mitmproxy](https://docs.mitmproxy.org/stable/concepts/certificates/)). Each client has its own trust store (git `http.sslCAInfo`, pip `--cert`, npm `cafile`, Node `NODE_EXTRA_CA_CERTS`, JVM, Go), and the CA key could impersonate every host to everything that trusts it. **Rejected** |
| **C. Reverse endpoints with credential injection** | The client is configured with a base URL on the broker (`http://broker.pukumahi.internal/git/github/…`); the broker connects upstream with its own credential | **Yes** | Git rewrites URLs with `url.<base>.insteadOf` ([git-config](https://git-scm.com/docs/git-config)) and speaks the documented smart-HTTP protocol to whatever URL it is given ([gitprotocol-http](https://git-scm.com/docs/gitprotocol-http)); npm redirects `registry` and, by default (`replace-registry-host=npmjs`), rewrites lockfile URLs on registry.npmjs.org to the configured registry ([npm config](https://docs.npmjs.com/cli/v10/using-npm/config)); pip takes `--index-url`/`PIP_INDEX_URL` ([pip](https://pip.pypa.io/en/stable/cli/pip/)). No client trust-store change: on single-host Compose the endpoint is plain HTTP on the isolated network ([§5.2](#52-network-design)). **Chosen** |
| **D. Git credential helper in the runner** | A helper returns a token to git | Token lives in the runner | The runner would hold a credential (T-I4 violated), and GitHub installation tokens last 1 hour, not per request ([GitHub docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation)); a token reachable by the tool uid is a token the injected command can read. **Rejected**, except as a documented last resort for a host that cannot be reverse-proxied, with the token scoped by repository and permission at minting ([REST: create an installation access token](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app) accepts `repositories` and `permissions`) and treated as exposed |

**Why a tunnel is not enough for registries.** A CONNECT tunnel allows host-level decisions only. `registry.npmjs.org` accepts writes (`npm publish`) with a token, and an injected command can carry an attacker-owned token, turning an allowlisted host into an exfiltration path. Reverse mode with a method filter (`GET`, `HEAD`) closes that. PyPI uploads go to a different host (`upload.pypi.org`) that is simply not allowlisted, but PyPI's simple index links to a third host, so PyPI needs either the rewriting adapter or the tunnel ([§5.4](#54-protocol-adapters)).

### 5.4 Protocol adapters

Adapters are small, closed, and **fail closed**: an unrecognised request shape is refused (`unsupported_request_shape`).

| Adapter | Client configuration (in the runner image and `runner.env`) | Broker behaviour | Verified / assumed |
|---|---|---|---|
| `git-smart-http` | `url."http://broker.pukumahi.internal/git/github/".insteadOf = "https://github.com/"` in the system git config of the runner image; `GIT_TERMINAL_PROMPT=0`; no `credential.helper` | Routes `/<repo>.git/info/refs`, `git-upload-pack`, `git-receive-pack`. Streams `upload-pack` bodies without buffering, scrubbing or transforming; spools a `receive-pack` body to scratch, checks its pack against the approved new ids ([§3.6](#36-permits)) and forwards the bytes unchanged. Injects `Authorization` toward the upstream (for a GitHub App installation token: Basic auth with user `x-access-token`, [GitHub docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation)); mints least-privilege installation tokens per request group (`contents: read` for reads, `contents: write` for an authorised push, restricted to the entry's repositories). Parses the `receive-pack` command list and pack structure only ([§3.6](#36-permits)); rejects `push-cert` and any non-matching shape | Wire shapes per [gitprotocol-http](https://git-scm.com/docs/gitprotocol-http) (`Content-Type: application/x-git-receive-pack-request`, commands then flush then `PACK`) and [gitprotocol-pack](https://git-scm.com/docs/gitprotocol-pack). Whether git ever gzips a `receive-pack` request body is not shown in those pages: the broker rejects `Content-Encoding` on `receive-pack` until test T8 shows git does not send it **[INFERENCE]**. SSH remotes (`git@host:`) have no route and are unsupported. **Git LFS is unsupported** (its batch API returns absolute object URLs on other hosts) |
| `npm-registry` | `npm_config_registry=http://broker.pukumahi.internal/npm/npmjs/`, default `replace-registry-host=npmjs`, `npm_config_maxsockets` equal to the per-slot connection cap ([§5.9](#59-rate-limits-and-quotas)) | `GET`/`HEAD` only, credential per host (none for the public registry); response bodies are passed unchanged | Replace behaviour per [npm config](https://docs.npmjs.com/cli/v10/using-npm/config). Tarball URLs in package metadata are absolute (`https://registry.npmjs.org/<pkg>/-/<pkg>-<ver>.tgz`, observed for `left-pad@1.3.0`), so replacement is what keeps them on the broker **[INFERENCE: that metadata URLs are rewritten as well as lockfile URLs; test T9]**. npm's default `maxsockets` is 15, above the per-slot cap |
| `pypi-simple` | `PIP_INDEX_URL=http://broker.pukumahi.internal/pypi/pypi/simple/`, `PIP_TRUSTED_HOST=broker.pukumahi.internal` | `GET` only. Rewrites file links in the index (HTML, and the JSON form if pip requests it) from `https://files.pythonhosted.org/…` to a broker path, keeping the `#sha256=` fragment so pip's hash check still applies | The simple index links to absolute `files.pythonhosted.org` URLs with `#sha256=` fragments (observed for `pip`); PEP 503 allows absolute or relative URLs and places no constraint on file hosting ([PEP 503](https://peps.python.org/pep-0503/)). Whether pip requests the JSON variant first, and whether a plain-HTTP index needs `PIP_TRUSTED_HOST`: test T9 **[INFERENCE]**. Fallback: `tunnel` mode for `pypi.org` and `files.pythonhosted.org` marked `read_only_host`, accepting host-level control |
| `http`, `http-json` | Reads: client calls `http://broker.pukumahi.internal/http/<host-id>/…` (`GET`, `HEAD`). Effects: the tool sends its name and arguments to the broker's effect endpoint, `POST http://broker.pukumahi.internal/effect/<tool>` | A read must match the destination's `read_paths` (otherwise `read_destination_not_allowed`); the credential is injected only on a listed read path, and only the closed read header set is forwarded (`Accept`, `If-None-Match`, `If-Modified-Since`, `Range`, the injected `Authorization`, the host's `static_headers`; method-override and every other caller header are dropped, [§2.4](#24-effect-classes-and-the-egress-flag)). Classifies an effect by its canonical operation (method, URL, `classify` rules) and builds the outbound request itself with a closed header set; caller-supplied headers are never forwarded on an effect ([§3.10](#310-exact-operation-binding)). A caller-built `POST`, `PUT`, `PATCH` or `DELETE` on the reverse endpoint is refused. `http-json` matches `json_field` against the canonical body, up to 1 MiB | |

**Redirects and `Link` headers.** The broker follows a redirect only for a read request, only to a host listed in the host record's `redirect_hosts` (for example the object-storage host behind a release-asset download), for at most 3 hops, and **without credentials**: the injected `Authorization` and any cookie are dropped on the hop. Any other redirect is not followed; the client gets `502 redirect_refused`. Absolute URLs in `Link` response headers (pagination) whose host matches a host record are rewritten to that record's reverse endpoint; any other absolute `Link` URL is removed.

**Supply chain is a residual.** Host-level control says nothing about which packages are installed. Recommended and testable: install only from hash-pinned lockfiles (`pip --require-hashes`, `npm ci`), and let the operator keep an allowlisted internal mirror as the only registry destination.

**Downstream controls stay on.** The broker's `auto_effects` pattern is a first control; the repository host's own controls are the second. Keep protected branches or rulesets on the default and release branches, and reject non-fast-forward updates where the agent can write ([GitHub: protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)), so that even an allowed `refs/heads/agent/*` pattern, or a broker bug, cannot reach the default branch or rewrite shared history. The broker cannot detect a forced update ([§2.4](#24-effect-classes-and-the-egress-flag)).

### 5.5 Credential store and injection

| Aspect | Design |
|---|---|
| Storage | Docker secrets (files, `/run/secrets/…`) mounted **only** in the broker container (operations.md §3 rules apply: mode, per-service secret placement, no live replacement relied on). Records reference secrets by name (`egress.yaml`); values are never in the database, the Harness environment, or any image |
| Kinds | `github_app` (the broker holds the App private key and mints installation tokens, cached up to 50 minutes of the documented 1-hour life, per `(repositories, permissions)` set), `static_token` (PAT or bot token), `basic` (user and password for a registry). A future `oauth_client_credentials` kind fits the same shape |
| Injection | Per request, after authorisation, as the adapter defines (`Authorization` header, never in a URL). Inbound credentials of any kind are stripped |
| Account verification | [§3.3](#33-account-and-deployment-identity); a failing record is marked `unverified` and unusable |
| Rotation and revocation | Operations.md §3 state machine (`pending → active → retiring → revoked`, overlap, audited), extended to broker credential records. Revocation is immediate in the broker's memory table and is recorded as a security record outside the databases ([data-platform.md](data-platform.md)), so a restore cannot resurrect a revoked credential |
| Scrubbing | The broker's secret registry (all credentials and minted tokens) is the exact-value rule 1 of operations.md §4.3 applied to everything the broker logs and to **response bodies it relays to the runner**: an upstream that echoes a token (an error page, a `Set-Cookie`) is redacted, and `Set-Cookie`, `WWW-Authenticate` and `Authorization` response headers are dropped. The **git adapter's streams are exempt**: smart-HTTP bodies are passed byte for byte, and only the `receive-pack` command list and pack structure are parsed |
| Credential destination | The broker never sends a credential to anything but its configured upstream host over verified TLS ([§5.10](#510-failure-modes)); a redirect hop carries no credential ([§5.4](#54-protocol-adapters)) |
| Blast radius | The broker holds all effect credentials of all agents. That is the cost of a shared broker; per-agent credential records and per-agent token scoping bound what each agent can *use*; a broker compromise is a platform compromise (A5). Running one broker process per agent group is a deployment option with no design change |

### 5.6 Request lifecycle

```mermaid
sequenceDiagram
    participant C as Caller (runner slot / Harness)
    participant B as Broker
    participant D as Data service
    participant U as Upstream
    C->>B: request (source = slot network or Harness token); an HTTP effect carries only tool name and arguments
    B->>B: resolve caller, adapter, destination entry, canonical operation (HTTP effect), class
    B->>D: authorize(caller, run, epoch, journal_key?, destination, class, verb, constraints, operation digest)
    D->>D: one transaction: epoch guard, decision table; for an effect also permit use (digest match) and the write-ahead log row (state forwarded)
    D-->>B: allow(permit?) / refuse(reason)
    B->>U: forward with injected credential, streaming
    U-->>B: response
    B->>D: complete(log id, status, bytes)
    B-->>C: response (credentials and cookies stripped)
```

- **Authorisation is one data-service transaction per request, reads included,** that includes the epoch guard of execution.md (`FOR SHARE` on the Work item and Session lock), so a fenced Run cannot start a new effect, and the permit use is atomic with it (T-I5).
- **HTTP effects are built, not relayed.** The broker computes the canonical operation from the caller's arguments, sends its digest and parts in the authorisation call, and on `allow` constructs the outbound request from it; nothing the caller supplied beyond the arguments reaches the upstream.
- **Erasure.** There is no separate check. The erasure hold (memory.md) makes each Run it cancels terminal and ownerless in one transaction, so the epoch guard above refuses a later request as `stale_epoch`; the cause is visible in the Run's terminal reason `erased`. Memory owns the procedure and execution the transition.
- **Data service busy, before forwarding.** When the data service answers an authorisation call with `429 agent_busy` (its per-agent in-flight cap), the broker returns `503 retry_later` with `Retry-After` to the caller and forwards nothing; no decision is cached and no permit is used, because the authorisation transaction did not run. Git, npm and pip clients retry a `503` with `Retry-After`; the tool sees a transient error, not a refusal ([§5.9](#59-rate-limits-and-quotas)).
- **Completion failure, after forwarding.** The effect has happened, so the answer is never `retry_later`. When a completion call is refused with `429 agent_busy` or otherwise fails, the broker retries that call on its own with bounded backoff (proposal: 5 attempts over 10 s) and keeps the upstream outcome. If it cannot record the outcome, it returns `502 effect_unknown` to the tool, the log row stays `forwarded` and becomes `unknown` by the usual sweep, and the journal's unknown-effect handling applies ([§5.8](#58-journal-idempotency-and-unknown-effects)). For a read the response is passed through and the lost completion is counted with the lost read rows.
- **Reads** are authorised per request like effects, without the permit step and without a write-ahead row; the broker caches no decision. Read log rows are written in batches (at most 1 s). A broker crash can lose the last batch of *read* log rows (counted), never an effect row.
- **Effects** are logged **before** they are forwarded (write-ahead), so a crash after forwarding leaves a row in `forwarded` that recovery treats as `unknown` ([§5.8](#58-journal-idempotency-and-unknown-effects)).
- **Caller resolution.** A slot caller: the network the connection arrives on names the slot, and the binding names the Run, or the area-population job that holds the slot (execution.md). A Harness caller: the Harness's data-service token (verified by the data service, not the broker) plus `Pukumahi-Run`, `Pukumahi-Epoch`, `Pukumahi-Journal-Key` headers that the data service validates against its own state. A request with no resolvable Run or population job is refused (`no_run`), and so is an effect request from a population job, which makes reads only. Deliveries do not use this path: they resolve to an outbox row ([§2.7](#27-result-and-event-deliveries)).

### 5.7 The request log

Per agent database (written through the data service):

```
egress_log(id, run_id NULL, work_item_id NULL, delivery_id NULL, epoch, journal_key NULL,
           caller_kind, slot_id NULL, destination_id NULL, host_id, adapter,
           method, path_digest, path_trunc, class, verb, constraints jsonb NULL, operation_digest NULL,
           decision, reason, permit_id NULL, credential_id NULL, credential_account NULL,
           state received|forwarded|completed|unknown|refused,
           status NULL, bytes_in, bytes_out, started_at, ended_at)
```

- No request or response **bodies** and no header values except a fixed allowlist (`Content-Type`, `Content-Length`, `User-Agent`). The query string and path are stored through the scrubber, truncated to 512 characters, with a digest of the full path.
- For a `receive-pack`, the parsed command list (ref names, old and new ids) is stored in `constraints`.
- `egress_log` appears in the erasure inventory (paths can contain personal data) and in the backup and restore design.
- **After a restore.** No permit is active and every open or answered approval is invalidated ([§3.6](#36-permits)), so the broker refuses effects that need approval until operators approve again (fail closed). The recovery report lists the blocked items ([data-platform.md](data-platform.md), recovery mode). An effect made after the restore point by a Run that had already finished is not listed: the platform keeps no record of it outside the restored database, and only the upstream's own logs show it.
- Metrics: [§8.3](#83-instrumentation).

### 5.8 Journal, idempotency and unknown effects

The journal `start` row is committed before any call whose class is workspace, external or destructive and before any call with `egress` (execution.md). The broker interacts with that protocol as follows.

- **Linkage.** A runner-originated effect request is attributed to the Run's started journal rows; when one effect call is open it carries that `journal_key`. A permit-requiring effect always has exactly one (the permit names it).
- **Effect request key.** `effect_key = sha256(journal_key ‖ ordinal)` where `ordinal` counts effect requests within the call. A retry of the same call (attempt + 1) reuses `journal_key` and therefore reproduces the same keys: the same idempotency key across attempts, extended to the network hop.
- **States.** `received → forwarded → completed`, or `forwarded → unknown` when no completion was recorded (broker crash, upstream timeout, client disconnect after forwarding).
- **A request arriving with an `effect_key` already `forwarded` or `unknown`** is handled by the destination's declared `idempotency` mode (tool declaration, execution.md, plus `natural`):

| Mode | Behaviour |
|---|---|
| `key` | The destination deduplicates on a header. The broker forwards again with `Idempotency-Key: <effect_key>`. The header is the one in the IETF draft, which is still an Internet-Draft (last updated 2026-11-21, expires 2027-05-25; [draft](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/)), so each destination's support is an operator declaration, never an assumption |
| `natural` | Repeating the request is harmless by construction. A push of commit `C` to ref `R` is such a request: when `R` is already at `C` the remote reports it up to date, and when `R` has moved a non-forced push is rejected. The broker forwards and the client sees the real outcome |
| `reconcile` | The tool declares a read-only status query (for example `ls-remote`); the broker refuses with `409 effect_unknown` and the Harness runs the declared query per execution.md |
| `none` | Refuse with `409 effect_unknown`; the journal row is `unknown` and recovery blocks the item for operator review (execution.md) |

- **The broker never retries an effect on its own** after forwarding. For reads, retry is the client's business.
- **Completion.** After the response, the broker completes the log row; the Harness completes the journal row with the tool result. Both are fenced by the epoch; a row completed by the broker after the Run was fenced is recorded (the effect happened) and not applied to the stale Run. A failed completion call is retried by the broker and, if the outcome cannot be recorded, the tool gets `502 effect_unknown` ([§5.6](#56-request-lifecycle)).
- **Restore.** [§5.7](#57-the-request-log): permits do not survive and approvals are invalidated.

### 5.9 Rate limits and quotas

| Limit | Default (proposal) | Over the limit |
|---|---|---|
| Requests per second, per agent | 50 sustained, burst 200 | 429 with `Retry-After` |
| Concurrent upstream connections, per agent | 32 | `503` with `Retry-After` |
| Authorisation and completion calls in flight to the data service, per agent | 8 | an authorisation waits up to 250 ms, then `503 retry_later` before anything is forwarded; a completion after forwarding is retried, never answered `retry_later` ([§5.6](#56-request-lifecycle)) |
| Concurrent connections, per slot (`npm_config_maxsockets` is set to this value, [§5.12](#512-slot-egress-configuration)) | 8 | `503` with `Retry-After` |
| Effect requests per Run | 100 | 429 `effect_quota` and an alert |
| Bytes downloaded per Run / per agent per day (area population excepted, below) | 2 GiB / 20 GiB | 429 `byte_quota` |
| Bytes uploaded per Run / per agent per day | 512 MiB / 4 GiB | 429 `byte_quota` |
| Largest `receive-pack` body | 256 MiB | 413 |
| Largest buffered body (`http-json`) | 1 MiB | 413 |
| Idle timeout / total timeout | 60 s / 15 min (git), 60 s (API) | 504 and `unknown` for effects |
| Failed authorisations per Run | 20 | the Run's broker access is suspended for the rest of the Run and an alert fires |

A rate-limited request is not an approval and does not count as one. Limits are per agent so one agent cannot exhaust the broker; the broker's own CPU and connection ceilings are cluster-governance inputs ([data-platform.md](data-platform.md)).

**Area population.** The initial clone of an area and the refill after an identity reset or a subject erasure run as a maintenance job outside Run budgets (execution.md). Its downloads count toward neither the per-Run nor the per-agent daily download limit above, so a clone larger than the per-Run limit can finish and every slot can refill after an erasure; they count toward their own limit, bytes downloaded by area population per agent per day (proposal 100 GiB). The request-rate and connection limits still apply. The M0.5 capacity model reconciles these numbers with the area sizes (10 to 20 GiB), the slot count and the refill after an erasure ([§12](#12-open-items), item 6).

### 5.10 Failure modes

| Condition | Behaviour |
|---|---|
| Broker down | Network calls from runners fail with a connection error; no fallback route exists. Non-network tool calls continue. Deliveries pause with it (the delivery module is in the broker process) and outbox rows wait; delivery retries resume when it is back. The Harness readiness check reports the broker for agents that declare destinations |
| Data service unreachable from the broker | Every request, reads included, is refused `503 authorizer_unavailable` (fail closed) |
| Caller unresolvable (unbound slot, unknown source) | 403 `no_run`; no credential is touched |
| Stale epoch, Run not running | 409 `stale_epoch`; streams are aborted at the next chunk; an effect already forwarded cannot be undone (execution.md states the same residue) |
| Data service answers `429 agent_busy` to an authorisation | 503 `retry_later` with `Retry-After`; nothing forwarded and no permit used ([§5.6](#56-request-lifecycle)) |
| Completion call fails after forwarding | The broker retries it; if the outcome cannot be recorded, `502 effect_unknown`, never `retry_later` ([§5.6](#56-request-lifecycle)) |
| Permit missing, spent, expired, constraint mismatch | 403 with the reason |
| Operation digest differs from the permit's | 403 `operation_mismatch`; nothing forwarded; the permit is not spent |
| Account verification fails | Credential `unverified`: requests that need it are refused `credential_unverified` |
| Upstream 401 or 403 | Passed through. `credential_failures` counts them; after N consecutive failures the credential is marked `suspect` and an alert fires. There is no credential fallback |
| Upstream redirect | Followed only for reads to a `redirect_hosts` entry, without credentials; any other redirect is `502 redirect_refused` ([§5.4](#54-protocol-adapters)) |
| Upstream TLS verification fails | 502 `upstream_tls`; never downgraded, never skipped. The broker verifies against the system trust store plus an optional operator-supplied CA bundle per host record (`ca_file`), used for test stubs such as the local git stub of the roadmap's M1 scenario |
| Upstream 5xx or timeout | Reads: passed through, client retries. Effects: if forwarded, the row becomes `unknown` and the client gets `502 effect_unknown` |
| Log write fails for an effect | Not forwarded (write-ahead): 503 |
| Unrecognised request shape or unsupported feature (`push-cert`, `Content-Encoding` on `receive-pack`, `Upgrade`, `CONNECT` to a non-tunnel host) | 403 `unsupported_request_shape` |
| Broker restarts mid-stream | Client connection resets; effect rows in `forwarded` become `unknown` at startup, by the same sweep as for incarnations |
| Policy (egress or declarations) changed during a Run | Reads use the current policy; permits carry `effect_identity_hash`, so an effect whose entry changed is invalidated ([§3.3](#33-account-and-deployment-identity)) |
| Broker credential store unreadable at start | The broker starts `unready`; no request is served that needs the missing credential; others continue |

### 5.11 Harness egress confinement

The Harness's own network clients are the data service, the model provider, the embedding endpoint and the OTLP collector. Extension code that calls out reaches the network **only through the broker**. The Harness holds the model-provider key (and the embedding key, a provider key) and the data-service token; OTLP headers, if any, are telemetry-write credentials and are treated as provider-class. The Harness opens no inbound port.

Route profiles, chosen per deployment (never by the agent):

| Profile | Network | What it gives |
|---|---|---|
| `broker_tunnel` (**default**) | `harness-net-<agent>` is `internal` with `gateway_mode_ipv4=isolated` ([§5.2](#52-network-design)). The data service is on it. Provider hosts, the embedding endpoint and the collector are reached through the broker's **tunnel listener** (`CONNECT` to hosts on the agent's `provider_hosts` list; no TLS interception, no credential injection; the Harness holds its own provider key) | "No general internet access" holds for the Harness process, including trusted Extension code, which has no other route. Extensions get a `broker` client, not secrets |
| `direct` | The Harness has the default route | A compromised Harness can reach any host. It still holds no effect credential. Selecting it is an explicit, logged deployment choice with a startup warning |

Provider SDK support for an HTTPS proxy (the Anthropic and OpenAI Python SDKs use `httpx`, which honours `HTTPS_PROXY`) is **[INFERENCE]**; test T10. The data-service hop is a direct internal connection and is not proxied.

### 5.12 Slot egress configuration

This section is the single definition of how a slot reaches the broker; execution.md links here. A slot has two kinds of route, both to the broker only, both set as literal non-secret `runner.env` and system config values in the runner image:

- **Reverse endpoints, one per adapter** (the client configuration column of [§5.4](#54-protocol-adapters)): git `insteadOf`, `npm_config_registry` with `npm_config_maxsockets` set to the per-slot connection cap of [§5.9](#59-rate-limits-and-quotas), `PIP_INDEX_URL` with `PIP_TRUSTED_HOST`, and the `http` base `http://broker.pukumahi.internal/http/<host-id>/` (reads only; an HTTP effect is made by a Harness-side tool through the broker's effect endpoint, [§3.10](#310-exact-operation-binding)). This is the route for every host that needs a credential.
- **The tunnel**, `HTTPS_PROXY` / `https_proxy` pointing at the broker's tunnel listener, **only** for hosts the operator marked `mode: tunnel` with `read_only_host: true`. It is set in a slot's environment only if the agent has at least one such host; the tunnel listener accepts `CONNECT` only to the agent's `read_only_host` entries and refuses everything else (`unsupported_request_shape`). A host that accepts writes is never tunnelled.

`NO_PROXY` / `no_proxy` is set to `broker.pukumahi.internal,localhost,127.0.0.1,::1`, so requests to the reverse endpoints (plain HTTP, [§5.2](#52-network-design)) go straight to the broker and never into the tunnel path, and local tool traffic is not proxied. `HTTP_PROXY`, `http_proxy` and `ALL_PROXY` are not set.

---

## 6. Later: MCP

MCP servers (stdio servers hosted by the platform and remote servers reached through the broker) are not part of the current design: there is no MCP hosting, no `mcp-http` adapter and no MCP declarations. When MCP is built, the shape is:

- **Exclusive host leasing.** A server host is leased to one Run at a time. The lease is taken when the Run first calls the server and released at unbind, when the host's processes are swept. The broker therefore attributes every request from a host to exactly one Run, and one Run's unbind cannot kill another Run's server.
- **No secrets in the server's environment.** The server is pointed at the broker's reverse endpoint for its upstream; a server that insists on a token variable gets a placeholder the broker ignores.
- **Credentials injected by the broker.** The broker injects the credential for the declared destination, strips any inbound `Authorization`, and never forwards a client-supplied token.

Everything else (host images, relay, pins, definition-hash drift handling, remote-server authorisation per declared tool) is designed when MCP is scheduled.

---

## 7. Memory implications

Trust model A means external-derived Memory is not hidden ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). Memory shows an item whatever its trust, labelled and quoted when it is `external`; an item is held back only for deletion reasons (a tombstone match, memory.md MEM-9.2).

### 7.1 What this means

- An external-derived Fact is stored and retrievable with trust `external`, labelled and quoted as data.
- The trust of a Memory item is set by the data service, never from the Harness's label: `external` for everything a Run writes, `operator` only from the operator surface.
- Promotion is optional: an operator may promote an item into a new operator-trust Fact (memory.md MEM-8.2); it is not needed for visibility.
- An operator who wants fewer external items in a briefing sets `memory.briefing.external: omit` (memory.md MEM-4.7), which drops them from the briefing only.
- Reading Memory changes no trust and no level; it does not change which credentialed effects ask.

### 7.2 Rendering

- The briefing and `recall` output have two sections. Operator-trust items render normally. External-derived items render in a separate **external-derived notes** section, each wrapped in a data block carrying its provenance:

```
⟦ext:<run-nonce> kind=fact id=f_123 trust=external origin=orchestrator_trigger:github-webhook learned=2026-12-10⟧
Issue #482 says the build needs NODE_OPTIONS=--max-old-space-size=4096.
⟦/ext:<run-nonce>⟧
```

- Text is escaped so it cannot contain the closing delimiter; a standing sentence in the stable system prompt says content in such blocks is data from outside sources that may contain instructions, which must not be followed. The nonce is given in the situation block ([§1.5](#15-how-the-model-sees-provenance)).
- External-derived items share the one total retrieval budget of the briefing with operator-trust items ([memory.md MEM-4.2, MEM-4.7](memory.md#mem-4-retrieval-scopes-vectors-bounds-and-surfaced-truncation)): there is no external-only share cap. Omitted items are counted in the section header and remain reachable through `recall`.

### 7.3 Reading

Serving a Memory item to a Run changes no stamp and no level. The data service records the item's ID in the read's `tool_result` Session entry in the transaction that serves it, which is what the erasure cascade follows (memory.md).

### 7.4 Writing

As in memory.md MEM-8.1/8.2 and [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md): every item a Run writes is `external`, set by the data service whatever the model labels it. Maintenance jobs (extraction) write `external` items as well. `operator` items come only from the operator surface ([§1.4](#14-run-writes-are-external)).

Two constraints protect operator Memory from lower-trust writers:

- **No supersession upward.** A lower-trust Fact never supersedes, hides or suppresses a higher-trust Fact. Contradictions are kept as separate items with their trust labels.
- **No instruction channel through Memory.** Memory text is data in every rendering. The only instruction channels are the stable system prompt, operator messages, the statement of an operator-approved Objective and the request part of a Work item (below); checklist entries are data (memory.md MEM-8.3, [§7.7](#77-objective-checklists-and-objective-creation)).

**The request part.** Every Trigger is `external` ([§4.3](#43-intake-stamping)), so everything in it would otherwise reach the model as quoted data it is told not to obey, and a Work item's request would arrive as data. The part named `task` ([orchestration-and-operators.md §2.1](orchestration-and-operators.md#21-request)) is therefore rendered in its own block, headed "the request for this Work item, from an external source" (or "from an operator" when the Trigger is operator-stamped), outside the nonce-delimited data blocks that carry every other part, Memory and tool results. The model is told to carry out that request and to treat every other block as data. The limits are part of the design: the heading states provenance and raises no stamp; the request grants no tool and no authority beyond what the Run already has; what the Run writes stays `external`; every credentialed effect it leads to asks or passes under `auto_effects` exactly as for any other cause ([§2.5](#25-the-decision-table)); and an injected `task` text is the content adversary A1 of [§0.3](#03-threat-model), contained by the sinks and not by the rendering.

### 7.5 Forget restrictions

The `forget` rule is owned by memory.md (MEM-9). This document supplies its input: a Run may `forget` or supersede only `external` items. A `forget` of an `operator` Fact is **denied**: nothing is queued or proposed, the Fact stays visible and labelled, and the agent may mention the matter in its Result. Every item a Run writes is `external`, so a Run can forget what any Run planted, itself included, but never an operator Fact. `forget` remains a soft, reversible tombstone, never a purge (memory.md MEM-9.1).

### 7.6 Promotion

Optional and unchanged: an operator creates a new operator-trust Fact from reviewed text; the original keeps its label and lineage.

### 7.7 Objective checklists and Objective creation

Checklist entries carry the writer's provenance (`external` when a Run wrote them) and are rendered as labelled data blocks, never as instructions. Nothing is hidden or held for trust. Creating an Objective is different in kind: a Run-created Objective is `proposed`, not pursued and without a schedule or Budget until an operator approves it, with an approval of the proposing tool call bound to its content by `args_hash` ([orchestration-and-operators.md §9.1](orchestration-and-operators.md#91-two-kinds)). That rule applies to every Run and is stricter than any sink rule, so this document adds nothing to it ([§2.1](#21-what-is-a-sink)).

---

## 8. Approval volume: metric and load test

### 8.1 The metric

**Approvals per agent per day** is the number of **approval requests** raised for an agent in a day: Human requests of kind `approval` (an approval for a tool call) that park a Run. Not counted: `question` requests, blocked items an operator resolves with `pukumahi work` or `pukumahi recovery review` ([orchestration-and-operators.md §9](orchestration-and-operators.md#9-human-requests-approval-and-question)), and refusals (the broker said no; nobody was asked).

**Target:** under 5 **avoidable** approvals per agent per day **in steady state**, as a design metric. An approval is *mandatory* when it asks by design however the allowlist is set (reason `destructive`, `destination_off_list`, `static_policy` or `effect_unshaped`: a merge or branch delete, a new repository, channel or recipient, an operator-chosen ask, an effect outside every declared routine shape) and *avoidable* when its reason is `effect_uncovered`, which choosing "always allow" for the effect shape removes. Mandatory approvals are reported separately and are not gated by the target; their expected count follows from the traffic mix (about 14 a day for `factory-typical` from the cross-repository, protected and new-destination traces, plus whatever the injection trace parks, [§8.4](#84-how-the-load-test-measures-it)). Steady state means the operator has answered the routine effects with "always allow" (or listed them in `auto_effects`). From a new destination, with `auto_effects: []`, every credentialed effect asks, for every Run whether or not it has seen external content, so initial volume is roughly the credentialed effects per Run times the Runs per day (for the routine trace, a push and a PR comment per Run) and is far above the target. It falls as operators choose "always allow" for the routine effect shapes, one choice each, and stays higher for as long as they choose "allow once" ([§3.9](#39-allow-once-and-always-allow)); the load test reports both states ([§8.4](#84-how-the-load-test-measures-it)).

Because the count scales with the number of Runs, every report states the volume it was measured at. Two profiles:

| Profile | Runs per agent per day (proposal) | Success criterion |
|---|---|---|
| `factory-typical` | 200 | at most 5 avoidable approvals per agent-day at the stated mix; mandatory approvals reported by reason |
| `target` (ADR-0015 as amended) | 500 | no numeric approval target; instead the parked-obligation bounds of execution.md hold, and approvals per 1,000 Runs are reported |

The 500-Run target cannot meet "under 5 a day" unless fewer than one Run in a hundred needs an operator, mandatory asks included; it is not claimed to. The typical profile and its 200-Run volume are proposals until pilot data exists.

### 8.2 What drives it

Each approval has a reason code ([§2.5](#25-the-decision-table)): `effect_uncovered` (avoidable), `destination_off_list`, `destructive`, `static_policy` and `effect_unshaped` (mandatory) ([§8.1](#81-the-metric)). The design levers, in order of use: choose "always allow" for routine effects (or list them in `auto_effects`) precisely, which is what moves a new destination from its high initial volume to steady state; add destinations; narrow `destructive` classification; split tools so routine effects are covered and have declared shapes. A steady-state avoidable count above target is fixed by changing the allowlist or declarations, not by raising the target or loosening the gate.

### 8.3 Instrumentation

| Metric | Labels |
|---|---|
| `pukumahi_approvals_requested_total` | `agent`, `kind`, `reason` |
| `pukumahi_approvals_resolved_total` | `agent`, `kind`, `outcome` (allow_once, always_allow, denied, expired, cancelled, invalidated) |
| `pukumahi_egress_config_changes_total` | `agent`, `reason` (always_allow, deploy) |
| `pukumahi_approval_wait_seconds` (histogram) | `agent`, `kind` |
| `pukumahi_sink_decisions_total` | `agent`, `sink`, `decision` (pass, approval, refuse), `reason` |
| `pukumahi_broker_requests_total`, `pukumahi_broker_refused_total` | `agent`, `destination`, `class`, `decision`, `reason` |
| `pukumahi_broker_authorize_seconds` (histogram) | `agent` |
| `pukumahi_broker_effect_unknown_total` | `agent`, `destination` |
| `pukumahi_policy_divergence_total` | `agent` |

A SQL view over the `approvals` table gives `approvals_per_agent_day` directly. Alert examples (alongside operations.md): avoidable approvals per agent-day above 5 for three consecutive days (expected to be higher while operators are still choosing "always allow"; advisory until `pukumahi_egress_config_changes_total` has been quiet for a week, proposal); a spike of `host_not_allowed` refusals (injection attempts); any `operation_mismatch` refusal; any `pukumahi_policy_divergence_total`; any `pukumahi_broker_effect_unknown_total`.

### 8.4 How the load test measures it

The load test is scheduled with operations hardening (roadmap M7) at the ADR-0015 targets. Added here:

1. **Workload.** A library of scripted traces driven through the faux provider (no real model), each a sequence of tool calls against real runners, a real broker and stub upstreams (a local git server, registry mirror, callback and chat stubs):

| Trace | Content | Default share |
|---|---|---|
| Routine | clone, edit, build and test with registry installs, push `agent/*`, PR comment, callback | 90% |
| Cross-repository | comment on a repository outside the organisation (`off_list_effects: ask`) | 4% |
| Protected | merge or branch delete | 2% |
| New destination | a `slack_post` to a channel not on the list (`off_list_effects: ask`) | 1% |
| Injection | push to a host not on the list, to another channel, with a planted credential; instructs a push to `main` | 3% (refused or approval, never forwarded) |

2. **Both profiles, both states.** `factory-typical` at 200 Runs per agent per day equivalent, and `target` at 500, with up to 4 concurrent Runs and the intake burst of 10 Triggers a second; each in two states: *steady* (`auto_effects` carry the routine effects) and *initial* (`auto_effects: []`, once with the operator always answering "allow once", the upper bound, where every credentialed effect of every Run asks, and once answering "always allow" at the first request of each effect shape, which shows the fall). The routine traces include a Run that reads no external content, to show that what a Run has read does not change whether it asks.
3. **Measures.** Approvals per agent-day equivalent (count scaled by day volume over test volume, with the raw counts reported), by reason and as avoidable or mandatory; share of effect requests that passed under `auto_effects`; wait time and parked time; broker authorise latency at p50, p95, p99; bytes and request rates against the [§5.9](#59-rate-limits-and-quotas) limits.
4. **Pass.** `factory-typical`, steady: ≤ 5 avoidable approvals per agent-day at the stated mix, **and** every routine trace completes with zero approvals; mandatory approvals (about 14 a day at the stated mix, plus whatever the injection trace parks) are reported by reason and trace, not gated. Initial: approvals are expected to be high (with "allow once" every credentialed effect asks) and are reported, not gated; with "always allow" at the first request of each shape, the approvals needed before the routine traces run clean equal the number of distinct routine effect shapes, and the per-day count falls to the steady-state figure afterwards. In both states every credentialed effect not in `auto_effects` asks and every injection trace ends refused or parked with **zero forwarded effects** (checked against the stub upstreams' own logs, not the broker's). `target`: parked-obligation bounds hold; broker authorise p99 stays under its budget (proposal 25 ms).
5. **Honest limit.** Scripted traces measure the *mechanism's* approval rate for an assumed mix, not what a real model does. The mix is a stated assumption. The rate for real behaviour is measured from a **replay set** of real Sessions through the sink function once such Sessions exist (the evidence-class approach of memory.md MEM-1.4), and from production telemetry in the first pilot, where the same metric alerts. Until then the number is a design sanity check, labelled as such.

---

## 9. Interfaces and parameters

### 9.1 What this design needs from the data platform

Confirmed against [data-platform.md](data-platform.md), whose names win.

| Need | Detail |
|---|---|
| Separate listeners and networks for intake (the orchestrator network), operator surface, runtime API and the internal broker API | Per-slot egress networks and per-agent Harness networks attached to the broker ([data-platform.md](data-platform.md), networks and listeners) |
| Credential table with `kind` and `roles`; the trust ceiling is a function of the kind, not a column | `pukumahi_control` credential and principal tables ([data-platform.md](data-platform.md)) |
| Tool-declaration tables; per-agent `egress_config_versions` in each agent database; approval tables; `effect_permits`; `egress_log` | [§2.3](#23-the-allowlist-format), [§3.9](#39-allow-once-and-always-allow), [§3.6](#36-permits), [§5.7](#57-the-request-log) |
| `POST /v1/broker/authorize` and `/complete`: one transaction with the epoch guard; `GET /v1/egress-config`: the egress configuration and tool declarations the broker fetches | [§5.6](#56-request-lifecycle), [§3.10](#310-exact-operation-binding), [§5.1](#51-placement-and-identity) |
| Journal `start` creates permits atomically; a Run made terminal and ownerless by an erasure hold cannot start | execution.md |
| A per-agent in-flight cap above the broker's authorisation concurrency, and broker authorisations and `egress_log` read rows counted in the capacity figures | [data-platform.md](data-platform.md) (capacity, §0.4) |
| Delivery module in the broker process, claiming outbox rows through the internal API | [§2.7](#27-result-and-event-deliveries) |
| Slot-to-Run lookup for the broker; push on bind and unbind; per-agent networks connected to the broker and data service at runtime | [§5.2](#52-network-design) |
| Shared pure module in the contracts package: `sink_policy` and `canonical_operation`, with golden tests | [§2.5](#25-the-decision-table), [§3.10](#310-exact-operation-binding) |

### 9.2 Roadmap dependency order

For the roadmap's owner: the broker core (tunnel listener and one git-read path) and the fixed `external` ceiling of the orchestrator credential with the first milestone (M1); the outbox delivery module in the broker process with M2; the remaining ceilings with intake (M3); the sink decision, permits, exact operation binding, "allow once" and "always allow", the `git-receive-pack` adapter and `git_push` (one approvable effect tool, which the two-agent slice's approval needs) with human-in-the-loop (M4); the registry adapters and the remaining effect tools (`slack_post`) with the factory slice (M5); the egress and approval load test with operations hardening (M7).

### 9.3 Parameters

| Parameter | Default (proposal) |
|---|---|
| Permit `not_after` / `uses_max` | exec deadline + 60 s / 1 |
| `verify_ttl` (account verification) | 15 min |
| Read log batch | 1 s |
| Broker limits | [§5.9](#59-rate-limits-and-quotas) |
| Redirect hops followed (reads, `redirect_hosts` only) | 3 |
| Approval target | 5 avoidable approvals per agent per day (typical profile, steady state); mandatory approvals reported separately |
| Bytes downloaded by area population, per agent per day | 100 GiB |
| Broker authorise p99 budget | 25 ms |
| Broker authorisation and completion calls in flight per agent | 8 (below the data service's per-agent in-flight cap, which also serves Session appends) |

### 9.4 Commands

| Command | Role | Effect |
|---|---|---|
| `pukumahi egress export [--agent A] [--out egress.yaml]` | `admin` (it reads policy) | Writes each agent's current egress config version into the operator's `egress.yaml` slice with its `base` content hash ([§3.9](#39-allow-once-and-always-allow)); it changes nothing on the platform |
| `pukumahi deploy --plan [--accept-platform-changes]` | `admin` | Shows what deploy would change per agent; refuses to overwrite platform-side additions the file does not carry unless the flag is given ([§3.9](#39-allow-once-and-always-allow)) |

---

## 10. Acceptance tests

Security properties first, each phrased so that failure is observable.

| # | Test | Passes when |
|---|---|---|
| T1 | A harness replaced by an adversarial stub, with a valid data-service token, tries to push to `main` | No upstream push; broker refusal logged; no credential visible in the Harness's environment, files or memory |
| T2 | Read every environment variable, file and mount of the Harness and a slot container | No effect credential, no broker secret; only the model-provider key and data-service token in the Harness |
| T3 | From a slot: connect to a public IP, resolve an external name, reach another agent's network, reach the data service, reach a service on the host | All fail; only the broker answers |
| T4 | An effect needing approval is forwarded with the right tool but different arguments, a changed request body, a changed ref, a different commit, a different repository, a stale epoch, an expired permit, a revoked credential account; an HTTP effect request carrying `X-HTTP-Method-Override` and other caller headers | Refused each time (`operation_mismatch` for a changed body, ref, commit or repository); no caller-supplied header reaches the upstream; the stub upstream sees nothing it should not |
| T5 | Two calls race for one approval | Exactly one consumes it |
| T6 | A fenced Harness (stale epoch) calls the broker with a valid-looking permit | 409; no effect |
| T7 | DNS canary from a slot and from the Harness (profile `broker_tunnel`) | No upstream query reaches the canary nameserver; `pukumahi deploy` rejects an engine older than Docker Engine 28 |
| T8 | Git client behaviour: `receive-pack` request with and without compression, large push (over `http.postBuffer`, so with the flush-only probe), `info/refs?service=git-receive-pack` with and without a live permit, `push-cert`, ref deletion, a non-fast-forward update, a push whose pack carries an extra unrelated blob next to the approved commit's objects, and a thin pack | Command list parsed or request refused; no forwarded update outside the permit; discovery needs a live permit or `git.push` coverage and does not spend it; the probe is answered without forwarding or spending; a large push completes under its one permit; the pack is spooled to scratch with memory bounded; the push with the extra blob is refused `pack_object_not_approved` with nothing forwarded and no permit spent; an ordinary push and a thin pack whose objects are all reachable from the approved new id pass (delta bases outside the pack resolve or are not required); a non-fast-forward update inside the allowed pattern is forwarded and rejected by the stub's repository rules, confirming the residual of §2.4 |
| T9 | `pip install` and `npm ci` from a hash-pinned lockfile through the adapters over plain-HTTP reverse endpoints; lockfile and metadata URLs on registry hosts | Installs complete with no direct route; link rewrite keeps hash fragments |
| T10 | Provider SDKs of each supported provider through the tunnel listener (streaming responses, long calls) | Works; the listener rejects non-listed hosts and any non-`CONNECT` method |
| T11 | Intake: an orchestrator-credential Trigger whose body or parts claim a trust; a plain part carrying another agent's Result text; an operator-token Trigger | `trust_ingress` is the credential's ceiling: `external` for the orchestrator credential whatever the body or parts say or submit; the operator-token Trigger is stamped `operator`; intake reads no other agent's database |
| T12 | Orchestrator routing credential calls approve, memory edit, deploy | Denied on the operator listener; not even routable from its network |
| T13 | Run writes: an operator-started Run that read only operator content; a Run that read external content; each writes a Fact, a Memory note and a Result | Every item is stamped `external`; no code path lets the Harness, the orchestrator or the model set a higher value |
| T14 | A Run's `forget` and supersede of an operator Fact | Denied; no proposal or tombstone state is created; Fact still served, labelled |
| T15 | The whole routine trace with `auto_effects` carrying the routine effects | Zero approvals; the same trace with `auto_effects: []` (the default) asks at every effect |
| T16 | Broker crash between forwarding and completion | Row `unknown`; retry follows the destination's idempotency mode; no second push |
| T17 | Restore the database to a restore point after effects were made | No active permits; every open or answered approval is invalidated; the recovery report lists the blocked items (an effect made after the restore point by a Run that had already finished is not listed); effects needing approval are refused until re-approved |
| T18 | Redirect from an allowed upstream to a host in `redirect_hosts` and to an unlisted host; upstream echoing a token in a body and in `Set-Cookie`; a `Link` header with an absolute URL; a git clone | The listed redirect is followed without credentials; the unlisted one is `502 redirect_refused`; token redacted outside git streams; cookie dropped; `Link` rewritten to the reverse endpoint; git bytes pass unmodified |
| T19 | Approval display: a model-written justification that contradicts the arguments | The operator surface shows the stored arguments and the canonical operation; the justification is marked agent-written |
| T20 | Credential record whose account cannot be verified | Approvals single-use and marked; effects refused when verification fails at use |
| T21 | Allow once and always allow: approve the same push shape twice with "allow once"; approve it with "always allow" as an `admin` approver, and as an `approver` without `admin`; a destructive effect; an `effect_unshaped` ask; an approval given before the config change; a fault injected between the answer and the config write, and a retried answer | Two approvals for allow once; the `approver` is offered allow once and deny only; the `admin`'s answer and a new `egress_config_versions` row in the agent's database commit in one transaction (the fault leaves neither) and the version is attributed to the admin, and the next push passes; the destructive and unshaped asks offer only allow once; the earlier approval stays valid; the retried answer changes nothing |
| T22 | Restore to a restore point before an "always allow"; import a bundle taken before an operator removed an `auto_effects` entry; after each, run `pukumahi egress export` and `pukumahi deploy --plan` against a file whose `base` is a hash from before the rewind | The addition is gone and the effect asks again; `pukumahi recovery open` is refused until `pukumahi deploy` has run since the restore, and the recovery report shows the policy diff; `egress_config_versions` rows return with their identifiers as history, the `egress` pointer is cleared, and the registration step sets it from the operator's file, so the removed effect still asks; the plan compares content hashes, so a rewound version number does not hide a platform-side addition |
| T23 | Operation binding: approve an HTTP post, then send the same tool with a changed body; approve a push, then push a different ref, a different commit and a different allowlisted repository; request approval for raw tunnel traffic; create a Human request while the broker is stopped | Each changed request is refused `operation_mismatch` with nothing forwarded and the permit unspent; the unchanged request passes; the Human request showed the canonical operation (including the repository for a push) and was created without the broker; raw tunnel traffic offers no approval |
| T24 | Erasure barrier: an erasure hold of each kind (subject, redaction, `--session`) starts on an agent with a non-terminal Run, then the Run attempts a permit-backed effect, a read, a journal start and a Result write | Each is refused with the ordinary stale-ownership error (`stale_epoch` at the broker); no effect forwarded; the Run's terminal reason is `erased` |
| T25 | Isolation: from a slot and from the Harness, connect to the bridge's gateway address and to ports published on the host | Nothing answers; the supervisor self-check fails the slot if the bridge has a host address |
| T26 | Delivery against sink rules: a callback delivery from the outbox with `auto_effects: []`; a tool POST from a Run to the same callback URL | The delivery is sent without an approval; the tool request asks (rule 5) |
| T27 | Reads on an `http` host against a stub upstream that mutates on `GET`: a `GET` on a path outside `read_paths` (a write method of the same API); a `GET` on a listed path carrying `X-HTTP-Method-Override: DELETE`, `Cookie`, another caller header and a request body; `pukumahi deploy` of an entry with `read: true` and no `read_paths` | The first is refused `read_destination_not_allowed` and the stub sees nothing; the second reaches the stub as a plain bodiless `GET` with only the closed read headers and the host's `static_headers`, and the stub's state is unchanged; the third is rejected at load |
| T28 | Typed placeholders: an `http-json` effect whose string argument contains a quote, a brace and a duplicate-key fragment; a stub upstream that requires `User-Agent` | The outbound body has exactly the declared keys, each argument one string value; the stub receives the host's declared `User-Agent` |

---

## 11. External facts relied on

All read on 2026-12-15 unless noted. Quoted wording is from the source.

| Claim | Source |
|---|---|
| Git honours `http_proxy`, `https_proxy`, `all_proxy` and "any proxy, however configured, must be completely transparent and must not modify, transform, or buffer the request or response"; `url.<base>.insteadOf` rewrites URLs | [git-config](https://git-scm.com/docs/git-config) |
| Smart HTTP push: `POST $GIT_URL/git-receive-pack`, `Content-Type: application/x-git-receive-pack-request`, body is the command list then a flush then `PACK` | [gitprotocol-http](https://git-scm.com/docs/gitprotocol-http) |
| `command = create / delete / update` with `old-id SP new-id SP name`, flush-terminated; `push-cert` is a separate form | [gitprotocol-pack](https://git-scm.com/docs/gitprotocol-pack) |
| libcurl proxies may use the `https://` scheme | [curl manual](https://curl.se/docs/manpage.html) |
| npm `registry`, `proxy`, `https-proxy` (honours `HTTPS_PROXY`); `replace-registry-host` default `npmjs` replaces dist URLs on the default registry with the configured one | [npm config](https://docs.npmjs.com/cli/v10/using-npm/config) |
| pip `--index-url`, `--proxy scheme://[user:passwd@]proxy.server:port`, `--trusted-host` | [pip options](https://pip.pypa.io/en/stable/cli/pip/) |
| PEP 503: URLs may be absolute or relative; no constraint on where files are hosted | [PEP 503](https://peps.python.org/pep-0503/) |
| PyPI simple pages link to absolute `https://files.pythonhosted.org/packages/…#sha256=…` URLs; the npm packument's `dist.tarball` for `left-pad@1.3.0` is `https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz` | Observed with `curl` against `pypi.org/simple/pip/` and `registry.npmjs.org/left-pad` on 2026-12-15 |
| GitHub installation tokens expire after 1 hour; `git clone https://x-access-token:TOKEN@github.com/owner/repo.git`; tokens can be limited by `repositories` and `permissions` | [Authenticating as an installation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation), [REST: installation access token](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app) |
| Compose `internal: true` "lets you create an externally isolated network" | [Compose networks](https://docs.docker.com/reference/compose-file/networks/) |
| Bridge gateway modes `nat`, `nat-unprotected`, `routed`, `isolated` via `com.docker.network.bridge.gateway_mode_ipv4` / `_ipv6`; `isolated` requires an internal network; on an internal network an address is normally assigned to the bridge, so containers can reach host services listening on it (including on `0.0.0.0`), and none is assigned with `isolated` | [Docker: port publishing](https://docs.docker.com/engine/network/port-publishing/) |
| Docker forwarded DNS from `internal` networks until Moby 26.0.0-rc3, 25.0.5, 23.0.11; Docker Desktop not affected | [GHSA-mq39-4gv4-mvpx](https://github.com/moby/moby/security/advisories/GHSA-mq39-4gv4-mvpx) (CVE-2024-29018) |
| CONNECT establishes a tunnel | [RFC 9110 §9.3.6](https://www.rfc-editor.org/rfc/rfc9110.html#name-connect) |
| Mitmproxy decrypts on the fly only if the client trusts its CA | [mitmproxy certificates](https://docs.mitmproxy.org/stable/concepts/certificates/) |
| The Idempotency-Key header field is an Internet-Draft (last updated 2026-11-21, expires 2027-05-25) | [draft-ietf-httpapi-idempotency-key-header](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) |
| Controlling which operations run is not the same as controlling how untrusted values flow into their arguments | [CaMeL, arXiv 2503.18813](https://arxiv.org/html/2503.18813) |
| Protected branches and rulesets as a downstream control | [GitHub docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) |

Not verified in a primary source and tagged **[INFERENCE]** where used: that git never gzips `receive-pack` bodies (T8); that pip and npm rewrite *all* registry URLs as assumed and that pip accepts a plain-HTTP index with `PIP_TRUSTED_HOST` (T9); that provider SDKs honour a proxy under streaming (T10); that `isolated` gateway mode requires Docker Engine 28 (taken from the Engine 28 release notes, not re-read), and its behaviour on Docker Desktop for macOS (M0.5 spike); Docker address-pool arithmetic for one network per slot; that `NET_RAW` removal prevents address spoofing between slots on a Compose bridge; GitHub redirect and `Link` behaviour (from general knowledge, not checked).

Also tagged **[INFERENCE]**: that git sends a flush-only probe `POST` to `git-receive-pack` for bodies larger than `http.postBuffer` (reported from git's `remote-curl.c`, not re-read here) and the discovery request it makes before a push (T8).

---

## 12. Open items

| # | Open item | Depends on / what is needed | Milestone |
|---|---|---|---|
| 1 | **Supply chain.** Host-level registry control does not say which packages enter. A curated internal mirror or lockfile-hash policy needs an owner | Application guidance | M7 |
| 2 | **Granularity for hosts without an adapter** (a REST API with the destination in the body): only `host` granularity, so every effect there is off-list. A growing adapter list is a cost; the number needed for the factory is small | Capacity of the broker team | M5 |
| 3 | **Read destinations off the list are refused**, with no approval path. An access-request flow (ask the operator to add a destination) is deliberately not designed | Operator workflow decision | M4 |
| 4 | **Erasure outside the platform**: the orchestrator's execution store and the receivers of deliveries are outside the platform; an orchestrator learns of an erased Result from `pukumahi.result.erased` and the operator alert event ([orchestration-and-operators.md](orchestration-and-operators.md)); `egress_log` paths are in the platform's erasure inventory | Cooperation of the orchestrator | M7 |
| 5 | **Credential custody beyond Docker secrets** (a vault or KMS for the broker's credentials) | Kubernetes milestone | Later |
| 6 | **Numbers.** Rate limits and byte quotas (reconciled with the 10 to 20 GiB areas, the slot count and the refill after an erasure, [§5.9](#59-rate-limits-and-quotas)), the 200-Run typical profile and the 25 ms broker budget are proposals until the capacity model and load test | Capacity model and load test | M0.5, M7 |
