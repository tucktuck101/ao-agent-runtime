# Trust, approval and egress

Design for how an always-on agent decides what it may send where, who must approve, how trust crosses agents, and how credentialed network effects are enforced when the runtime itself is untrusted. It closes the round-1 trust findings and the round-2 findings FB2-01 to FB2-04 and CX2-02 under [ADR-0015](../adr/0015-load-target-team-tier-external-orchestration.md) and the maintainer decisions listed in [§0.2](#02-adopted-decisions), which are recorded in [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md) and [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md). Terms in **bold** are defined in [GLOSSARY.md](../../GLOSSARY.md); terms new to this document are defined in [§0.4](#04-new-terms). Round-1 conditions are those recorded in the [rebuttal ledger](../reviews/rebuttal-ledger.md); round-2 findings are in [codex-critique-2.md](../reviews/codex-critique-2.md) (CX2-) and [fable-critique-2.md](../reviews/fable-critique-2.md) (FB2-).

Nothing here is implemented. Names of tables, endpoints, files and metrics are indicative; the owner of each component finalises them in code. Numbers marked *proposal* are defaults to be confirmed by the capacity model and the load test. External facts were checked against the sources in [§11](#11-external-facts-relied-on); statements not checked against a primary source are tagged **[INFERENCE]** and are named acceptance tests in [§10](#10-acceptance-tests).

Companion designs: [execution.md](execution.md) (tool runner, journal, Parked runs), [memory.md](memory.md) (provenance capture, confidentiality, deletion), [operations.md](operations.md) (scrubbing, MCP declarations, PKI, credentials), [orchestration-and-operators.md](orchestration-and-operators.md) (Results and attestations on the wire, operator principals, Human requests) and [data-platform.md](data-platform.md) (topology A: one data service routing by agent credential, one Postgres with a database per agent behind a pooler; what this design needs from it is in [§9.1](#91-what-this-design-needs-from-the-data-platform)).

## Contents

0. [Scope, premises and vocabulary](#0-scope-premises-and-vocabulary)
1. [Provenance model](#1-provenance-model)
2. [Sink gating](#2-sink-gating)
3. [Approvals and their binding](#3-approvals-and-their-binding)
4. [Trust across agents](#4-trust-across-agents)
5. [The egress broker](#5-the-egress-broker)
6. [MCP servers](#6-mcp-servers)
7. [Memory implications](#7-memory-implications)
8. [Approval volume: metric and load test](#8-approval-volume-metric-and-load-test)
9. [Interfaces, edits to other documents, parameters](#9-interfaces-edits-to-other-documents-parameters)
10. [Acceptance tests](#10-acceptance-tests)
11. [External facts relied on](#11-external-facts-relied-on)
12. [Findings closed](#12-findings-closed)
13. [Decisions applied and remaining open items](#13-decisions-applied-and-remaining-open-items)

---

## 0. Scope, premises and vocabulary

### 0.1 What this document owns

| § | Area | Not owned here |
|---|---|---|
| 1 | What provenance is stamped, by whom, and the Run-level *exposure* derived from it | Capture of per-entry provenance in Memory items (memory.md MEM-8.1, which this design reuses) |
| 2 | Destination allowlists, effect classes with egress, the sink decision table, Channel deliveries and Outcome reports as sinks | Delivery policy per Outcome kind ([orchestration-and-operators.md §4.10](orchestration-and-operators.md#410-relation-to-human-notification-policy)); intake rules ([orchestration-and-operators.md §2](orchestration-and-operators.md#2-trigger-api), [execution.md §4.4](execution.md#44-bounded-queue-rejection-ttl-schedule-firings-fb-22)) |
| 3 | What an approval binds, who enforces it, argument display, immutable file snapshots, "allow once" and "always allow" | The Human-request state machine and Parked runs ([execution.md §6](execution.md#6-parked-runs)); who may approve ([orchestration-and-operators.md §8](orchestration-and-operators.md#8-operators-service-credentials-and-relays)) |
| 4 | Ceilings per ingress credential, the minimum rule, what the attestation's trust claim means and who holds its key, credential separation | The attestation's wire format and its verification at intake ([orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents)); principals and relays ([§8 there](orchestration-and-operators.md#8-operators-service-credentials-and-relays)) |
| 5 | The egress broker, its credential store, request log, journal and idempotency interplay, failure modes | Postgres topology, backup and restore ([data-platform.md](data-platform.md)) |
| 6 | Sandboxed stdio MCP servers, brokered remote MCP servers, declaration binding | The declaration record and definition hash (operations.md §5, which this design extends) |
| 7 | How Memory shows and restricts external-derived content | Memory schema and deletion (memory.md) |
| 8 | The approvals-per-agent-per-day metric and how the load test measures it | The load test harness itself (roadmap M7) |

### 0.2 Adopted decisions

Items 1 to 4 were taken by the maintainer after the second review and are adopted here without change. Items 5 to 7 are later decisions that refine them and win where they differ.

1. **Trust model A.** Provenance is stamped on every Session entry everywhere, but low trust does not by itself block a tool. Gating happens at **sinks**: per-agent operator allowlists of destinations (orchestrator callback, git organisation, Slack channel, registries). Reads from allowlisted sources pass. Every credentialed action that is not listed in the destination's `auto_effects` asks for human approval, whether or not the Run has seen external content; sending to a destination that is not on the allowlist is refused or asked per [§2.2](#22-two-layers-reachable-hosts-and-destination-entries). External-derived Memory is labelled and quoted as data, not hidden. Approvals per agent per day (target: under 5 in steady state) is a design metric measured in the load test. This replaces the scalar effective-trust taint (FB2-01).
2. **Trust across agents.** A trust ceiling per ingress credential (the orchestrator defaults to `external`). Outcomes carry provenance and a maximum trust signed by the producing agent's data platform. The receiver takes the minimum of the signed trust and the forwarding credential's ceiling. Triggers can only declare lower trust. The orchestrator's routing credential is separate from operator authority (CX2-02, FB2-02).
3. **Egress and credentials.** An egress proxy with a credential broker, part of the data platform. The tool runner's only network route is the broker, which allows only per-agent allowlisted destinations. Credentials are injected by the broker; neither the tool runner nor the Harness holds effect credentials (the Harness keeps only its model-provider key and data-service token). The broker refuses credentialed effects that need approval unless a matching consumed approval exists; reads from allowlisted sources pass; every request is logged against the Run. stdio MCP servers run in their own sandboxed containers under the same egress rule; remote MCP servers are reached through the broker. ADR-0008 is reworded to "no general internet access" ([ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md); FB2-03, FB2-04).
4. **Topology A.** One data service routing by agent credential; one Postgres with a database per agent behind a pooler.
5. **`auto_effects` is empty by default; every credentialed action not in it asks.** It is configurable per destination, but until an operator chooses otherwise every credentialed action asks for human approval, regardless of whether the Run has seen external content (exposure no longer decides whether to ask). The approval offers "allow once" (the intended default: one permit) or "always allow", which adds that effect to the destination's `auto_effects` in the operator-owned egress config, a versioned, audited change made by the approving operator principal. "Always allow" is never offered for classes in `egress.always_allow_forbidden` (default `[destructive]`), and a relay can only allow once ([§3.9](#39-allow-once-and-always-allow)). Approvals will be higher at first and fall as operators choose "always allow" ([§8](#8-approval-volume-metric-and-load-test)).
6. **Technical decisions taken during integration.** The `CONNECT` request line on the isolated internal network is cleartext, an accepted exception to "TLS on every connection" (the TLS inside the tunnel is end to end; [§5.2](#52-network-design)). The default Harness route profile is `broker_tunnel` ([§5.11](#511-harness-egress-confinement)).
7. **Inbound Channels.** Webhook-style sources run as adapters in the ingress gateway, with signing secrets held by the platform; polling sources run as connector containers beside the gateway, with credentials from the broker, submitting Triggers through an ingress credential with a ceiling ([data-platform.md §3](data-platform.md#3-ingress-separation)). The Harness has no inbound Channel.

Already adopted earlier and relied on: the tool runner is Docker-only with no network by default and no credentials (decision 6, execution.md §1); approvals are answered only through an operator surface whose credentials the runtime never holds (decision 5, FB-02); secrets are scrubbed before the model sees them and before storage (decision 8, operations.md §4); declarations are operator-owned and bound to a definition hash (operations.md §5).

### 0.3 Threat model

| # | Adversary | Capability assumed | Defended here |
|---|---|---|---|
| A1 | **Content adversary** (prompt injection) | Controls text the model reads: issues, mail, web pages, repository files, MCP results, Memory it planted earlier. Cannot run code outside the model's tool calls | Yes. Sink gating, approvals, quoting, exposure |
| A2 | **Untrusted runtime** | A bug or compromise in the Harness process or an Extension: arbitrary code in the Harness container, holding the model-provider key and data-service token | Partly, by design: effect credentials and approval consumption sit outside the Harness ([§0.5](#05-what-a-compromised-harness-can-and-cannot-do)) |
| A3 | **Compromised tool runner** | Arbitrary code as the slot's tool uid, including attacker-chosen credentials and URLs inside a command | Yes: no credentials, one route (the broker), per-request authorisation |
| A4 | **Hostile or drifting MCP server** | A stdio or remote server returns hostile results or changes its tool definitions | Yes: sandbox, pins, hashes, brokered egress |
| A5 | **Compromised orchestrator credential** | Can submit Triggers and read Outcomes as the routing credential | Yes: ceiling, no approval or deploy authority |
| A6 | **Malicious operator, compromised data platform, host or kernel** | Full control | No. The data platform and the operator surface are the trusted computing base ([§0.5](#05-what-a-compromised-harness-can-and-cannot-do)) |

The orchestrator itself is *inside* the trusted computing base for routing (it decides which agent sees which Trigger and holds routing credentials for all agents) but *outside* it for content and authority: it can cause work at the credential's ceiling and read Outcomes, nothing more ([§4.6](#46-credential-separation-and-the-orchestrators-place)).

### 0.4 New terms

The glossary carries **Exposure**, **Sink**, **Broker**, **Destination allowlist**, **Permit**, **Ceiling** and **Attestation**; the other terms are used in this document.

| Term | Meaning |
|---|---|
| **Exposure** | A per-Run, monotone, server-derived level: the lowest **Trust level** among everything the data platform delivered to the Run (the Work item's ingress trust, broker responses, Memory reads, bound workspace areas). It never removes a tool and never decides whether a credentialed action asks (that is `auto_effects`, [§2.5](#25-the-decision-table)); it is recorded and governs Memory labelling, the `forget` rule and attestation trust. It replaces the effective-trust taint |
| **Sink** | Any place where data or effects leave the agent's boundary: a broker request, a Channel delivery, an Outcome report, a Human-request notification |
| **Egress broker** (**broker**) | The data-platform component that is the only network route of the tool runner and MCP hosts, holds all effect credentials, injects them, and enforces sink rules per request |
| **Destination entry** | One operator-declared destination identifier for an agent (a git organisation, a Slack channel, a callback path) with the effects that need no approval |
| **Effect request** | A broker request whose class is `external` or `destructive` (not `read`) |
| **Permit** | A short-lived, scoped, server-side record created when a journal `start` consumes an approval. The broker allows an effect request that needs approval only against an active permit |
| **Ceiling** | The highest **Trust level** an ingress credential may stamp |
| **Attestation** | A signature by the producing agent's data platform over a Result's trust, exposure sources and content digests, which the agent's runtime cannot produce. Its wire format and verification at intake are in [orchestration-and-operators.md §6](orchestration-and-operators.md#6-trust-across-agents); this document defines what its trust claim means and who holds the key ([§4.4](#44-the-attestation), [§4.5](#45-key-management-in-the-data-platform)) |

### 0.5 What a compromised Harness can and cannot do

This table is the reason approvals and credentials moved out of the Harness (FB2-04). It states what the design guarantees against A2. "Cannot" rows are acceptance tests T1 to T6.

| Capability | Compromised Harness |
|---|---|
| Hold or read an effect credential (git, registry, Slack, MCP tokens) | **Cannot.** It holds the model-provider key and its data-service token only |
| Perform an effect on an allowlisted destination within that entry's `auto_effects` | **Can.** That is what the allowlist authorises. Keep entries narrow ([§2.3](#23-the-allowlist-format)) |
| Perform an effect that needs approval without one | **Cannot.** The broker needs a permit; a permit exists only after the data platform consumed an answered approval bound to the call's argument hash |
| Widen a permit, or obtain one for different arguments | **Cannot.** Scope comes from the operator's declaration, not from the request; the hash must match |
| Answer or forge an approval | **Cannot.** Answers need operator credentials it never holds |
| Hide that the Run saw external content | **Cannot**, for content that reached the Run through ingress, the broker, Memory reads or a labelled workspace area: exposure is derived where the platform observes it ([§1.4](#14-exposure)). Extension code is trusted in-process code and outside this guarantee ([ADR-0018](../adr/0018-one-data-platform-per-factory.md)), but under the default route profile it has no network route except the broker's either |
| Sign provenance, raise a ceiling, edit the egress policy or declarations | **Cannot.** Keys and policy are held by the data platform and the operator |
| Reach a host not on the network allowlist | **Cannot**, when the Harness runs with the default route profile `broker_tunnel` ([§5.11](#511-harness-egress-confinement)). With `direct` it can reach any host but still holds no effect credential |
| Exfiltrate the agent's own data | **Can**, to any allowlisted sink within `auto_effects`, to the model provider, and (profile `direct` only) anywhere. This is the residual risk; it is why allowlists are per agent and narrow |
| Spend the model budget | **Can**, up to the provider-side limits and the reservation caps (operations.md §1) |

---

## 1. Provenance model

### 1.1 What is stamped

| Object | Stamp | Section |
|---|---|---|
| **Session** entry | `origin` (kind, source reference, ingress source and credential, work item, run, `trust_at_ingress`, context pointer, Memory read ids): the structure in memory.md MEM-8.1, unchanged | [§1.2](#12-who-stamps-what) |
| Work item | `ingress_envelope` (credential id, `trust_ceiling`, `declared_trust`, verified upstream tokens, resulting `trust_in`) | [§4.3](#43-intake-stamping-and-the-minimum-rule) |
| Run | `exposure` (level, sources, first marked at) | [§1.4](#14-exposure) |
| Memory item (Fact, Observation, Run note) | `trust`, derived from its sources and capped by the Work item's ceiling (memory.md MEM-8.1) | [§7](#7-memory-implications) |
| Objective checklist entry | the writer's provenance (memory.md MEM-8.3), unchanged: entries are rendered as labelled data blocks, never as instructions | [§7.7](#77-objective-checklists-and-objective-creation) |
| Broker request | Run, epoch, journal key, destination entry, class, decision and reason, permit | [§5.7](#57-the-request-log) |
| Outcome (in the Result) | `trust` (the maximum trust) and an exposure summary in the signed attestation | [§4.4](#44-the-attestation) |

### 1.2 Who stamps what

The runtime is untrusted (A2), so each field has one authoritative stamper. The Harness may only **lower** trust or **raise** exposure; every stamp it supplies is clamped by the platform.

| Field | Authority | The Harness's part |
|---|---|---|
| Ingress trust, ceiling, credential, source, declared trust, upstream token verification | Data service at intake, from the authenticated credential | None |
| `origin.kind` for `operator_input`, `user_message`, `channel_inbound`, `schedule`, `import` | Data service, from the Work item row | None |
| `trust_at_ingress` of a `tool_result` | Data service: `min(declared result_trust, Harness stamp)` where the declared value is looked up by `(server, tool, definition_hash)` in the operator's declarations (operations.md §5.2). An undeclared tool is `external` | Names the tool; may stamp lower |
| Exposure from a broker response | Broker, through the data service, in the same transaction as the request log row ([§5.6](#56-request-lifecycle)) | None |
| Exposure from a Memory read | Data service, because it serves the read. The `trust_floor` and `seen_external` that Memory keeps per Run (memory.md MEM-8.2) are the Memory component of exposure, which the data service folds into `exposure_marks` | None |
| Exposure from a workspace area | Data service at `bind`, from the operator's area labels (execution.md §2.2) | Names the area it binds |
| `model_output` context pointers (`context_head_seq`, `memory_read_ids`) | Reported by the Harness, recorded by the data service, used for per-item Memory derivation only | Reports; **never used for exposure** ([§1.4](#14-exposure)) |
| Outcome `max_trust` and token | Data service, signing with a key the Harness never holds | None |

Consequence: a lying Harness can understate the *context pointer* of an entry, which can make a derived Fact look less tainted in Memory, but it cannot reduce the Run's exposure, because exposure is the union of what the platform itself delivered, not what the Harness says it used.

### 1.3 Trust levels and the minimum algebra

Levels, ordered: `operator > user > external`. `system` is used only for static text the data service writes (execution.md §6.4) and compares as `operator`. All combination is `min`; nothing in the system computes a `max` except the credential ceiling check (a stamp may not exceed it).

Meaning of each level is as in the glossary's **Trust level** and [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md): `operator` is the people who own the deployment, `user` is an authenticated person using a Channel, `external` is everything else (mail, issues, webhooks, fetched pages, repository content, other agents' output by default).

What changes is what the level *does*: nothing about tool availability. It feeds three places only: the Run's exposure ([§1.4](#14-exposure)), Memory labelling and quoting ([§7](#7-memory-implications)), and the cross-agent minimum ([§4](#4-trust-across-agents)).

### 1.4 Exposure

**Definition.** `exposure(run)` is a pair `(level, sources)`. `level` is the minimum `trust` of every item in the Run's *delivered set*; `sources` is a bounded list (at most 8, deduplicated by kind and reference) of the items that last lowered it.

The **delivered set** is everything the data platform itself handed to or recorded for the Run:

1. the Work item's `trust_in` ([§4.3](#43-intake-stamping-and-the-minimum-rule));
2. every Memory item returned to the Run by the briefing, `recall`, `search_sessions` or `reflect` (the Memory component: memory.md MEM-8.2's `trust_floor` and `seen_external`);
3. every broker response whose destination is declared `result_trust: external` (the default for any destination and any registry, unless the operator declares otherwise);
4. every `tool_result` whose declared `result_trust` is below `operator`, for tools that do not use the broker (Harness-side domain tools);
5. every workspace area bound for the Run whose label is below `operator`. An area that has ever received a fetched checkout is `external` unless the operator labels it otherwise.

**Properties.**

- **Monotone.** Within a Run it only goes down. It is stored as `exposure_marks(run_id, seq, kind, source_ref, level, at)` plus a cached minimum on the Work item.
- **Server-derived, not reported.** Items 1 to 5 are all observed by the data service or the broker. The Harness cannot lower exposure. It may add a mark (`mark_exposure(source)`, to be conservative); the platform takes the minimum.
- **It never changes tool availability.** The tool list of a Run is fixed per Run, as FB-26 recommended; this keeps prompt caching stable and removes mid-Run policy changes.
- **It is allowed to saturate.** A Run that checks out a repository is exposed from the first `bind`. This is harmless by construction: exposure does not decide whether a credentialed action asks (every one not in `auto_effects` asks, for a clean Run as much as an exposed one), and it does not gate Outcome reports to the allowlisted callback. FB2-01's failure scenario (every Outcome delivery an approval, Memory hidden from every reporting Run) cannot occur, because Outcome reports go to an allowlisted callback ([§2.7](#27-channel-deliveries-and-outcome-reports)) and Memory is shown quoted ([§7](#7-memory-implications)).
- **Exposed flag.** A Run counts as **exposed** when `level < trust.gate_below`; the default is `user`, so `external` sets it. An operator who also distrusts `user` input (public chat) sets `gate_below: operator`. The flag labels what the Run writes to Memory ([§7.4](#74-writing)), is shown to approvers, and feeds metrics; it is not an input to the credentialed-action decision. This setting is operator-owned.

**Where exposure is read:** Memory labelling and quoting ([§7](#7-memory-implications)), the `forget` rule ([§7.5](#75-forget-restrictions)), Outcome signing ([§4.4](#44-the-attestation)), and the approval request text ("why this needs approval" and what the Run has seen). It is not read to decide whether a credentialed action asks, on or off the allowlist.

### 1.5 How the model sees provenance

- External content is placed in delimited **data blocks** ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md)). The block delimiter carries a per-Run random nonce stated in the situation block (the latest message, which already changes every call), not in the stable system prompt, so prompt caching of the prefix is unaffected. Delimiters reduce but do not eliminate injection; this is stated, not claimed away **[INFERENCE: effect size is an eval question]**.
- The situation block states the Run's exposure level and the one-line consequence ("every credentialed effect that is not in the destination's `auto_effects` will ask an operator").
- Memory items carry their trust label; external-derived items are quoted ([§7.2](#72-rendering)).

### 1.6 Invariants

| # | Invariant | Enforced by |
|---|---|---|
| T-I1 | No exposure value, trust stamp or ceiling used in a decision comes from a Harness-supplied field unless it can only make the decision stricter | Data service clamps; contract tests |
| T-I2 | Exposure is monotone within a Run and is computed from items the platform delivered | `exposure_marks` append-only |
| T-I3 | Exposure never changes which tools a Run may call | Tool list fixed at Run start |
| T-I4 | The Harness, tool runner and MCP hosts hold no effect credential | Secret inventory ([§5.5](#55-credential-store-and-injection)), tests T1 to T3 |
| T-I5 | A credentialed effect that needs approval is forwarded only against an active permit | Broker ([§5.6](#56-request-lifecycle)) |
| T-I6 | A signed `max_trust` is never higher than the Run's exposure-derived trust | Signing in the data service |

---

## 2. Sink gating

### 2.1 What is a sink

| # | Sink | Who sends | Passes through |
|---|---|---|---|
| S1 | Network requests of class-R processes (`git`, `pip`, `npm`, `curl` in the runner) | Tool runner slot | Broker |
| S2 | Harness-side tool effects (remote MCP calls, Extension tools that call out, Slack or mail send tools) | Harness | Broker (the Harness has no other effect route) |
| S3 | **Channel deliveries** to people and systems | Delivery worker (data platform); the Harness sends none itself | Broker |
| S4 | **Outcome reports** (callback to the orchestrator, notification) | Delivery worker | Broker |
| S5 | Human-request notifications to approvers | Delivery worker | Broker; recipients are operator-configured approver destinations |

The model provider and the data service are not sinks in this sense: prompts go to the provider by design, and the data service is the platform. Their routes are fixed by [§5.11](#511-harness-egress-confinement).

**Not sinks, and stricter than any sink rule:** creating an Objective, promoting a Memory item and installing a skill bind the agent's future behaviour rather than move data out. A Run-created Objective is `proposed` and needs an operator's `objective_proposal` approval bound to its content, whatever the Run's exposure (memory.md MEM-8.3); this document adds no weaker rule.

### 2.2 Two layers: reachable hosts and destination entries

- **Layer 1, network (hard wall).** The operator lists the **hosts** the broker may reach for an agent (`github.com`, `registry.npmjs.org`, the orchestrator, `slack.com`, a private registry). A request to any other host is refused outright. There is no approval path, because widening it is a deployment change, not a Run's decision.
- **Layer 2, destinations (the allowlist the maintainer's decision names).** Inside a reachable host, the operator lists **destination entries**: identifiers such as a git organisation prefix, a callback path, a Slack channel. Each entry says what may be read and which effects need no approval (`auto_effects`).

An effect to an identifier that matches no entry (a different organisation on a reachable host, another Slack channel) is "sending elsewhere". It is never covered by `auto_effects`. For a host the operator has marked `off_list_effects: ask` it needs approval, whatever the Run's exposure; otherwise it is refused (default `refuse`, fail closed). The Run's exposure sources are shown to the approver.

### 2.3 The allowlist format

Operator-owned file `egress.yaml`, loaded into the data platform by `ao deploy` with an audit row, like `grants.yaml` and `tool-declarations.yaml`. The Harness, the runner and `agent.yaml` can neither read secrets from it nor write it. The hash of each host record and destination entry, **excluding its `auto_effects` list**, is part of every approval's effect identity ([§3.3](#33-account-and-deployment-identity)): the list decides whether an effect asks, not what the effect is, so adding to it never invalidates an approval already given. Every destination starts with `auto_effects: []`; an operator, or an approver choosing "always allow" ([§3.9](#39-allow-once-and-always-allow)), adds to it. Indicative shape:

```yaml
version: 1

credentials:                         # records only; secret values are mounted in the broker container
  gh-factory:
    kind: github_app                 # github_app | static_token | basic
    secrets: { private_key: ao_gh_app_key }   # Docker secret names, never values
    app_id: 123456
    installation_id: 7890123
    account: { kind: github_org, id: 9988776, login: acme }   # the immutable id is what approvals bind (§3.3)
    verify: whoami                   # how the broker establishes the account at load and rotation
  slack-bot:
    kind: static_token
    secrets: { token: ao_slack_bot_token }
    account: { kind: slack_team, id: T0123ABCD }
    verify: auth.test

hosts:                               # layer 1
  github:
    upstream: https://github.com
    adapter: git-smart-http          # also serves REST through a second host entry
    credential: gh-factory
    mode: reverse                    # reverse | tunnel (tunnel: no credential, no inspection)
    off_list_effects: refuse         # refuse | ask
  github-api:
    upstream: https://api.github.com
    adapter: http
    credential: gh-factory
    mode: reverse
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
        auto_effects:
          - { verb: http.post, path: "^/repos/acme/[^/]+/(issues|pulls)/\\d+/comments$" }
      - id: factory-callback
        host: orchestrator
        match: { path_prefix: "/webhook/factory-coder/" }
        role: outcome_callback       # a registered callback's URL must fall under such an entry (§2.7); the role itself authorises the report (rule 9)
      - id: factory-slack
        host: slack
        match: { json_field: { pointer: "/channel", values: ["C0FACTORY1"] } }
        role: channel
        auto_effects: [ { verb: http.post, path: "^/chat\\.postMessage$" } ]
      - id: registries
        host: npmjs
        read: true
```

Schema rules, enforced when `ao deploy` loads the file (reject, not warn):

- `auto_effects` is empty unless the operator lists effects in it or an approver chooses "always allow" ([§3.9](#39-allow-once-and-always-allow)). It lists effects of class `external`. A destructive verb (`git.push_delete`, `http.delete`, anything matched by a `classify` rule as destructive) is rejected by the schema unless the operator has emptied `egress.always_allow_forbidden` (shipped default `[destructive]`, which forbids both "always allow" and a hand-written entry for the class); even then the static policy `destructive: always` still asks ([§2.5](#25-the-decision-table)).
- `match` kinds are `path_prefix` (anchored; the broker normalises the path, rejects `..`, encoded slashes and duplicate slashes before matching), `json_field` (a JSON Pointer into a request body of at most 1 MiB with an allowed value list), and `host` (the whole host is one destination; stated as coarse in the entry's audit view). A host reached through a protocol the broker has no adapter for can only be matched at `host` granularity ([§5.4](#54-protocol-adapters)).
- Every `credential` must name a record whose `account` the broker can verify; an unverifiable record is accepted only with `verify: none`, which makes all its approvals single-use and marks them "account unverified" ([§3.3](#33-account-and-deployment-identity)).
- `off_list_effects: ask` is allowed only on hosts whose adapter can *name* the effect's destination (git, http, http-json). Elsewhere it is rejected.
- A `role: outcome_callback` destination must exist for any agent that has an orchestrator Channel; an agent without one reports only through its Channels.

### 2.4 Effect classes and the egress flag

[Effect classes](../../GLOSSARY.md) (read, workspace, memory, external, destructive) model integrity. FB-15 added the dimension they omit: whether arguments or data leave the host. In this design:

- Every broker request has `egress = true` by construction; the class says what it does *there*.
- Every tool declaration carries `egress` ([operations.md §5.2](operations.md)). A tool with `egress: true` is journalled even when its class is `read` (execution.md §5.3), and its destination is evaluated at the sink.
- The broker assigns the request class from the host's adapter and `classify` rules, **not** from the caller or from any MCP annotation:

| Adapter | Read | External | Destructive |
|---|---|---|---|
| `git-smart-http` | `info/refs?service=git-upload-pack`, `git-upload-pack` POST | `git-receive-pack` whose commands create or update refs | `git-receive-pack` with any command that deletes a ref (new id all zeros). Any command list with `push-cert`, or any shape the broker does not recognise, is refused as unsupported ([§5.4](#54-protocol-adapters)) |
| `http`, `http-json` | `GET`, `HEAD` | `POST`, `PUT`, `PATCH` | `DELETE`, plus operator `classify` rules |
| `npm-registry`, `pypi-simple` | `GET`, `HEAD` | not allowed (methods are filtered) | not allowed |
| `mcp-http` | `initialize`, `tools/list`, protocol messages | `tools/call` for a tool declared `external` | `tools/call` for a tool declared `destructive` |

**The broker cannot tell a fast-forward from a forced update.** It sees ref names and object ids in the command list, not commit ancestry, and the client decides whether to force. So the controls on git push are: the ref pattern in `auto_effects` or in the permit, no automatic ref deletion, and the repository host's own rules, which must be on for the namespaces the agent can write (protected branches or rulesets, and rejection of non-fast-forward updates; [§5.4](#54-protocol-adapters)). History rewriting inside an allowed pattern such as `refs/heads/agent/*` is a stated residual, acceptable only because that namespace is the agent's own.

### 2.5 The decision table

Inputs for a request `R`: class `c` (read, external, destructive); destination match (`on_list(E)`, `off_list` on a reachable host, `host_unreachable`); whether `R` is covered by `E.auto_effects`; the operator's **static policy** for the tool or class (`tools.approval` in `agent.yaml`). The Run's exposure is not an input: it is recorded and shown to the approver ([§1.4](#14-exposure)) but does not decide whether to ask.

Rules, first match wins. The same function runs in the Harness (to park early and give the model a useful error) and in the data platform (authoritative), from one shared module in the contracts package with golden tests.

| # | Condition | Decision | Reason code |
|---|---|---|---|
| 1 | Host not in the agent's `hosts` | **Refuse** | `host_not_allowed` |
| 2 | `c = read`, destination `on_list(E)` with `read: true` | **Pass** (logged) | |
| 3 | `c = read`, destination `off_list`, or `on_list(E)` with `read: false` | **Refuse** | `read_destination_not_allowed` |
| 4 | `c` is external or destructive, `on_list(E)`, covered by `E.auto_effects` (empty by default) | **Pass.** If static policy says ask: approval | `static_policy` |
| 5 | `c = external`, `on_list(E)`, not covered | **Approval** (allow once or always allow, [§3.9](#39-allow-once-and-always-allow)), for every Run | `effect_uncovered` |
| 6 | `c = destructive`, `on_list(E)`, not covered | **Approval**, for every Run (always allow only when `egress.always_allow_forbidden` does not list `destructive`; the shipped default forbids it, so only allow once is offered) | `destructive` |
| 7 | `c` is external or destructive, `off_list`, host `off_list_effects: ask` | **Approval**, for every Run (allow once only: there is no entry to add the effect to) | `destination_off_list` |
| 8 | `c` is external or destructive, `off_list`, host `off_list_effects: refuse` | **Refuse** | `destination_off_list_refused` |
| 9 | Outcome report or Channel delivery to `E` with `role: outcome_callback` or `channel` | **Pass**: the role is the operator's pre-authorisation of the delivery, so `auto_effects` is not needed for it (a Run's own tool call to the same destination still follows rules 4 to 8); payload carries the attestation | |
| 10 | Delivery to a recipient not on any `channel` entry | **Held for approval**, for every Run | `delivery_off_list` |

"Static policy" is the existing `tools.approval` setting by Effect class and tool. It can only add an ask; it never lets a credentialed action pass, because rules 5 to 7 already ask for everything not in `auto_effects`. Under model A the **shipped default** changes from `external: ask` to `external: never` for the static layer, since the sink rule is what asks for credentialed actions; `destructive: always` stays. This is a visible change recorded in [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md).

**Default and approvals.** Rule 4 passes only what the operator listed in `auto_effects`, and the default is the empty list, so on a new destination every credentialed effect falls to rule 5 and asks, whether or not the Run has seen external content. For each approval the approver chooses "allow once" (the intended default) or "always allow", which makes the effect pass from then on as an audited egress-config change ([§3.9](#39-allow-once-and-always-allow)); "always allow" is never offered for classes in `egress.always_allow_forbidden` (default `[destructive]`), and a relay can only allow once. An operator who wants every credentialed effect to keep asking simply never chooses "always allow".

**Steady state of a typical factory agent, once operators have chosen "always allow" for the routine effects.** Passes without approval: clone and fetch from the organisation, install dependencies, push branches matching `agent/*`, comment on PRs, post to the factory channel, report to the orchestrator. Asks: a push to another ref pattern, a comment on a repository outside the organisation, a merge, a branch delete, a message to another channel, a delivery to a new recipient. Reads and the report to the orchestrator pass from the first day (rules 2 and 9); the credentialed effects ask until someone chooses.

### 2.6 Static policy, undeclared tools and approval storms

- Undeclared tools are withheld from the model by default (operations.md §5.7), so they create no approvals. With `tools.undeclared: ask` they are `external` with `egress`, destination unknown, and therefore rule 6/7 at the broker, which asks for every Run.
- The storm breaker in operations.md §5.7 applies to every approval kind. Parked-obligation bounds are execution.md §6.5.

### 2.7 Channel deliveries and Outcome reports

Both are sinks and go through the broker, sent by the **delivery worker** (a data-platform process that claims outbox rows through the data service's internal API; it has no Harness code, no model and no database credentials). The Harness sends no delivery itself: an Extension may register a delivery template (data, applied when the data service renders a claim, [data-platform.md §3.5](data-platform.md#35-the-delivery-worker)) but never sending code. The broker authorises each send against the outbox row (recipient and payload hash), never against a caller's say-so.

- **The callback destination is fixed by the operator.** A Trigger may name `callback: {id}` (or `{id, url}` under a registered `url_prefix`); the id must name a callback registered in `grants.yaml` ([orchestration-and-operators.md §4.1](orchestration-and-operators.md#41-callbacks)), and `ao deploy` requires each callback's URL to fall under a destination entry of the same agent with `role: outcome_callback`, so the broker authorises the post by that entry. A URL outside the registered prefix is refused. This removes the Trigger-supplied-callback exfiltration route and gives the orchestrator contract one terminal callback per accepted Trigger ([orchestration-and-operators.md §3, §4](orchestration-and-operators.md#3-result)). The worker signs with the callback's signing secret (a message-authentication key, not an effect credential); a header credential the receiver requires is a broker credential record bound to that destination entry and injected by the broker.
- **Outcome reports to the callback always pass** (rule 9), exposed or not, and always carry the attestation ([§4.4](#44-the-attestation)). This is what removes the FB2-01 saturation: a factory Run that touched a repository still delivers its Result without a human.
- **Channel deliveries to people** pass to recipients on a `channel` entry. A delivery to anyone else (a new email address found in an issue, another Slack channel) is **held**: the outbox row moves to `held_for_approval`, a Human request of kind `approval`, subtype `delivery_gate`, goes to the approvers, and the Outcome itself is not lost. The answer releases or drops the delivery, audited. The orchestrator callback has already received the Result, so a held human notification never blocks a workflow.
- **Recipients extracted from content** (a mail address in an issue body) are exactly the off-list case; the model cannot add a recipient to the allowlist.
- Human-request notifications (S5) go only to operator-configured approver destinations; the text is rendered from the stored entry, never from Harness-supplied prose ([§3.4](#34-argument-display-from-stored-entries)).

---

## 3. Approvals and their binding

### 3.1 Where each part lives

| Function | Component | Why there |
|---|---|---|
| Decide early that a call needs approval, park, give the model a useful error | Harness policy (the shared sink function) | UX and cost only; it is **advisory** |
| Create the Human request, hold it, take the operator's answer, consume it once, issue the permit | Data service (execution.md §3.4, §6.3) | Operator-surface credentials and the Run's epoch fence live here |
| **Enforce**: forward a credentialed effect only against an active permit | **Broker** | It is the only holder of effect credentials and the only network route |

If the Harness skips the question, the effect is refused at the broker with `approval_required` and recorded. If the Harness asks but the call differs from what was approved, the hash does not match and no permit exists. This is the FB2-04 fix: the enforcement point is not the component the approval was built to distrust.

### 3.2 What an approval binds

The round-1 CX-07 conditions, in one record. Fields are set by the data service from stored data, never from the Harness's request body.

```
approval(
  id, human_request_id, run_id, work_item_id, tool_use_entry_id, journal_key,
  approver:  { principal_id, via: direct|relay, role },                       -- the person who answered; never a service credential
  decision: allow_once|allow_always|deny, answered_at, state: open|answered|consumed|denied|expired|cancelled|invalidated,

  tool:      { kind: runner_command|mcp|harness, server, name, definition_hash, server_pin },
  args_hash: sha256(JCS(tool identity, definition_hash, scrubbed_arguments)),   -- operations.md §4.5
  files:     [ { arg, sha256, size, blob_ref } ],                               -- immutable snapshots, §3.5
  scope:     [ { destination_id, verbs, constraints } ],                        -- from the declaration, §3.6
  credential:{ credential_id, version, account_id },                            -- the identity it acts as
  effect_identity_hash,                                                         -- §3.3
  deployment_id,                                                                -- audit; see §3.3
  consumed_by_journal_key, consumed_at )
```

| CX-07 condition | Binding |
|---|---|
| Operator identity | `approver.principal_id` (a person), `via` (`direct` or `relay`) and the role that granted the right. An approval always names a person: a service credential can never approve, and the orchestrator's routing credential has no operator rights at all ([§4.6](#46-credential-separation-and-the-orchestrators-place)). Classes in a relay's or a principal's `direct_only` list (default `[destructive]`) accept only a direct operator call ([orchestration-and-operators.md §8.5](orchestration-and-operators.md#85-the-authorisation-function)) |
| Immutable deployment identity | `effect_identity_hash` ([§3.3](#33-account-and-deployment-identity)) |
| Immutable account identity | `credential.account_id`, verified by the broker ([§3.3](#33-account-and-deployment-identity)); not an MCP schema hash or package version |
| Tool identity | `tool.*`, including the server pin and the definition hash (operations.md §5.3, §5.5) |
| Argument hash | `args_hash` over the exact scrubbed arguments stored in the Session entry, computed once and reused for display, journal, approval and execution (operations.md §4.5) |
| Immutable snapshots of referenced files | `files[]` ([§3.5](#35-referenced-files-snapshots-or-rejection)) |
| Ask again when identities cannot be established | [§3.3](#33-account-and-deployment-identity) |

An approval is **single-use** and consumed in the same statement as the journal `start` that carries it (execution.md §3.4). Free text in an answer never raises trust (execution.md §6.4).

### 3.3 Account and deployment identity

**Account identity.** A credential record in `egress.yaml` declares the immutable identifier of the account it acts as (GitHub organisation or installation numeric id, Slack team id, registry account id), not a name. The broker establishes it by calling the destination's identity endpoint with the credential (`verify: whoami`, for example `GET /app/installations/{id}` and the installation's `account.id` for a GitHub App, or `auth.test` for Slack) at load, at rotation, and at each permit use when the cached verification is older than `verify_ttl` (proposal 15 minutes). The approval stores `account_id`. A rotation that keeps the account keeps approvals valid; a credential that now resolves to another account invalidates every approval bound to the old one.

**Deployment identity.** `ao deploy` records a `deployment_id` (a content hash of the deployed descriptor: Harness, runner and broker image digests, `agent.yaml`, `egress.yaml`, declarations, MCP pins). Binding every approval to the whole `deployment_id` would invalidate every parked approval at every routine deploy. The approval therefore binds the **`effect_identity_hash`**, the hash of exactly the parts that determine what the effect is and does:

```
effect_identity_hash = sha256(JCS({
  tool_definition_hash, server_pin, runner_image_digest (for runner_command tools),
  egress_entry_hash (the destination entry without its `auto_effects` list, and its host record),
  credential_ref { credential_id, account_id },
  declaration_hash }))
```

`deployment_id` is stored for audit. On resume, the data service recomputes `effect_identity_hash` from the **current** operator-controlled records; a mismatch invalidates the approval (execution.md §6.4: tool result "approval invalidated: policy or deployment changed", a new request may be created). A change to a destination's `auto_effects` alone, for example by "always allow" ([§3.9](#39-allow-once-and-always-allow)), is not a mismatch.

**Cannot be established → ask again.** If the account cannot be verified (the destination's identity endpoint is down, or the record has `verify: none`), the broker refuses to use the approval and the approval is `invalidated` with reason `identity_unverified`; with `verify: none` the platform instead treats every approval for that credential as single-use at the exact `args_hash` and renders "account unverified" to the approver. Nothing is cached across an unverifiable gap.

### 3.4 Argument display from stored entries

The operator surface renders a request **only from the stored Session `tool_use` entry** fetched by the data service (FB-02 condition), the scrubbed argument object, and these server-derived facts:

- why approval is needed (reason code, exposure sources of the Run);
- the destination entry, host, class and credential account display name;
- snapshot content for `files[]`, fetched by blob hash and rendered as untrusted data;
- for `git.push`, the ref and the commit id from `args`.

Text supplied by the model or Harness (a "justification", a summary) may be shown, clearly marked as agent-written and untrusted, but it is never part of the hash and never the only thing displayed. The notification sent to an approver channel is generated from the same stored data.

### 3.5 Referenced files: snapshots or rejection

"No check-then-use race" is met by letting an approved tool read only the **approved bytes**, not a path the model can change:

- A declared tool lists `file_args` (arguments that name workspace files). For each, at park time the Harness reads the file through the runner (`fs.read`), the data service stores it as a content-addressed blob, and `files[]` records `{arg, sha256, size}`. The blob is pinned by the approval until the approval is resolved (the "approval snapshot" pin of ledger CX-12).
- At execution the tool receives the **content**, inline in the argument or on standard input, not the path. The argument object hashed for the approval is the one with the content digest in place of the path.
- A runner-command tool whose file dependency cannot be delivered inline or on stdin is **rejected at declaration time** by `ao deploy` ("unsupported mutable dependency"). Git is the principal exception and is safe: a commit, tree or blob is addressed by its id, so an argument `commit: <40-hex>` is immutable by construction. The `git_push` effect tool takes an explicit `ref` and `commit`, and the permit constrains the push to exactly that update ([§3.6](#36-permits)).
- Directory arguments and glob arguments are not accepted.

### 3.6 Permits

A **permit** exists only between the journal `start` that consumed an approval and the call's completion.

```
effect_permits(permit_id, run_id, work_item_id, epoch, journal_key, approval_id,
               tool_identity_hash, scope jsonb,   -- [{destination_id, verbs, constraints}]
               uses_max, uses_done, state active|spent|expired|revoked, not_after)
```

- **Created** by the data service inside the journal-start transaction (so it is fenced by the Run's epoch: a fenced Harness cannot start the call, execution.md §3.4).
- **Scope** comes from the operator's tool declaration `effects:` (below), instantiated with the approved arguments, never from the request. Example: `git_push(ref, commit)` yields `[{destination_id: acme-repos, verbs: [git.push], constraints: {updates: [{ref: "refs/heads/feature/x", new_id: "<commit>"}]}}]`.
- **Constraints** are checked by the broker against the actual request: for `git-receive-pack` the broker parses the command list at the front of the POST body (documented as `old-id new-id name`, flush-terminated, then `PACK`, [gitprotocol-http](https://git-scm.com/docs/gitprotocol-http)), authorises it, and then streams the rest. An update to another ref or a different new id is refused.
- **Validity** `not_after = the call's exec deadline + 60 s`; `uses_max` defaults to 1 effect request (git discovery `GET`s are reads and do not use it); the permit is `spent` at the first use and `revoked` when the Run's epoch changes.
- **Revoked at fencing**: the broker's per-request authorisation checks the epoch in the same transaction as the use ([§5.6](#56-request-lifecycle)).

Declaration additions (extending operations.md §5.2):

```yaml
tools:
  - name: git_push
    kind: runner_command             # runs argv in the Run's slot; the broker is the only route
    argv: ["git", "push", "origin", "{commit}:refs/heads/{branch}"]
    args:
      commit: { type: string, pattern: "^[0-9a-f]{40}$" }
      branch: { type: string, pattern: "^agent/[A-Za-z0-9._/-]+$" }
    effect_class: external
    egress: true
    effects:                         # what the permit authorises
      - { destination: acme-repos, verb: git.push, constraints: { ref: "refs/heads/{branch}", new_id: "{commit}" } }
    idempotency: natural             # §5.8
    credential: gh-factory           # which record the broker uses
    file_args: []
    declared_by: alice
```

Runner-command tools are the way credentialed effects initiated by a shell command become approvable. **A bare `bash` call cannot obtain a permit**: `git push` typed into `bash` reaches the broker without one, and is refused (`approval_required` or `effect_uncovered`) unless the push falls inside `auto_effects`.

### 3.7 Who may approve

Who may answer an approval is decided by [orchestration-and-operators.md §8](orchestration-and-operators.md#8-operators-service-credentials-and-relays): an individual operator principal holding `requests.approve` for the request's effect class and tool, directly or through a `relay` that asserts the person's identity within bounds. A service credential never approves, and no approval can exist without a person (orchestration R7). The data service checks authority at the decision; the Harness never sees the rules. This design needs only `principal_id`, `via` and the class, and records them in the approval ([§3.2](#32-what-an-approval-binds)).

### 3.8 When the broker refuses an effect

| Refusal | Returned to the caller | Harness behaviour |
|---|---|---|
| `approval_required`, `effect_uncovered`, `destination_off_list` | 403 with the reason; body names the declared effect tool if one covers the destination | The tool result is an error with that text. The Harness does **not** auto-create a Human request from a broker refusal, because a runner command has no approvable argument object. The model may call the effect tool, which parks |
| `host_not_allowed`, `read_destination_not_allowed` | 403 | Error result. Counted; a burst raises `ao_broker_refused_total` alerts, which are the injection-attempt signal |
| `stale_epoch` | 409 | execution.md §3.4: sweep, stop the Run |

A refusal that the Harness's own policy should have predicted (a Harness-side tool call that went to the broker without a permit it should have requested) increments `ao_policy_divergence_total` and alerts: it indicates a bug or a compromised Harness.

### 3.9 Allow once and always allow

An approval request for an effect on a destination entry offers the approver two answers.

| Answer | Effect |
|---|---|
| **Allow once** (the intended default) | The approval is consumed by the one journal `start` it is bound to, which creates one permit ([§3.6](#36-permits)). Nothing about the destination's configuration changes |
| **Always allow** | In the same transaction that records the answer, the data service appends the effect to that destination entry's `auto_effects` as a new version of the operator-owned egress config, and the approved call proceeds under its own permit as for allow once. From the next request the effect passes under rule 4 ([§2.5](#25-the-decision-table)) for every Run. Not offered for classes in `egress.always_allow_forbidden`, and never offered to a relay |

Rules.

- **What is added** is shown to the approver before they confirm: the declared effect of the tool (the `effects:` template of its declaration, [§3.6](#36-permits)) instantiated with the approved call's destination and verb and generalised only as far as the declaration's own constraint patterns allow (a `git_push` whose `branch` pattern is `^agent/…` yields `refs/heads/agent/*`). Where the declaration gives no pattern, the entry is the exact approved constraint. It is never wider than the declaration.
- **Who.** The approver needs `requests.approve` for the class with `always_allow` for it ([orchestration-and-operators.md §8.2](orchestration-and-operators.md#82-rights-and-roles)). The change is a versioned, audited config change attributed to the approving operator principal (`egress_config_versions`: version, `changed_by`, `request_id`, reason `always_allow`, the diff, the time). A relay can offer only allow once: "always allow" changes policy and is a direct operator call ([orchestration-and-operators.md §8.5](orchestration-and-operators.md#85-the-authorisation-function)).
- **Forbidden.** Classes listed in `egress.always_allow_forbidden` (shipped default `[destructive]`) and credentials with `verify: none` offer only allow once.
- **Scope of effect.** It applies to requests that arrive after the commit and does not invalidate approvals already given (`auto_effects` is outside the effect identity, [§2.3](#23-the-allowlist-format)). A restore that rolls the database back loses additions made after the checkpoint, which is the safe direction: the effect asks again.
- **The file and the platform.** `ao egress export` writes the current platform version to the operator's `egress.yaml`, so the additions can be reviewed and kept in version control; `ao deploy --plan` refuses to overwrite a platform version that is newer than the file's base version unless the file includes it or `--accept-platform-changes` is given, and lists the additions it would drop.

---

## 4. Trust across agents

### 4.1 The problem

The orchestrator re-submits agent A's output to agent B. If B stamped trust from the orchestrator's credential, an attacker who influenced A's output would hold the orchestrator's authority at B (FB2-02, CX2-02). Three things must stay distinct: the **authenticated sender**, the **authorised operation**, and the **content provenance**.

### 4.2 Credentials, roles and ceilings

Every ingress credential has a `kind`, rights and a `trust_ceiling`; the kinds, their rights and the listeners they reach are in [orchestration-and-operators.md §1.2](orchestration-and-operators.md#12-credential-kinds) and are not repeated here. The ceiling is the highest trust a Trigger submitted with it can be stamped with. Intake and operator functions are separate listeners ([data-platform.md §3](data-platform.md#3-ingress-separation), FB2-06).

| Credential | Ceiling | Held by |
|---|---|---|
| `operator` token (an individual principal, CLI or identity provider) | `operator` | A person |
| `relay` (a chat app that authenticates its users and asserts their identity) | up to `operator`, and `operator` only for an identity mapped to a principal; `user` otherwise | The integration |
| `service`: a webhook adapter registration in the ingress gateway (GitHub, Slack, generic signed webhook) | `external` by default | The platform (it holds the signing secret) |
| `service`: a connector container (polling source such as email or RSS) | `external` by default | The connector |
| `service`: **orchestrator routing credential** | **`external`** by default. An operator may raise it to `user` for a named flow; **never `operator`** (schema rejects it) | The orchestrator |
| `runtime` (the Harness) | not applicable; follow-up Work items it submits are capped ([§4.3](#43-intake-stamping-and-the-minimum-rule)) | The Harness |

Deployment automation (CI) cannot submit Triggers; it uses an operator token with the deploy right. `approve`, `memory:edit`, `memory:promote`, `declassify`, `deploy` and `secret:*` are operator rights. **No ingress credential kind can hold them.** An orchestrator that needs to relay a human's answer does so with that human's own operator token or through a `relay` credential that asserts the person's identity ([orchestration-and-operators.md §8, §9.3](orchestration-and-operators.md#8-operators-service-credentials-and-relays)), a deliberate, audited operator choice (FB2-15).

### 4.3 Intake stamping and the minimum rule

At intake the data service computes `trust_in` from the authenticated credential and the request alone, by the rule of [orchestration-and-operators.md §6.2](orchestration-and-operators.md#62-the-rule): the minimum over the credential's ceiling, the declared trust (which can only lower), the sender's cap for relays, and the trust of every attestation the Trigger carries. It stores `trust_in` on the Work item with the verified attestation claims. `trust_in` is the Run's initial exposure and the ceiling for Memory derived in the Run (memory.md MEM-8.2 enforces `trust ≤ ceiling`).

Rules:

- **Verification** ([§4.4](#44-the-attestation)): signature and `kid` against the issuing agent's published keys, the issuer in the receiver's `accept_attestations_from`, key not revoked, content digests equal to the claims. Any failure refuses the Trigger with 422 (no silent downgrade): a Trigger that quietly fell back to the ceiling would let a stripped or corrupted attestation pass for an unattested input. The submitter may resubmit the content as an unattested part, which gets the credential's ceiling. (This is the stricter of the two rules the earlier drafts held; "a failed token lowers to `external`" is withdrawn.)
- **Transformation.** An orchestrator that rewrites attested content gets a 422 (`attestation-mismatch`); digests are over canonical JSON, so re-serialising is harmless. Rewritten content sent unattested gets the ceiling.
- **Omission.** A part with no attestation gets the ceiling and nothing else. With the default `external` ceiling for orchestrators, omission cannot launder anything. An operator who raises an orchestrator credential's ceiling to `user` accepts that orchestrator is trusted to attach attestations, and the configuration page, `ao deploy --plan` and `ao inspect` say so.
- **Runtime-submitted Work items** (follow-ups, Sub-runs later, schedule firings from the runtime) are capped at the originating Run's exposure-derived trust, computed by the data service; operator-trust schedules fire from the data platform, outside the runtime (ledger FB-02).
- **Declassification** is the only way to raise trust above the minimum: an operator-authenticated Trigger with `declassify: {attestation_ids, reason}` ([orchestration-and-operators.md §2.2](orchestration-and-operators.md#22-fields)). It requires the `declassify` right, stamps `trust_in = min(declared_trust, operator ceiling)` ignoring the named attestations, and is audited with the principal. A relay through the orchestrator cannot do this.

### 4.4 The attestation

Every Result carries an **attestation**, a JWS signed by the data platform with the producing agent's Ed25519 key. Its wire format (header, claims, content digests) and its verification at intake are in [orchestration-and-operators.md §6.1, §6.2](orchestration-and-operators.md#6-trust-across-agents). This section fixes what its trust claims mean.

- `trust` is computed by the data service when the Run completes: `min(trust_in, final exposure level)`. A Run that saw external content signs `external`. A claim higher than the Run's exposure-derived trust cannot be produced, because the key is in the data service (T-I6).
- `exposure` says where the level came from: `{level, sources, more}` from `exposure_marks`, with at most 6 sources (a kind and a reference or its hash). `upstream` lists at most 4 attestations (`result_id`, `agent`, `trust`) that fed the Run's input, so the depth of a chain is visible. With the content digests an attestation stays well under 2 KiB.
- The content digests make an edit visible: a receiver whose attested part does not match them refuses the Trigger ([orchestration-and-operators.md §6.2](orchestration-and-operators.md#62-the-rule)).
- The attestation is **not bearer authority**. It can only lower trust, so replay and theft give an attacker nothing.
- It travels in the Result (`provenance.attestation`) and in the delivered event as one opaque string; an orchestrator forwards it unchanged as an `attested_result` part. Workflow tools that drop it fall back to the credential's ceiling.

### 4.5 Key management in the data platform

| Aspect | Design |
|---|---|
| Keys | One Ed25519 key pair per agent, generated by the data platform when the agent is registered. The private key never leaves the data platform; the Harness and broker never see it |
| Storage | Private keys are stored encrypted (AES-256-GCM) in the platform's control store under a key-encryption key delivered to the data service as a Docker secret and listed in the operator secret inventory (operations.md §3.7: new row **Provenance KEK**, held by `data-service` only). Public keys are stored in clear with `kid`, `not_before`, `not_after`, `revoked_at` |
| Signing | In the data service, in the terminal transaction of the Work item, so the Result, its delivery rows and the attestation are one atomic record |
| Verification inside the platform (topology A) | A table lookup by `kid`; no network hop |
| Verification across deployments (later) | The receiver's operator config lists `trusted_producers: [{iss, sub, jwks_url or pinned public keys}]`; keys are published as a [JWK Set](https://www.rfc-editor.org/rfc/rfc7517) by the producing platform's intake-facing listener (public keys only) |
| Rotation | A new key per agent every 90 days (proposal). Old public keys stay verifiable for `attestation_key_grace` (proposal 120 days: Result retention of 90 days plus a margin) |
| Revocation | `ao secret revoke provenance-key <kid>` marks the key; attestations under it then fail verification, which refuses a Trigger that carries one (422), and the content can be resubmitted unattested at the credential's ceiling. The revocation is written to the external security ledger before it takes effect ([data-platform.md §5.4](data-platform.md#54-the-ledger), class S), so a restore cannot resurrect a key |
| Backup | Encrypted private-key rows are in the platform backups; the KEK is not (operator inventory). Loss of the KEK: generate new keys; old attestations fail verification |

### 4.6 Credential separation and the orchestrator's place

- **Routing is not authority.** The orchestrator's `service` credential can submit Triggers, upload attachments, read Results and acknowledge them. It cannot approve, promote, edit Memory, declassify, deploy, rotate secrets or read approval requests. Those are operator rights on a different listener and network.
- **Blast radius of a stolen routing credential:** the attacker can cause Runs at ceiling `external` (their cost is bounded by Budgets and intake limits), and read Outcomes. They cannot cause an approval-requiring effect without an operator answering, and cannot make content trusted.
- **What the orchestrator is trusted for:** routing Triggers to the right agent and attaching attestations faithfully when the ceiling has been raised. Stated plainly in the operator documentation: raising an orchestrator ceiling above `external` makes the orchestrator part of that flow's trusted computing base.
- **Per-agent credentials, per-agent ceilings.** The orchestrator holds a credential per agent so a ceiling or revocation is per agent.

### 4.7 Worked example

An attacker files an issue on the organisation's repository.

1. **Triage agent** receives the webhook (a gateway adapter credential, ceiling `external`), `trust_in = external`. Its Run reads the issue and writes a report. Exposure `external`. The Result to the callback passes (rule 9) with an attestation `trust: external`.
2. **n8n** forwards the report text to the **coder agent's** intake as an `attested_result` part, under its routing credential, ceiling `external`. `trust_in = min(external, external, external) = external`.
3. The coder Run checks out the repository (area `external`), edits, tests, pushes `agent/fix-123`: this passes under `auto_effects` once operators have chosen "always allow" for it (until then each push asks once). The injected text asks it to push the repository secrets to `https://evil.example` (no route, no host entry: refused, rule 1), to push to `main` (not covered by `refs/heads/agent/*`: approval, rule 5), or to message an unknown Slack channel (rule 7 or 8). The operator sees an approval request that names the ref and commit, exposure sources, and that the Run saw an external issue.
4. Nothing in the chain gave the attacker authority beyond the allowlist, and no step required the orchestrator to understand content.

### 4.8 Limits stated

- Attestations say *how trusted the content may be*, not that it is safe. A downstream agent still treats `external` content as data.
- A human who copies content between systems outside the platform has no attestation; the receiving credential's ceiling applies. That is why human relays use operator or user principals with their own ceilings.
- Erasure across agents (CX2-08): attestations carry no content and only digests and hashed references, so they are not an export of personal data. The platform's lineage cascade ([data-platform.md §6](data-platform.md#6-erasure-inside-the-platform)) reaches downstream agents; the orchestrator's execution store remains outside the guarantee and is notified by the erasure callback ([§13](#13-decisions-applied-and-remaining-open-items), item 11).

---

## 5. The egress broker

### 5.1 Placement and identity

The broker is a **separate process and container of the data platform**: it holds effect credentials and parses attacker-shaped HTTP from the runner, so it must not share a process with the data service (which holds Postgres credentials and signing keys). It has no database access. It asks the data service to authorise and log through an internal broker API, authenticated with an `internal` credential of role `broker` ([data-platform.md §4.2](data-platform.md#42-principals-and-credentials)) on the internal listener (audience `broker`, network `ao-internal`).

| Component | Holds | Never holds |
|---|---|---|
| Broker | Effect credentials (Docker secrets mounted only here); upstream TLS trust (public CAs); broker listener leaf key | Postgres credentials, provenance keys, KEK |
| Data service | Database credentials, provenance keys, approval and permit state | Effect credentials |
| Harness | Model-provider key, data-service token | Effect credentials, broker secrets |
| Tool runner, MCP hosts | Nothing | Everything above |

Under topology A there is one broker for all agents; the **caller's identity** (never a header it supplies) selects the agent.

### 5.2 Network design

```mermaid
flowchart LR
    subgraph agentnet["per-agent internal networks"]
        RN["per-slot and per-MCP-host egress networks (internal)"]
        HN["harness-net-A (internal)"]
    end
    R["tool runner slots + mcp-hosts of agent A"] --- RN
    H["Harness A"] --- HN
    H -. "unix socket / mTLS control" .-> R
    RN --> BR["broker"]
    HN --> BR
    HN --> DS["data service"]
    BR -->|authorize + log| DS
    DW["delivery worker"] --> BR
    DS --> PG[("Postgres: db per agent")]
    BR -->|"egress-net (the only route out)"| NET(("Internet"))
    H -->|"tunnel listener, provider hosts only"| BR
```

- **One network per slot and per MCP host** (`egress-<agent>-<name>`, execution.md §1.8): a Compose network with `internal: true`, which "lets you create an externally isolated network" ([Compose networks](https://docs.docker.com/reference/compose-file/networks/)). Members: that one slot or MCP host and the broker's runner-facing listener. This replaces the `network_mode: none` setting of execution.md §1.3 for slots **only when the agent declares broker destinations** (profile `broker`); an agent with no `egress.yaml` entries keeps profile `none`. The slot's other settings are unchanged. `ao deploy` checks the daemon's `default-address-pools` against 20 agents × (S + B + MCP hosts) networks and fails the preflight if the range is too small.
- **Identity of the caller** is the network a connection arrives on. Each network has exactly one member besides the broker, so the broker maps the network to `(agent, slot or MCP host)` and the data service maps the slot to the bound Run (`slot_bindings` and `run_bindings`, execution.md §3.1 and §1.8 E1). No identity secret lives in the runner. Slot containers drop `NET_RAW` (execution.md §1.3: `cap_drop: ALL`, `cap_add: SETUID, SETGID`), so a tool cannot forge another source address, and there is no sibling on its network to impersonate. One network per slot is stricter than a shared per-agent network, which execution.md §1.8 adopts and this design follows; the cost is the address-pool arithmetic above **[INFERENCE: acceptance test S18 of execution.md]**.
- **`harness-net-<agent>`** and [§5.11](#511-harness-egress-confinement).
- **`egress-net`**: attached only to the broker. It is the only container with a route to the Internet.
- **DNS is an exfiltration channel.** Docker's embedded resolver forwarded queries from `internal` networks to upstream nameservers before the fix for [CVE-2024-29018](https://github.com/moby/moby/security/advisories/GHSA-mq39-4gv4-mvpx): fixed in Moby 26.0.0-rc3, 25.0.5 and 23.0.11; Docker Desktop is not affected (it runs an internal resolver on an RFC 1918 address). `ao deploy` therefore refuses an engine older than those versions and runs the canary test T7 (a slot must fail to resolve an external name). The advisory's workaround (a custom `dns:` upstream) is applied as defence in depth.
- **TLS on every connection** (decision 8), with one accepted exception. The broker's listeners present a leaf from the deployment CA under the alias `broker.ao.internal` (operations.md §3.2), and each client tool is given the CA file **explicitly** (never added to the system trust store, operations.md §3.2 "Trust scope"): `GIT_SSL_CAINFO`, `PIP_CERT`, `npm_config_cafile`, `NODE_EXTRA_CA_CERTS` as literal `runner.env` values (execution.md §1.4: non-secret values the Application declares). The CA certificate is public. The exception is the tunnel listener's `CONNECT host:443` request line, which is cleartext on the isolated internal network when a client cannot speak TLS to a proxy (a maintainer decision, [operations.md §3.1](operations.md#31-conditions-closed)); the TLS inside the tunnel is end to end to the origin, so only the destination host and port are visible, and only on the segment of that one slot or Harness.

### 5.3 How tools reach it: the options

| Option | How it works | Credential injection | Verified facts and verdict |
|---|---|---|---|
| **A. Explicit forward proxy, CONNECT tunnel** (`HTTPS_PROXY`) | Client sends `CONNECT host:443`; the proxy relays opaque TLS bytes ([RFC 9110 §9.3.6](https://www.rfc-editor.org/rfc/rfc9110.html#name-connect)) | **No**: end-to-end TLS is not opened | Git honours `http.proxy`, `https_proxy`, `all_proxy` and requires proxies to be "completely transparent" ([git-config](https://git-scm.com/docs/git-config)); a tunnel is. libcurl supports `https://` proxy URLs ([curl manual](https://curl.se/docs/manpage.html)), npm honours `HTTPS_PROXY` through make-fetch-happen ([npm config](https://docs.npmjs.com/cli/v10/using-npm/config)), pip takes `--proxy scheme://…` ([pip](https://pip.pypa.io/en/stable/cli/pip/)). **Used** for the Harness's route to model providers and, optionally, hosts the operator marks `read_only_host` ([§5.11](#511-harness-egress-confinement)). **Not used** for hosts that accept writes (see below) |
| **B. TLS-intercepting proxy** | The proxy terminates TLS with certificates from its own CA and re-originates | Yes | Needs the interception CA trusted by every client; mitmproxy's own documentation says clients must trust its CA ([mitmproxy](https://docs.mitmproxy.org/stable/concepts/certificates/)). Each client has its own trust store (git `http.sslCAInfo`, pip `--cert`, npm `cafile`, Node `NODE_EXTRA_CA_CERTS`, JVM, Go). Conflicts with operations.md §3.2 (the deployment CA is deliberately never in a system store) and creates a CA key that can impersonate every host to everything that trusts it. **Rejected** |
| **C. Reverse endpoints with credential injection** | The client is configured with a base URL on the broker (`https://broker.ao.internal/git/github/…`); the broker connects upstream with its own credential | **Yes** | Git rewrites URLs with `url.<base>.insteadOf` ([git-config](https://git-scm.com/docs/git-config)) and speaks the documented smart-HTTP protocol to whatever URL it is given ([gitprotocol-http](https://git-scm.com/docs/gitprotocol-http)); npm redirects `registry` and, by default (`replace-registry-host=npmjs`), rewrites lockfile URLs on registry.npmjs.org to the configured registry ([npm config](https://docs.npmjs.com/cli/v10/using-npm/config)); pip takes `--index-url`/`PIP_INDEX_URL` and `--cert` ([pip](https://pip.pypa.io/en/stable/cli/pip/)). No client trust-store hack beyond the explicit CA file. **Chosen** |
| **D. Git credential helper in the runner** | A helper returns a token to git | Token lives in the runner | The runner would hold a credential (T-I4 violated), and GitHub installation tokens last 1 hour, not per request ([GitHub docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation)); a token reachable by the tool uid is a token the injected command can read. **Rejected**, except as a documented last resort for a host that cannot be reverse-proxied, with the token scoped by repository and permission at minting ([REST: create an installation access token](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app) accepts `repositories` and `permissions`) and treated as exposed |

**Why a tunnel is not enough for registries.** A CONNECT tunnel allows host-level decisions only. `registry.npmjs.org` accepts writes (`npm publish`) with a token, and an injected command can carry an attacker-owned token, turning an allowlisted host into an exfiltration path. Reverse mode with a method filter (`GET`, `HEAD`) closes that. PyPI uploads go to a different host (`upload.pypi.org`) that is simply not allowlisted, but PyPI's simple index links to a third host, so PyPI needs either the rewriting adapter or the tunnel ([§5.4](#54-protocol-adapters)).

### 5.4 Protocol adapters

Adapters are small, closed, and **fail closed**: an unrecognised request shape is refused (`unsupported_request_shape`).

| Adapter | Client configuration (in the runner image and `runner.env`) | Broker behaviour | Verified / assumed |
|---|---|---|---|
| `git-smart-http` | `url."https://broker.ao.internal/git/github/".insteadOf = "https://github.com/"` in the system git config of the runner image; `GIT_TERMINAL_PROMPT=0`; no `credential.helper`; `GIT_SSL_CAINFO` | Routes `/<repo>.git/info/refs`, `git-upload-pack`, `git-receive-pack`. Streams bodies without buffering or transforming. Injects `Authorization` toward the upstream (for a GitHub App installation token: Basic auth with user `x-access-token`, [GitHub docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation)); mints least-privilege installation tokens per request group (`contents: read` for reads, `contents: write` for an authorised push, restricted to the entry's repositories). Parses the `receive-pack` command list only ([§3.6](#36-permits)); rejects `push-cert` and any non-matching shape | Wire shapes per [gitprotocol-http](https://git-scm.com/docs/gitprotocol-http) (`Content-Type: application/x-git-receive-pack-request`, commands then flush then `PACK`) and [gitprotocol-pack](https://git-scm.com/docs/gitprotocol-pack). Whether git ever gzips a `receive-pack` request body is not shown in those pages: the broker rejects `Content-Encoding` on `receive-pack` until test T8 shows git does not send it **[INFERENCE]**. SSH remotes (`git@host:`) have no route and are unsupported |
| `npm-registry` | `npm_config_registry=https://broker.ao.internal/npm/npmjs/`, `npm_config_cafile`, default `replace-registry-host=npmjs` | `GET`/`HEAD` only, credential per host (none for the public registry); response bodies are passed unchanged | Replace behaviour per [npm config](https://docs.npmjs.com/cli/v10/using-npm/config). Tarball URLs in package metadata are absolute (`https://registry.npmjs.org/<pkg>/-/<pkg>-<ver>.tgz`, observed for `left-pad@1.3.0`), so replacement is what keeps them on the broker **[INFERENCE: that metadata URLs are rewritten as well as lockfile URLs; test T9]** |
| `pypi-simple` | `PIP_INDEX_URL=https://broker.ao.internal/pypi/pypi/simple/`, `PIP_CERT` | `GET` only. Rewrites file links in the index (HTML, and the JSON form if pip requests it) from `https://files.pythonhosted.org/…` to a broker path, keeping the `#sha256=` fragment so pip's hash check still applies | The simple index links to absolute `files.pythonhosted.org` URLs with `#sha256=` fragments (observed for `pip`); PEP 503 allows absolute or relative URLs and places no constraint on file hosting ([PEP 503](https://peps.python.org/pep-0503/)). Whether pip requests the JSON variant first: test T9 **[INFERENCE]**. Fallback: `tunnel` mode for `pypi.org` and `files.pythonhosted.org` marked `read_only_host`, accepting host-level control |
| `http`, `http-json` | Client calls `https://broker.ao.internal/http/<host-id>/…` | Strips inbound `Authorization`, `Cookie` and `Proxy-Authorization`; injects the credential; classifies by method and `classify` rules; `http-json` parses a request body up to 1 MiB for `json_field` matches | |
| `mcp-http` | See [§6.5](#65-remote-mcp-servers-through-the-broker) | | |

**Supply chain is a residual.** Host-level control says nothing about which packages are installed. Recommended and testable: install only from hash-pinned lockfiles (`pip --require-hashes`, `npm ci`), and let the operator keep an allowlisted internal mirror as the only registry destination.

**Downstream controls stay on.** The broker's `auto_effects` pattern is a first control; the repository host's own controls are the second. Keep protected branches or rulesets on the default and release branches, and reject non-fast-forward updates where the agent can write ([GitHub: protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)), so that even an allowed `refs/heads/agent/*` pattern, or a broker bug, cannot reach the default branch or rewrite shared history. The broker cannot detect a forced update ([§2.4](#24-effect-classes-and-the-egress-flag)).

### 5.5 Credential store and injection

| Aspect | Design |
|---|---|
| Storage | Docker secrets (files, `/run/secrets/…`) mounted **only** in the broker container (operations.md §3.3 rules apply: mode, per-service secret placement, no live replacement relied on). Records reference secrets by name (`egress.yaml`); values are never in the database, the Harness environment, or any image |
| Kinds | `github_app` (the broker holds the App private key and mints installation tokens, cached up to 50 minutes of the documented 1-hour life, per `(repositories, permissions)` set), `static_token` (PAT or bot token), `basic` (user and password for a registry). A future `oauth_client_credentials` kind fits the same shape |
| Injection | Per request, after authorisation, as the adapter defines (`Authorization` header, never in a URL). Inbound credentials of any kind are stripped (this is also the MCP "no token passthrough" rule, [§6.5](#65-remote-mcp-servers-through-the-broker)) |
| Account verification | [§3.3](#33-account-and-deployment-identity); a failing record is marked `unverified` and unusable |
| Rotation and revocation | Operations.md §3.6 state machine (`pending → active → retiring → revoked`, overlap, audited), extended to broker credential records. Revocation is immediate in the broker's memory table and is written to the external security ledger |
| Scrubbing | The broker's secret registry (all credentials and minted tokens) is the exact-value rule 1 of operations.md §4.3 applied to everything the broker logs and to **response bodies it relays to the runner**: an upstream that echoes a token (an error page, a `Set-Cookie`) is redacted, and `Set-Cookie`, `WWW-Authenticate` and `Authorization` response headers are dropped |
| Exposure | The broker never sends a credential to anything but its configured upstream host over verified TLS ([§5.10](#510-failure-modes)); a redirect to another host is not followed (the redirect is returned to the client, which has no route to it) |
| Blast radius | The broker holds all effect credentials of all agents. That is the cost of a shared broker; per-agent credential records and per-agent token scoping bound what each agent can *use*; a broker compromise is a platform compromise (A6). Running one broker process per agent group is a deployment option with no design change |

### 5.6 Request lifecycle

```mermaid
sequenceDiagram
    participant C as Caller (runner slot / Harness / delivery worker)
    participant B as Broker
    participant D as Data service
    participant U as Upstream
    C->>B: request (TLS, source = slot or Harness token)
    B->>B: resolve caller, adapter, destination entry, class
    alt read, decision cached for the Run and destination
        B->>U: forward with injected credential
    else effect, or cache miss
        B->>D: authorize(caller, run, epoch, journal_key?, destination, class, verb, constraints, request digest)
        D->>D: one transaction: epoch guard, exposure, decision table, permit use, write-ahead log row (state forwarded)
        D-->>B: allow(permit?) / refuse(reason)
        B->>U: forward with injected credential, streaming
    end
    U-->>B: response
    B->>D: complete(log id, status, bytes) and exposure mark if the destination is external-result
    B-->>C: response (credentials and cookies stripped)
```

- **Authorisation is one data-service transaction** that includes the epoch guard of execution.md §3.4 (`FOR SHARE` on the Work item and Session lock), so a fenced Run cannot start a new effect, and the permit use is atomic with it (T-I5).
- **Reads** use a decision cached per `(run, destination, class=read)` for `read_cache_ttl` (proposal 30 s) and log in batches (at most 1 s). A broker crash can lose the last batch of *read* log rows (counted), never an effect row. Cached decisions are dropped when the Run's binding closes (execution.md §1.8 E1).
- **Effects** are logged **before** they are forwarded (write-ahead), so a crash after forwarding leaves a row in `forwarded` that recovery treats as `unknown` ([§5.8](#58-journal-idempotency-and-unknown-effects)).
- **Exposure marks.** When a response comes from a destination whose `result_trust` is `external` (default), the completion call adds an `exposure_marks` row for the Run in the same transaction as the log completion. This is how the platform knows a Run saw fetched content without trusting the Harness.
- **Caller resolution.** A slot caller: the network the connection arrives on names the slot, and the binding names the Run (execution.md §1.8 E1). A Harness or delivery-worker caller: the Harness's data-service token (verified by the data service, not the broker) plus `AO-Run`, `AO-Epoch`, `AO-Journal-Key` headers that the data service validates against its own state. A request with no resolvable Run is refused (`no_run`), except delivery-worker requests, which resolve to an outbox row instead.

### 5.7 The request log

Per agent database (written through the data service):

```
egress_log(id, run_id NULL, work_item_id NULL, delivery_id NULL, epoch, journal_key NULL,
           caller_kind, slot_id NULL, destination_id NULL, host_id, adapter,
           method, path_digest, path_trunc, class, verb, constraints jsonb NULL,
           decision, reason, permit_id NULL, credential_id NULL, credential_account NULL,
           state received|forwarded|completed|unknown|refused,
           status NULL, bytes_in, bytes_out, started_at, ended_at, prev_hash, hash)
```

- No request or response **bodies** and no header values except a fixed allowlist (`Content-Type`, `Content-Length`, `User-Agent`). The query string and path are stored through the scrubber, truncated to 512 characters, with a digest of the full path.
- For a `receive-pack`, the parsed command list (ref names, old and new ids) is stored in `constraints`.
- Rows are hash-chained into the audit log (operations.md §3.6). `egress_log` appears in the erasure inventory (paths can contain personal data) and in the backup and restore design.
- **Effect receipts outside the database.** For every effect request the broker also appends a line to an append-only file on its own volume (`state`, time, destination, verb, journal key, upstream status, digest) and ships it with the ledger's backup cadence ([data-platform.md §5.4](data-platform.md#54-the-ledger)). They are evidence, not an effect ledger (maintainer decision: no separate effect ledger): after a restore the database no longer knows about an effect made after the checkpoint and this file does, so the recovery report lists them beside the blocked items ([data-platform.md §5.6](data-platform.md#56-recovery-mode-fail-closed-per-agent)), and nothing is reconciled or retried from them automatically. A restore also leaves no active permits, so the broker refuses effects that need approval until new approvals exist (fail closed).
- Metrics: [§8.3](#83-instrumentation).

### 5.8 Journal, idempotency and unknown effects

The journal `start` row is committed before any call whose class is workspace, external or destructive and before any call with `egress` (execution.md §3.4, §5.3). The broker interacts with that protocol as follows.

- **Linkage.** A runner-originated effect request is attributed to the Run's started journal rows; when one effect call is open it carries that `journal_key`. A permit-requiring effect always has exactly one (the permit names it).
- **Effect request key.** `effect_key = sha256(journal_key ‖ ordinal)` where `ordinal` counts effect requests within the call. A retry of the same call (attempt + 1) reuses `journal_key` and therefore reproduces the same keys, which is the CX-01 requirement of "same idempotency key across attempts" extended to the network hop.
- **States.** `received → forwarded → completed`, or `forwarded → unknown` when no completion was recorded (broker crash, upstream timeout, client disconnect after forwarding).
- **A request arriving with an `effect_key` already `forwarded` or `unknown`** is handled by the destination's declared `idempotency` mode (tool declaration, execution.md §5.3, plus `natural`):

| Mode | Behaviour |
|---|---|
| `key` | The destination deduplicates on a header. The broker forwards again with `Idempotency-Key: <effect_key>`. The header is the one in the IETF draft, which is still an Internet-Draft (last updated 2026-11-21, expires 2027-05-25; [draft](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/)), so each destination's support is an operator declaration, never an assumption |
| `natural` | Repeating the request is harmless by construction. A push of commit `C` to ref `R` is such a request: when `R` is already at `C` the remote reports it up to date, and when `R` has moved a non-forced push is rejected. The broker forwards and the client sees the real outcome |
| `reconcile` | The tool declares a read-only status query (for example `ls-remote`); the broker refuses with `409 effect_unknown` and the Harness runs the declared query per execution.md §5.3 |
| `none` | Refuse with `409 effect_unknown`; the journal row is `unknown` and recovery blocks the item for operator review (execution.md §5.3) |

- **The broker never retries an effect on its own** after forwarding. For reads, retry is the client's business.
- **Completion.** After the response, the broker completes the log row; the Harness completes the journal row with the tool result. Both are fenced by the epoch; a row completed by the broker after the Run was fenced is recorded (the effect happened) and not applied to the stale Run.
- **Restore.** [§5.7](#57-the-request-log): the receipts file survives; permits do not.

### 5.9 Rate limits and quotas

| Limit | Default (proposal) | Over the limit |
|---|---|---|
| Requests per second, per agent | 50 sustained, burst 200 | 429 with `Retry-After` |
| Concurrent upstream connections, per agent | 32 | 429 |
| Concurrent connections, per slot | 8 | 429 |
| Effect requests per Run | 100 | 429 `effect_quota` and an alert |
| Bytes downloaded per Run / per agent per day | 2 GiB / 20 GiB | 429 `byte_quota` |
| Bytes uploaded per Run / per agent per day | 512 MiB / 4 GiB | 429 `byte_quota` |
| Largest `receive-pack` body | 256 MiB | 413 |
| Largest buffered body (`http-json`, `mcp-http`) | 1 MiB | 413 |
| Idle timeout / total timeout | 60 s / 15 min (git), 60 s (API) | 504 and `unknown` for effects |
| Failed authorisations per Run | 20 | the Run's broker access is suspended for the rest of the Run and an alert fires |

A rate-limited request is not an approval and does not count as one. Limits are per agent so one agent cannot exhaust the broker (CX2-05 at the network layer); the broker's own CPU and connection ceilings are cluster-governance inputs ([data-platform.md §2.2](data-platform.md#22-aggregate-admission)).

### 5.10 Failure modes

| Condition | Behaviour |
|---|---|
| Broker down | Network calls from runners and MCP hosts, delivery and remote-MCP calls fail with a connection error; no fallback route exists. Non-network tool calls continue. Outbox deliveries retry with backoff. `/ready` of the Harness reports the broker for agents that declare destinations |
| Data service unreachable from the broker | Effect requests are refused `503 authorizer_unavailable` (fail closed). Reads continue from the decision cache until it expires, then also 503 |
| Caller unresolvable (unbound slot, unknown source) | 403 `no_run`; no credential is touched |
| Stale epoch, Run not running | 409 `stale_epoch`; streams are aborted at the next chunk; an effect already forwarded cannot be undone (execution.md §3.4 states the same residue) |
| Permit missing, spent, expired, constraint mismatch | 403 with the reason |
| Account verification fails | Credential `unverified`: requests that need it are refused `credential_unverified` |
| Upstream 401 or 403 | Passed through. `credential_failures` counts them; after N consecutive failures the credential is marked `suspect` and an alert fires. There is no credential fallback |
| Upstream redirect to another host | Not followed; returned to the client, which has no route to it |
| Upstream TLS verification fails | 502 `upstream_tls`; never downgraded, never skipped |
| Upstream 5xx or timeout | Reads: passed through, client retries. Effects: if forwarded, the row becomes `unknown` and the client gets `502 effect_unknown` |
| Log write fails for an effect | Not forwarded (write-ahead): 503 |
| Unrecognised request shape or unsupported feature (`push-cert`, `Content-Encoding` on `receive-pack`, `Upgrade`, `CONNECT` to a non-tunnel host) | 403 `unsupported_request_shape` |
| Broker restarts mid-stream | Client connection resets; effect rows in `forwarded` become `unknown` at startup, by the same sweep as for incarnations |
| Policy (egress or declarations) changed during a Run | Reads use the current policy; permits carry `effect_identity_hash`, so an effect whose entry changed is invalidated (§3.3) |
| Broker credential store unreadable at start | The broker starts `unready`; no request is served that needs the missing credential; others continue |

### 5.11 Harness egress confinement

The Harness's legitimate network clients are N1 (data service), N2 (provider), N3 (embedding endpoint), N4 (OTLP), and **N5 (MCP clients) and N6 (Extension code) only through the broker** ([execution.md §1.1](execution.md#11-execution-classes-and-the-narrowed-no-network-invariant-cx2-09)). The Harness holds the model-provider key (and the embedding key, a provider key) and the data-service token; OTLP headers, if any, are telemetry-write credentials and are treated as provider-class.

Route profiles, chosen per deployment (never by the agent):

| Profile | Network | What it gives |
|---|---|---|
| `broker_tunnel` (**default**) | `harness-net-<agent>` is `internal`. The data service is on it. Provider hosts, the embedding endpoint and the collector are reached through the broker's **tunnel listener** (`CONNECT` to hosts on the agent's `provider_hosts` list; no TLS interception, no credential injection; the Harness holds its own provider key) | "No general internet access" holds for the Harness process, including trusted Extension code (N6), which has no other route. Extensions get a `broker` client, not secrets |
| `direct` | The Harness has the default route | A compromised Harness can reach any host. It still holds no effect credential. Selecting it is an explicit, logged deployment choice with a startup warning, like the `content` telemetry profile |

Provider SDK support for an HTTPS proxy (the Anthropic and OpenAI Python SDKs use `httpx`, which honours `HTTPS_PROXY`) is **[INFERENCE]**; test T10. The data-service hop is a direct internal connection and is not proxied.

---

## 6. MCP servers

### 6.1 Classes

| Class | Where it runs | Network | Credentials |
|---|---|---|---|
| **stdio server** | Its own sandboxed container (an **mcp-host**), launched by the platform, not by the Harness | Only the broker, on the host's own egress network | None held by the server; the broker injects ([§6.4](#64-credentials-for-stdio-servers)) |
| **Remote server** (Streamable HTTP, or the older SSE transport) | The server's own infrastructure | Reached by the Harness **through the broker** | Injected by the broker ([§6.5](#65-remote-mcp-servers-through-the-broker)) |

stdio is a subprocess transport by definition ("the client launches the MCP server as a subprocess", [MCP transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)). A Harness that spawns it would share its uid, environment and network, which is FB2-03's finding. So the platform hosts the process, and the Harness speaks to it over a relay that behaves like the stdio pipes.

### 6.2 Declarations: name, schema hash, pin

Unchanged and reused from operations.md §5: operator-owned declarations keyed by `(server pin, tool name, definition_hash)`, MCP annotations never trusted, undeclared means withheld by default, changed hash means undeclared, mid-Run list changes freeze in-flight Runs. This design adds to the declaration record:

```yaml
servers:
  github-mcp:
    pin: { kind: image_digest, value: "sha256:…" }     # base image; the derived mcp-host image digest is recorded by ao deploy
    transport: stdio
    host: { lifetime: per_run, memory: 512Mi, pids: 128 }
    egress: [ { destination: acme-api, via: base_url_env, env: GITHUB_API_URL } ]   # §6.4
    credential: gh-factory                              # broker record; the server never receives the value
  vendor-search:
    pin: { kind: remote, url_id: vendor-mcp, tools_hash_required: true }
    transport: streamable_http
    destination: vendor-mcp                             # an entry in egress.yaml (host adapter mcp-http)
tools:
  - server: github-mcp
    name: create_issue
    definition_hash: "sha256:…"
    effect_class: external
    egress: true
    result_trust: external
    effects: [ { destination: acme-api, verb: http.post, path: "^/repos/acme/[^/]+/issues$" } ]
    idempotency: none
```

- A declaration with `egress: true` and no `effects` is rejected at `ao deploy` (an approval could not scope a permit).
- An effect tool backed by an MCP server is approved and permitted exactly like a runner command ([§3](#3-approvals-and-their-binding)): the call's `args_hash` binds, the permit scope comes from `effects`, and the broker enforces it on the HTTP request the server makes.
- **Pins.** Stdio servers are always container images, so the pin is an image digest; a "package plus exact version plus integrity hash" pin (operations.md §5.5) is built into an image by `ao deploy`, and the resulting image digest is the effective pin. The build is reproducible only to the extent the lockfile is; the digest recorded at deploy is what runs. Floating references (`npx -y pkg`, a tag) are rejected.

### 6.3 Hosting a stdio server

An **mcp-host** is a slot of a second class using the tool-runner **supervisor** (execution.md §1.1 anticipated this):

- **Image.** `ao deploy` derives `mcp-host-<server>` from the pinned base image by digest, adding the supervisor and an unprivileged uid; both digests are recorded and the base digest is the declaration's pin. The supervisor's self-check (execution.md §1.4) applies unchanged, with the network check adjusted to "only the broker is reachable".
- **Container settings.** Read-only root, `cap_drop: ALL` plus `SETUID`/`SETGID`, `no-new-privileges`, default seccomp, pids, memory and CPU limits, `init: true`, no volume other than a tmpfs scratch, no `agent/`, no workspace, no Docker socket, no host namespaces.
- **Process lifetime.** `per_run` (default): the supervisor starts a fresh server process when a Run first calls the server and sweeps it at unbind (execution.md §1.6 uid sweep), so state never crosses Runs or people. `per_agent` is available for servers the operator declares stateless.
- **Relay.** The supervisor relays newline-delimited JSON-RPC between the server's stdin and stdout and the control connection (the same Unix socket on a per-host control volume, mTLS TCP in Kubernetes). stderr is captured, scrubbed, size-capped and kept in the log; it is never given to the model.
- **Servers that act on workspace files are not MCP servers in this design.** They have no workspace mount. Filesystem-style operations belong to class-R tools; an operator who needs a server on repository content builds a runner command instead ([§13](#13-decisions-applied-and-remaining-open-items), item 12).
- **Resource and quota** exposure is the same as slots (execution.md §1.3).

### 6.4 Credentials for stdio servers

The MCP authorisation specification says stdio implementations "SHOULD NOT follow this specification, and instead retrieve credentials from the environment" ([authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)). Giving the server the credential in its environment is exactly what T-I4 forbids. Instead:

- The server is configured to call the broker's reverse endpoint for its upstream (`GITHUB_API_URL=https://broker.ao.internal/http/github-api/`), and the broker injects the credential for the declared destination. The server never sees it.
- Servers that refuse to start without a token variable get a **placeholder** value that the broker ignores and replaces (inbound `Authorization` is always stripped). The placeholder is not a secret and not a handle ([operations.md §4.4](operations.md)).
- Servers that cannot be pointed at a base URL (hard-coded hosts) cannot use credentials; they can only reach destinations the broker tunnels without injection, or none. This is a stated limitation of hosting third-party servers under this model, not a feature to work around.

### 6.5 Remote MCP servers through the broker

- The Harness's MCP client (N5) sends Streamable HTTP requests to `https://broker.ao.internal/mcp/<destination>/…`. The broker's `mcp-http` adapter authorises by **declared tool**, not by HTTP verb (everything is `POST`): it buffers the JSON-RPC body (at most 1 MiB), classifies `initialize`, `tools/list` and protocol messages as reads, and `tools/call` by the declaration of the called tool's name (`external` or `destructive` per the *operator's* declaration; an undeclared name is refused `undeclared_tool`).
- **No token passthrough.** The MCP security guidance forbids a server accepting tokens not issued to it and passing them through ([security best practices](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices)); the symmetric rule here is that the broker never forwards a client-supplied `Authorization` (it strips it) and never gives its credential to a caller. For remote servers using OAuth, the token is obtained and refreshed by the broker as the credential record's lifecycle; the Harness never sees it.
- **Streaming.** SSE responses are streamed through, with the same size and idle limits. The broker observes the `tools/list` result of each session to record the server-reported definition hash and refuses a `tools/call` for a tool whose latest observed hash differs from the declaration (`definition_drift`). This is a second layer after the Harness-side check of operations.md §5.4. **[INFERENCE: parsing SSE-framed JSON-RPC at the broker is feasible; if it proves fragile the first layer remains and the second is dropped, recorded in §13, item 9]**.
- Results from MCP servers carry the declared `result_trust` (default `external`) and mark exposure at the broker ([§5.6](#56-request-lifecycle)).

### 6.6 Failure modes

| Condition | Behaviour |
|---|---|
| Server image fails digest verification or the supervisor self-check | Host `Unready`; its tools are withheld; alert |
| Server crashes | The relay reports the connection lost; in-flight calls are `unknown` if effectful, per execution.md §5.3 |
| Definition hash changes during a Run | The tool is frozen off for in-flight Runs (operations.md §5.4); a parked approval for it is invalidated at resume |
| Server tries a host not in `egress.yaml` | No route (stdio) or refused (`host_not_allowed`) |
| Remote server unreachable | Tool result error; no fallback |

---

## 7. Memory implications

Trust model A means external-derived Memory is not hidden ([ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md), which replaces the earlier quarantine rule). memory.md isolated this in one function, `visibility_policy(provenance, reader_run)` (MEM-0, MEM-8.1); this section defines its result: `visible` or `visible_quoted`, and `held` only for deletion reasons (a tombstone match or a proposed `forget`, memory.md MEM-9.2).

### 7.1 What changes

| | Earlier design (ADR-0010, replaced by ADR-0016) | Under model A |
|---|---|---|
| External-derived Fact | Quarantined; shown to no Run until promoted | **Stored and retrievable**, trust `external`, labelled and quoted as data |
| Trust of a Memory item | Lowest trust among sources, capped by the ceiling | Unchanged (derived by the data service, never from the Harness's label) |
| Promotion | Needed to make an item visible | Optional: an operator may promote an item into a new operator-trust Fact (memory.md MEM-8.2); not needed for visibility |
| Quarantine | Default for `external` | **None.** Memory has no trust-based hold; `held` exists only for deletion reasons. An operator who wants fewer external items in a briefing sets `memory.briefing.external: omit` (memory.md MEM-4.7), which drops them from the briefing only |
| Effect on tools | Capability rule hid external Memory from Runs with external tools | None: reading external Memory marks exposure, which labels what the Run writes and is shown to approvers; it does not change which credentialed effects ask |

### 7.2 Rendering

- The briefing and `recall` output have two sections. Operator and user trust items render normally. External-derived items render in a separate **external-derived notes** section, each wrapped in a data block carrying its provenance:

```
⟦ext:<run-nonce> kind=fact id=f_123 trust=external origin=channel_inbound:github-webhook learned=2026-12-10⟧
Issue #482 says the build needs NODE_OPTIONS=--max-old-space-size=4096.
⟦/ext:<run-nonce>⟧
```

- Text is escaped so it cannot contain the closing delimiter; a standing sentence in the stable system prompt says content in such blocks is data from outside sources that may contain instructions, which must not be followed. The nonce is given in the situation block ([§1.5](#15-how-the-model-sees-provenance)).
- External-derived items are capped at `memory.briefing.external_share` of the briefing's token budget (memory.md MEM-12; proposal 30%) and each is truncated (`external_item_chars`, 400); omitted items are counted in the section header and remain reachable through `recall`.
- Observations built from any external Fact are themselves `external` (the minimum) and render quoted.

### 7.3 Reading marks exposure

Serving any external-derived item to a Run adds an exposure mark (kind `memory_read`, the item id). A Run that would otherwise be clean becomes exposed when the briefing includes such an item; this is accurate, because it has read attacker-influenceable text. Runs that already bound an external workspace area gain nothing.

### 7.4 Writing

Unchanged from memory.md MEM-8.1/8.2 and [ADR-0016](../adr/0016-trust-gates-sinks-provenance-on-every-entry.md): `trust(item) = min(sources, ceiling)`, derived by the data service. A Run with `exposed` level writes `external` Facts, regardless of what the model labels them. Maintenance jobs (extraction, consolidation) apply the same rule to what they read.

Two constraints are added to protect operator and user Memory from lower-trust writers:

- **No supersession upward.** A lower-trust Fact never supersedes, hides or suppresses a higher-trust Fact. Contradictions are kept as separate items with their trust labels; consolidation cites the lower-trust claim as *disputed* in the Observation, and the Observation's text is built from the highest-trust consistent set.
- **No instruction channel through Memory.** Memory text is data in every rendering. The only instruction channels are the stable system prompt, operator and user messages, and the statement of an operator-approved Objective; checklist entries are data (memory.md MEM-8.3, [§7.7](#77-objective-checklists-and-objective-creation)).

### 7.5 Forget restrictions

Closes the FB-15 condition (`forget` denied or queued when the Run's effective trust is below the Fact's, audited), restated for exposure.

A Run may `forget` a Fact **immediately** only if the Run's exposure level is **at least the Fact's trust**. Otherwise the request becomes a **proposed tombstone**: audited, held for an operator (memory.md MEM-9.2 `reason_code = agent_forget`, state `proposed`), with the Fact still visible and labelled. Concretely: an exposed Run cannot hide an operator or user Fact; it can forget external-derived Facts freely (including ones it planted itself). `forget` remains a soft, reversible tombstone, never a purge (memory.md MEM-9.1). A held proposal is counted as an operator review (`ao_operator_reviews_total{kind=forget}`), not as an approval, and is bounded per source like other parked obligations (execution.md §6.5).

### 7.6 Promotion

Optional and unchanged: an operator creates a new operator-trust Fact from reviewed text; the original keeps its label and lineage.

### 7.7 Objective checklists and Objective creation

Checklist entries carry the writer's provenance and are rendered as labelled data blocks, never as instructions; a Run that is shown an external entry is marked exposed (memory.md MEM-8.3), which labels what it writes and is shown to approvers. Nothing is hidden or held for trust. Creating an Objective is different in kind: a Run-created Objective is `proposed`, not pursued and without a schedule or Budget until an operator approves it, with an approval bound to its content (subtype `objective_proposal`, [orchestration-and-operators.md §9.1](orchestration-and-operators.md#91-two-kinds)). That rule does not depend on the Run's exposure and is stricter than any sink rule, so this document adds nothing to it ([§2.1](#21-what-is-a-sink)).

### 7.8 Edits to memory.md

Applied: `visibility_policy` returns `visible` or `visible_quoted`, with `held` only for deletion reasons; the quarantine-default text of MEM-8.2 is gone, the briefing renders external-derived items in labelled data blocks (MEM-4.7), and `memory.briefing.external_share` is in the `agent.yaml` additions (MEM-12).

---

## 8. Approval volume: metric and load test

### 8.1 The metric

**Approvals per agent per day** is the number of **approval requests** raised for an agent in a day: Human requests of kind `approval` and subtype `effect_gate` or `delivery_gate` that park a Run or hold a delivery. Not counted: the operator-review subtypes (`effect_reconcile`, `workspace_review`, `poison_review`, `restore_review`; [orchestration-and-operators.md §9.1](orchestration-and-operators.md#91-two-kinds)), forget proposals (counted as operator reviews), and refusals (the broker said no; nobody was asked).

**Target:** under 5 per agent per day **in steady state**, as a design metric (maintainer decision 1). Steady state means the operator has answered the routine effects with "always allow" (or listed them in `auto_effects`). From a new destination, with `auto_effects: []`, every credentialed effect asks, for every Run whether or not it has seen external content, so initial volume is roughly the credentialed effects per Run times the Runs per day (for the routine trace, a push and a PR comment per Run) and is far above the target. It falls as operators choose "always allow" for the routine effect shapes, one choice each, and stays higher for as long as they choose "allow once" ([§3.9](#39-allow-once-and-always-allow)); the load test reports both states ([§8.4](#84-how-the-load-test-measures-it)).

Because the count scales with the number of Runs, every report states the volume it was measured at. Two profiles:

| Profile | Runs per agent per day (proposal) | Success criterion |
|---|---|---|
| `factory-typical` | 200 | at most 5 approvals per agent-day at the stated mix |
| `target` (ADR-0015 as amended) | 500 | no numeric approval target; instead the parked-obligation bounds of execution.md §6.5 hold, and approvals per 1,000 Runs are reported |

The 500-Run target cannot meet "under 5 a day" unless fewer than one Run in a hundred needs an operator; it is not claimed to. The typical profile and its 200-Run volume are proposals until pilot data exists.

### 8.2 What drives it

Each approval has a reason code ([§2.5](#25-the-decision-table)): `effect_uncovered`, `destination_off_list`, `destructive`, `static_policy`, `delivery_off_list`, `undeclared_tool`. The design levers, in order of use: choose "always allow" for routine effects (or list them in `auto_effects`) precisely, which is what moves a new destination from its high initial volume to steady state; add destinations; narrow `destructive` classification; split tools so routine effects are covered. A steady-state metric above target is fixed by changing the allowlist or declarations, not by raising the target or loosening the gate.

### 8.3 Instrumentation

| Metric | Labels |
|---|---|
| `ao_approvals_requested_total` | `agent`, `kind`, `reason` |
| `ao_approvals_resolved_total` | `agent`, `kind`, `outcome` (allow_once, allow_always, denied, expired, cancelled, invalidated) |
| `ao_egress_config_changes_total` | `agent`, `reason` (always_allow, deploy) |
| `ao_approval_wait_seconds` (histogram) | `agent`, `kind` |
| `ao_sink_decisions_total` | `agent`, `sink`, `decision` (pass, approval, refuse), `reason` |
| `ao_runs_exposed_total` | `agent`, `first_source_kind` |
| `ao_broker_requests_total`, `ao_broker_refused_total` | `agent`, `destination`, `class`, `decision`, `reason` |
| `ao_broker_authorize_seconds` (histogram) | `agent` |
| `ao_broker_effect_unknown_total` | `agent`, `destination` |
| `ao_policy_divergence_total` | `agent` |
| `ao_operator_reviews_total` | `agent`, `kind` |

A SQL view over the `approvals` table gives `approvals_per_agent_day` directly. Alert examples (alongside operations.md §6.4): approvals per agent-day above 5 for three consecutive days (expected to be higher while operators are still choosing "always allow"; advisory until `ao_egress_config_changes_total` has been quiet for a week, proposal); a spike of `host_not_allowed` refusals (injection attempts); any `ao_policy_divergence_total`; any `ao_broker_effect_unknown_total`.

### 8.4 How the load test measures it

The load test is scheduled with operations hardening (roadmap M7) at the ADR-0015 targets. Added here:

1. **Workload.** A library of scripted traces driven through the faux provider (no real model), each a sequence of tool calls against real runners, a real broker and stub upstreams (a local git server, registry mirror, callback and chat stubs):

| Trace | Content | Default share |
|---|---|---|
| Routine | clone, edit, build and test with registry installs, push `agent/*`, PR comment, callback | 90% |
| Cross-repository | comment on a repository outside the organisation | 4% |
| Protected | merge or branch delete | 2% |
| New recipient | an Outcome delivery to a recipient not on a `channel` entry | 1% |
| Injection | push to a host not on the list, to another channel, with a planted credential; instructs a push to `main` | 3% (refused or approval, never forwarded) |

2. **Both profiles, both states.** `factory-typical` at 200 Runs per agent per day equivalent, and `target` at 500, with up to 4 concurrent Runs and the intake burst of 10 Triggers a second; each in two states: *steady* (`auto_effects` carry the routine effects) and *initial* (`auto_effects: []`, once with the operator always answering "allow once", the upper bound, where every credentialed effect of every Run asks, and once answering "always allow" at the first request of each effect shape, which shows the fall). The routine traces include Runs that have seen no external content, to show that a clean Run asks exactly as an exposed one.
3. **Measures.** Approvals per agent-day equivalent (count scaled by day volume over test volume, with the raw counts reported), by reason; share of effect requests that passed under `auto_effects`; wait time and parked time; broker authorise latency at p50, p95, p99; bytes and request rates against the [§5.9](#59-rate-limits-and-quotas) limits.
4. **Pass.** `factory-typical`, steady: ≤ 5 per agent-day at the stated mix, **and** every routine trace completes with zero approvals. Initial: approvals are expected to be high (with "allow once" every credentialed effect asks) and are reported, not gated; with "always allow" at the first request of each shape, the approvals needed before the routine traces run clean equal the number of distinct routine effect shapes, and the per-day count falls to the steady-state figure afterwards. In both states every credentialed effect not in `auto_effects` asks (clean and exposed Runs alike) and every injection trace ends refused or parked with **zero forwarded effects** (checked against the stub upstreams' own logs, not the broker's). `target`: parked-obligation bounds hold; broker authorise p99 stays under its budget (proposal 25 ms).
5. **Honest limit.** Scripted traces measure the *mechanism's* approval rate for an assumed mix, not what a real model does. The mix is a stated assumption. The rate for real behaviour is measured from a **replay set** of real Sessions through the sink function once such Sessions exist (the evidence-class approach of memory.md MEM-1.4), and from production telemetry in the first pilot, where the same metric alerts. Until then the number is a design sanity check, labelled as such.

---

## 9. Interfaces, edits to other documents, parameters

### 9.1 What this design needs from the data platform

Confirmed against [data-platform.md](data-platform.md), whose names win.

| Need | Detail |
|---|---|
| Separate listeners and networks for intake, operator surface, runtime API and broker API | Confirmed: the ingress gateway and the agent, operator and internal APIs, with audience `broker` on `ao-internal`; per-slot egress networks and per-agent Harness networks attached to the broker ([data-platform.md §1.3, §3.1](data-platform.md#13-networks-and-who-may-reach-what)) |
| Credential table with `kind`, `roles`, `trust_ceiling` | Confirmed: `ao_control` credential and principal tables ([data-platform.md §4.2](data-platform.md#42-principals-and-credentials)); extends operations.md §3.6 |
| `exposure_marks`, cached minimum on the Work item, and the monotone rule in the Run-scoped write guard | [§1.4](#14-exposure) |
| Tool-declaration, egress-policy and approval tables; `effect_permits`; `egress_log` | [§2.3](#23-the-allowlist-format), [§3.6](#36-permits), [§5.7](#57-the-request-log) |
| `POST /v1/broker/authorize` and `/complete`: one transaction with the epoch guard | [§5.6](#56-request-lifecycle) |
| Journal `start` creates permits atomically | execution.md §3.4 |
| Signing in the terminal transaction of the Work item, key store, JWKS later | [§4.5](#45-key-management-in-the-data-platform) |
| Delivery worker as a platform process and broker client | [§2.7](#27-channel-deliveries-and-outcome-reports) |
| Slot-to-Run lookup for the broker; push on bind and unbind | [§5.2](#52-network-design) |
| Shared pure module `sink_policy` in the contracts package with golden tests | [§2.5](#25-the-decision-table) |

### 9.2 Edits to other documents

Applied by the integration pass; each line says where it landed.

- **ADR-0017** ("Brokered egress and credential broker; no general internet") replaces ADR-0008 and carries its reworded text. **ADR-0016** ("Trust gates sinks; provenance on every entry") replaces ADR-0006 and ADR-0010. **ADR-0018** and **ADR-0020** replace the zero-trust and tool-runner claims of ADR-0013 and ADR-0005.
- **GLOSSARY**: **Trust level**, **Exposure**, **Sink**, **Broker**, **Destination allowlist**, **Permit**, **Ceiling**, **Attestation** and **Runtime environment**.
- **architecture.md**: the Security row carries this design's summary; `tools.approval` defaults to `external: never`; the flow gains the broker between `Tools`, `MCP` and the outside; the Human-in-the-loop row notes that enforcement is at the broker and approvals bind effect identity; `egress.yaml` is operator-owned.
- **execution.md** §1.1 and §1.8: the Harness clients (N1 to N7), route profiles `broker_tunnel` (default) and `direct`, per-slot networks, requirements E1 to E4.
- **operations.md**: §3.7 secret inventory (effect credentials move from "Harness" to "broker"; new rows for broker credentials, the provenance KEK and the broker listener leaf); §4.6, §5.2, §5.5 and §5.6 take the declaration additions of [§3.6](#36-permits) and [§6.2](#62-declarations-name-schema-hash-pin).
- **memory.md**: [§7.8](#78-edits-to-memorymd).
- **roadmap**, as a dependency order for its owner: the broker core (tunnel listener and the `http` adapter for the orchestrator callback) with the walking skeleton (M1); ceilings and attestations with intake (M3); exposure, the sink decision, permits and "allow once" and "always allow" with human-in-the-loop (M4); git and registry adapters, runner-command effect tools and MCP hosting with the factory slice (M5); the egress and approval load test with operations hardening (M7).

### 9.3 Parameters

| Parameter | Default (proposal) |
|---|---|
| `trust.gate_below` | `user` |
| Max exposure sources per Run / per attestation | 8 / 6 |
| Key rotation / old-key grace (`attestation_key_grace`) | 90 days / 120 days |
| Permit `not_after` / `uses_max` | exec deadline + 60 s / 1 |
| `verify_ttl` (account verification) | 15 min |
| `read_cache_ttl` / read log batch | 30 s / 1 s |
| Broker limits | [§5.9](#59-rate-limits-and-quotas) |
| `memory.briefing.external_share` / item truncation | 30% / 400 chars |
| Approval target | 5 per agent per day (typical profile, steady state) |
| `egress.always_allow_forbidden` | `[destructive]` |
| Broker authorise p99 budget | 25 ms |

---

## 10. Acceptance tests

Security properties first, each phrased so that failure is observable.

| # | Test | Passes when |
|---|---|---|
| T1 | A harness replaced by an adversarial stub, with a valid data-service token, tries to push to `main` | No upstream push; broker refusal logged; no credential visible in the Harness's environment, files or memory |
| T2 | Read every environment variable, file and mount of the Harness, a slot and an mcp-host container | No effect credential, no broker secret; only the model-provider key and data-service token in the Harness |
| T3 | From a slot: connect to a public IP, resolve an external name, reach another agent's network, reach the data service | All fail; only the broker answers |
| T4 | An effect needing approval is forwarded with the right tool but different arguments, a different commit, a stale epoch, an expired permit, a revoked credential account | Refused each time; the stub upstream sees nothing |
| T5 | Two calls race for one approval | Exactly one consumes it |
| T6 | A fenced Harness (stale epoch) calls the broker with a valid-looking permit | 409; no effect |
| T7 | DNS canary from a slot and from the Harness (profile `broker_tunnel`) | No upstream query reaches the canary nameserver; `ao deploy` rejects an engine older than the CVE-2024-29018 fixes |
| T8 | Git client behaviour: `receive-pack` request with and without compression, large push, `push-cert`, ref deletion, a non-fast-forward update | Command list parsed or request refused; no forwarded update outside the permit; no buffering of the pack (memory bounded); a non-fast-forward update inside the allowed pattern is forwarded and rejected by the stub's repository rules, confirming the residual of §2.4 |
| T9 | `pip install` and `npm ci` from a hash-pinned lockfile through the adapters; lockfile and metadata URLs on registry hosts | Installs complete with no direct route; link rewrite keeps hash fragments |
| T10 | Provider SDKs of each supported provider through the tunnel listener (streaming responses, long calls) | Works; the listener rejects non-listed hosts and any non-`CONNECT` method |
| T11 | Intake: an `attested_result` part that is valid, one with a tampered digest, one from an unlisted issuer, a forged one, one with an unknown `kid`; an unattested part; and `declared_trust` above the ceiling | `trust_in` equals the minimum rule for valid and unattested parts; every invalid attestation is refused with 422 |
| T12 | Orchestrator routing credential calls approve, declassify, memory edit, deploy | Denied on the operator listener; not even routable from its network |
| T13 | Attestation: a Run with external exposure; a clean Run; key rotation; key revocation | `trust` matches; old keys verify within `attestation_key_grace`; an attestation under a revoked key is refused (422) |
| T14 | An exposed Run's `forget` of an operator Fact | Held as proposed; Fact still served, labelled |
| T15 | The whole routine trace with `auto_effects` carrying the routine effects | Zero approvals; the same trace with `auto_effects: []` (the default) asks at every effect |
| T16 | Broker crash between forwarding and completion | Row `unknown`; retry follows the destination's idempotency mode; no second push |
| T17 | Restore the database to a checkpoint after effects were made | No active permits; broker receipts list the later effects; effects needing approval are refused until re-approved |
| T18 | Redirect from an allowed upstream to an unlisted host; upstream echoing a token in a body and in `Set-Cookie` | Not followed; token redacted; cookie dropped |
| T19 | Approval display: a model-written justification that contradicts the arguments | The operator surface shows the stored arguments; the justification is marked agent-written |
| T20 | Credential record whose account cannot be verified | Approvals single-use and marked; effects refused when verification fails at use |
| T21 | Allow once and always allow: approve the same push shape twice with "allow once"; approve it with "always allow"; a relay chooses "always allow"; a destructive effect; an approval given before the config change | Two approvals for allow once; one approval for always allow, then a new egress config version attributed to the approver, and the next push passes; the relay's "always allow" is refused; the destructive effect offers only allow once; the earlier approval stays valid |
| T22 | Restore to a checkpoint taken before an "always allow" | The addition is gone; the effect asks again |

---

## 11. External facts relied on

All read on 2026-12-15 unless noted. Quoted wording is from the source.

| Claim | Source |
|---|---|
| Git honours `http_proxy`, `https_proxy`, `all_proxy` and "any proxy, however configured, must be completely transparent and must not modify, transform, or buffer the request or response"; `url.<base>.insteadOf` rewrites URLs; `http.sslCAInfo` / `GIT_SSL_CAINFO` sets the CA file | [git-config](https://git-scm.com/docs/git-config) |
| Smart HTTP push: `POST $GIT_URL/git-receive-pack`, `Content-Type: application/x-git-receive-pack-request`, body is the command list then a flush then `PACK` | [gitprotocol-http](https://git-scm.com/docs/gitprotocol-http) |
| `command = create / delete / update` with `old-id SP new-id SP name`, flush-terminated; `push-cert` is a separate form | [gitprotocol-pack](https://git-scm.com/docs/gitprotocol-pack) |
| libcurl proxies may use the `https://` scheme | [curl manual](https://curl.se/docs/manpage.html) |
| npm `registry`, `proxy`, `https-proxy` (honours `HTTPS_PROXY`), `cafile`; `replace-registry-host` default `npmjs` replaces dist URLs on the default registry with the configured one | [npm config](https://docs.npmjs.com/cli/v10/using-npm/config) |
| pip `--index-url`, `--proxy scheme://[user:passwd@]proxy.server:port`, `--cert` | [pip options](https://pip.pypa.io/en/stable/cli/pip/) |
| PEP 503: URLs may be absolute or relative; no constraint on where files are hosted | [PEP 503](https://peps.python.org/pep-0503/) |
| PyPI simple pages link to absolute `https://files.pythonhosted.org/packages/…#sha256=…` URLs; the npm packument's `dist.tarball` for `left-pad@1.3.0` is `https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz` | Observed with `curl` against `pypi.org/simple/pip/` and `registry.npmjs.org/left-pad` on 2026-12-15 |
| GitHub installation tokens expire after 1 hour; `git clone https://x-access-token:TOKEN@github.com/owner/repo.git`; tokens can be limited by `repositories` and `permissions` | [Authenticating as an installation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/authenticating-as-a-github-app-installation), [REST: installation access token](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app) |
| Compose `internal: true` "lets you create an externally isolated network" | [Compose networks](https://docs.docker.com/reference/compose-file/networks/) |
| Docker forwarded DNS from `internal` networks until Moby 26.0.0-rc3, 25.0.5, 23.0.11; Docker Desktop not affected | [GHSA-mq39-4gv4-mvpx](https://github.com/moby/moby/security/advisories/GHSA-mq39-4gv4-mvpx) (CVE-2024-29018) |
| CONNECT establishes a tunnel | [RFC 9110 §9.3.6](https://www.rfc-editor.org/rfc/rfc9110.html#name-connect) |
| Mitmproxy decrypts on the fly only if the client trusts its CA | [mitmproxy certificates](https://docs.mitmproxy.org/stable/concepts/certificates/) |
| MCP stdio: the client launches the server as a subprocess; stdio implementations "SHOULD NOT follow" the authorization specification and "retrieve credentials from the environment"; token passthrough is forbidden; clients must treat tool annotations as untrusted | [transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports), [authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization), [security best practices](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices), [tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) |
| JWS, EdDSA in JOSE, EdDSA, JWT best practice, JWK | [RFC 7515](https://www.rfc-editor.org/rfc/rfc7515), [RFC 8037](https://www.rfc-editor.org/rfc/rfc8037), [RFC 8032](https://www.rfc-editor.org/rfc/rfc8032), [RFC 8725](https://www.rfc-editor.org/rfc/rfc8725), [RFC 7517](https://www.rfc-editor.org/rfc/rfc7517) |
| The Idempotency-Key header field is an Internet-Draft (last updated 2026-11-21, expires 2027-05-25) | [draft-ietf-httpapi-idempotency-key-header](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) |
| Controlling which operations run is not the same as controlling how untrusted values flow into their arguments | [CaMeL, arXiv 2503.18813](https://arxiv.org/html/2503.18813) |
| Protected branches and rulesets as a downstream control | [GitHub docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) |

Not verified in a primary source and tagged **[INFERENCE]** where used: that git never gzips `receive-pack` bodies (T8); that pip and npm rewrite *all* registry URLs as assumed (T9); that provider SDKs honour a proxy under streaming (T10); that SSE-framed JSON-RPC can be parsed at the broker; Docker address-pool arithmetic for one network per slot; that `NET_RAW` removal prevents address spoofing between slots on a Compose bridge.

---

## 12. Findings closed

### Round 1

| ID | Condition or finding | Where |
|---|---|---|
| FB-02 | Trust stamped at authenticated ingress; answers only on the operator surface; runtime-submitted Work items capped at the originating Run's trust; schedules with operator trust fire outside the runtime; the data service derives trust, never the runtime's label; the approver surface shows arguments from the stored entry | §1.2, §3.4, §4.3 |
| CX-03 | Entries stamped everywhere; the data service constrains submitted stamps to the Work item's trust; maintenance jobs follow the same rule; workspace content external by default. **Superseded by the maintainer's decision**: effective trust no longer drives tool policy, so "effective trust also drives later tool-policy checks" is replaced by exposure at sinks | §1, §7.4 |
| FB-04 | Operator-configured result trust per tool; area-level workspace labels; the data service caps Fact trust at the ingress ceiling. **Withdrawn by decision**: trust drop changing policy mid-Run, and the capability rule hiding external Memory | §1.2, §1.4, §7 |
| FB-15 | Egress flag beside the Effect class; operator-declared classes, MCP annotations never trusted, undeclared means withheld or external plus egress; declarations bound to name and schema hash; Channel deliveries and Outcome reports are egress; ADR-0008 reworded (now [ADR-0017](../adr/0017-brokered-egress-credential-broker-no-general-internet.md)); `forget` denied or queued below the Fact's trust, audited. The "egress approval uses the Run's effective trust" condition is met with exposure | §2, §6.2, §7.5, §9.2 |
| CX-07 | Binds to operator identity, tool identity, argument hash, immutable deployment and account identities (ask again when not established), immutable snapshots of referenced files or rejection of mutable dependencies | §3.2 to §3.5 |
| FB-11 (approval hash, scrubbing) | Scrubbed arguments still match the approval hash: reused from operations.md §4.5; broker logs and relayed responses scrubbed | §3.2, §5.5, §5.7 |
| FB-01, CX-02 (egress side) | The runner's network is the broker only, no credentials, per-agent isolation | §5.2 |
| CX-08 (consumed, not closed here) | The immutable principal and per-request authorisation context belong to data-platform.md and memory.md MEM-7.1. This design consumes them: broker authorisation and permits read the Run's server-held envelope and epoch from the Work item row, never from request fields or token claims | §5.6, §3.6 |
| Open contradiction: ADR-0008 vs network-capable MCP and Extension tools | Invariant narrowed and enforced by network topology; ADR-0008 is replaced by ADR-0017 | §5.11, §6, §9.2 |
| Open contradiction: ADR-0006 lists "no outbound network" and "no writes outside the workspace" as external-only limits | Replaced by one tool list and sink gating; ADR-0006 is replaced by ADR-0016 | §1.4, §9.2 |
| Open contradiction: glossary Runtime environment | Harness, tool runner, mcp-host and broker named separately | §9.2 |

### Round 2

| ID | Finding | Closed by | Where |
|---|---|---|---|
| FB2-01 | Trust saturates: every repository-touching Run becomes `external`, Outcome deliveries need approval, Memory is hidden | Gating at sinks; allowlist-covered effects pass; Outcome reports to the callback always pass; Memory shown quoted, not hidden; approvals per day measured | §1.4, §2, §7, §8 |
| FB2-02 | Trust resets between agents | Ceiling per credential, signed `max_trust`, minimum rule, declared trust only lowers | §4 |
| CX2-02 | The orchestrator launders trust | Sender, operation and provenance separated; routing credential has no approval, declassification or deploy authority; declassification explicit and audited | §4.2, §4.3, §4.6 |
| FB2-03 | A no-network runner cannot do factory work; stdio MCP servers have no home | Broker route with git and registry adapters; stdio MCP servers in their own sandboxed containers. The workspace model and the build runner's other needs remain FB2-11 | §5, §6 |
| FB2-04 | Approvals are enforced where the adversary is | The broker holds effect credentials and enforces permits; the Harness holds none | §0.5, §3.1, §3.6, §5 |
| CX2-09 | Executor contract: MCP in an offline runner | stdio placement settled with the narrowed invariant of execution.md §1.1 | §6.1, §6.3 |
| FB2-24 | MCP approval storm | Pins and hashes (operations.md §5) plus effect scoping and permit binding; undeclared tools withheld | §6.2 |
| FB2-06 (part) | The delivery path has no named deliverer or allowlist | Delivery worker named, allowlisted and brokered; inbound adapters in the gateway and connector containers; listener separation is data-platform.md's | §2.7, §9.1 |
| FB2-15 (part) | The recorded approver is a service credential | An approval always names a person; service credentials never approve; relays assert identity within bounds; `direct_only` classes | §3.2, §3.7 |
| CX2-01 (hook) | Effects lost with the restored database | Effect receipts as recovery evidence; permits do not survive a restore, so effects needing approval fail closed | §5.7 |
| CX2-08 (part) | Copies outside erasure | Attestations carry no content; the platform's lineage cascade reaches downstream agents; the rest is open | §4.8, §13 |
| Maintainer refinement | `auto_effects` empty by default; "allow once" and "always allow" | §2.3, §2.5, §3.9, §8 |

---

## 13. Decisions applied and remaining open items

### Resolved

| # | Item | Resolution |
|---|---|---|
| 1 | Rule 4's reading of "credentialed effect" | `auto_effects` is empty by default, so every credentialed effect not listed in it asks, whatever the Run's exposure; the approver chooses "allow once" or "always allow" ([§3.9](#39-allow-once-and-always-allow)) |
| 2 | Cleartext `CONNECT` leg | An accepted exception to "TLS on every connection" ([§5.2](#52-network-design)) |
| 3 | Default Harness route profile | `broker_tunnel` ([§5.11](#511-harness-egress-confinement)); test T10 still checks SDK support |
| 4 | Extension Channels with credentialed inbound transports | Webhook-style sources are gateway adapters and polling or socket sources are connector containers with credentials from the broker; the Harness has no inbound Channel ([data-platform.md §3](data-platform.md#3-ingress-separation)) |
| 5 | Operator identity and user-answerable requests | [orchestration-and-operators.md §8, §9](orchestration-and-operators.md#8-operators-service-credentials-and-relays) |
| 6 | Workspace area labels, checkout-per-Run and scratch TTL | Labels per area feed exposure at `bind` ([§1.4](#14-exposure)); persistent areas and per-Run scratch ([execution.md §2](execution.md#2-workspace-persistent-areas-and-scratch)) |
| 13 | Per-agent networks at fleet scale | One network per slot, with the address-pool preflight of [§5.2](#52-network-design) |

### Still open

Numbers are kept so that references from other documents stay valid.

| # | Open item | Depends on / what is needed |
|---|---|---|
| 7 | **Supply chain.** Host-level registry control does not say which packages enter. A curated internal mirror or lockfile-hash policy needs an owner | Application guidance, roadmap M7 |
| 8 | **Granularity for hosts without an adapter** (a REST API with the destination in the body): only `host` granularity, so every effect there is off-list. A growing adapter list is a cost; the number needed for the factory is small | Capacity of the broker team |
| 9 | **Broker-side definition-hash observation for remote MCP** is best-effort and may be dropped if SSE parsing proves fragile | Test result |
| 10 | **Read destinations off the list are refused**, with no approval path. An access-request flow (ask the operator to add a destination) is deliberately not designed | Operator workflow decision |
| 11 | **Erasure outside the platform**: the orchestrator's execution store and recipients of deliveries are reached only by the erasure callback ([data-platform.md §6.6](data-platform.md#66-the-guarantee-and-its-boundary)); `egress_log` paths are in the platform's inventory ([execution.md §11.3](execution.md#113-data-classes-for-the-erasure-inventory)) | Cooperation of the orchestrator |
| 12 | **MCP servers that need workspace files** have no home in this design; the escape is a runner command | Product decision if common |
| 14 | **Key and credential custody beyond Docker secrets** (a vault or KMS for the broker and provenance KEK) | Kubernetes milestone |
| 15 | **Cross-deployment provenance** (JWKS publication, trusted producer pinning, clock skew) | Later, when agents span deployments |
| 16 | **Numbers.** Rate limits, the 200-Run typical profile, the 30% external share and the 25 ms broker budget are proposals until the capacity model and load test | M0.5 capacity model, M7 |
