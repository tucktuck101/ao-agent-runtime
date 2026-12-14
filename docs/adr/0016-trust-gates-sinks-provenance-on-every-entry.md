# Trust gates sinks; provenance on every entry

Always-on agents read untrusted content (emails, webhooks, issues, fetched pages) with no human watching, so a prompt injection can turn data access plus outbound tools into data loss or a planted lasting belief. Every Work item, Session entry and Memory item therefore records its provenance and a Trust level (`operator`, `user` or `external`), derived by the data service and never taken from the runtime's label. Trust never removes tools and never hides Memory. A Run's **Exposure** is the lowest trust among everything it has been shown. Effects are gated at **sinks** (broker requests, Channel deliveries, Outcome reports): each agent has an operator-owned destination allowlist whose `auto_effects` default to empty, so every credentialed action that is not in `auto_effects` asks a person for approval, whether or not the Run has seen external content. The approval offers "allow once" (one permit, the intended default) or "always allow", which adds that effect to the destination's `auto_effects` as a versioned, audited egress-config change by the approving operator principal. "Always allow" is never offered for classes in `egress.always_allow_forbidden` (default `[destructive]`), and a relay can only allow once. Exposure does not decide whether a credentialed action asks; it is recorded and still governs the labelling of external-derived Memory and attestation trust on Results. External-derived Memory is stored and retrieved like any other, labelled with its trust and quoted as data, and marks the reading Run's Exposure. An operator can promote one item to raise its trust. Across agents, an Outcome carries signed provenance, and the receiver takes the minimum of the signed trust and the ingress credential's ceiling.

Details: `docs/design/trust-and-egress.md`, `docs/design/memory.md` (MEM-8).

## Considered Options

- **Trust level gates tool policy** (the earlier ADR-0006: `external` Runs get no shell, no outbound network and no writes outside the workspace). Dropped because the limits applied to the Run rather than to where data goes, and could not tell a harmless call from an exfiltration.
- **External Memory is quarantined until an operator promotes it** (the earlier ADR-0010). Dropped because a quarantine hides what the agent has learned from its main work, and an agent that processes external events would learn nothing; labelling plus sink gating covers the harm.
- **Record provenance for audit only.** Rejected because labels that change nothing stop no injection.
- **Ask only when the Run has seen external content.** Dropped in favour of asking for every credentialed action that is not in `auto_effects`: the rule is simpler, does not depend on a derived value being right, and fails closed. The cost is higher approval volume at first.
- **Full data-flow tracking (CaMeL-style).** Deferred as research-grade. Exposure is the coarse per-Run approximation.
- **No Memory from external Runs at all.** Rejected: agents whose purpose is external events would learn nothing.

## Consequences

- Approval volume is high at first, because every credentialed action asks until an operator lists it, and falls as operators choose "always allow".
