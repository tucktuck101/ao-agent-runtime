# Work item trust level gates tool policy

Always-on agents read untrusted content (emails, webhooks, issues, fetched pages) with no human watching, so a prompt injection can turn private data access plus outbound tools into data loss. Each Work item therefore records its provenance and one of three trust levels: `operator`, `user` or `external`. Untrusted content is shown to the model inside delimited data blocks. Tool policy depends on the Work item's trust level: by default, `external` Runs get no shell, no outbound network and no writes outside the workspace, unless the Application allows them for that Trigger. This extends the layered isolation in ADR-0005.

## Considered Options

- **Record provenance for audit only.** Rejected because labels that do not change behaviour do not stop an injection.
- **Full data-flow tracking (CaMeL-style).** Deferred as research-grade. The coarse per-Run trust level does not cover untrusted data fetched during a trusted Run.
