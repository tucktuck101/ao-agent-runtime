# Memory inherits source trust; external Memory is quarantined

Memory poisoning outlives the Run that caused it: one injected email can plant a "fact" that steers every later Run. Real incidents have been reported in ChatGPT, Windsurf and Bedrock, and the MINJA and AgentPoison papers demonstrate the attack. Every Memory therefore records the lowest Trust level among the Session entries it was derived from. Memories from `operator` and `user` sources are written normally. Memories from `external` sources are stored in quarantine and shown to no Run until an operator promotes them through a Human request, or a policy allows a specific Trigger source. When injected into a Context, every Memory carries its trust label, and external ones appear as data blocks (ADR-0006). This is the one place we track data flow, which ADR-0006 otherwise deferred.

## Considered Options

- **No Memory from external Runs at all (as Codex does).** Rejected because agents whose purpose is to process external events (emails, alerts, issues) would learn nothing from their main work.
- **Trust labels without quarantine.** Rejected because a label does not stop a poisoned Memory from being retrieved and acted on.
