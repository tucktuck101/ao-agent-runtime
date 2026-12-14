# Brokered egress and credential broker; no general internet

Web access is the easiest way for a prompt-injected agent to steal data or pull in hostile content, and credentials inside the Harness or tool runner are one compromise from theft. Neither the Harness, the tool runner nor MCP hosts have general internet access. The tool runner and MCP hosts reach the network only through the platform's egress broker, which allows only each agent's allowlisted hosts and destinations, holds every effect credential and injects it, and refuses credentialed effects that need approval unless a matching consumed approval exists. The Harness holds only its model-provider key and its data-service token, and reaches its provider through the broker's tunnel. Extension code receives a broker client, not secrets. The web tool interfaces still answer "under development"; a purpose-built web capability (modelled on [vercel-labs/agent-browser](https://github.com/vercel-labs/agent-browser)) comes later as a broker destination class, not a bypass.

Details: `docs/design/trust-and-egress.md` (§5), `docs/design/execution.md` (§1.8).

## Considered Options

- **No internet access by any means, with Extension tools trusted to make their own calls** (the earlier ADR-0008). Dropped because the factory's tools need git, issue trackers and chat, the credentials for them had to live in the Harness, and Extension code could reach anywhere.
- **Leave the network open.** Rejected: shell tools would give the agent unguarded web access.
- **A per-tool proxy inside the Harness.** Rejected: it sits in the process the design treats as untrusted.

## Consequences

- The `CONNECT` request line on the isolated internal network is cleartext, an accepted exception to "TLS on every connection"; the TLS inside the tunnel is end to end.
