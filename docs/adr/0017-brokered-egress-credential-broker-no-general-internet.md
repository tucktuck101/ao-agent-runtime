# Brokered egress and credential broker; no general internet

Web access is the easiest way for a prompt-injected agent to steal data or pull in hostile content, and credentials inside the Harness or tool runner are one compromise from theft. Neither the Harness nor the tool runner has general internet access. The tool runner reaches the network only through the platform's egress broker, which allows only each agent's allowlisted hosts and destinations, holds every effect credential and injects it, and refuses credentialed effects that need approval unless a matching consumed approval exists for the exact operation. For every credentialed HTTP effect the tool sends only the operation reference and arguments and the broker builds the outbound request itself (method, URL, body and a closed per-adapter header set); caller-supplied headers are never forwarded on effect requests. Every slot and Harness network is `internal` and sets the Docker bridge option `gateway_mode_ipv4=isolated` (Docker Engine 28+), so the bridge has no host address and no host service is reachable. Outbound delivery of Results runs in the broker process as a separately scheduled, bounded module that holds the callback signing secrets; authenticated outbox delivery is not subject to the tool sink rules, while tool traffic to a callback URL follows the ordinary rules. The Harness holds only its model-provider key and its data-service token, and reaches its provider through the broker's tunnel. Extension code receives a broker client, not secrets. The web tool interfaces still answer "under development"; a purpose-built web capability (modelled on [vercel-labs/agent-browser](https://github.com/vercel-labs/agent-browser)) comes later as a broker destination class, not a bypass.

Later: MCP hosting. When built, one Run owns a host at a time (exclusive leasing), the server's environment holds no secrets, and the broker injects credentials.

Details: `docs/design/trust-and-egress.md` (§5).

## Considered Options

- **No internet access by any means, with Extension tools trusted to make their own calls** (the earlier ADR-0008). Dropped because the factory's tools need git, issue trackers and chat, the credentials for them had to live in the Harness, and Extension code could reach anywhere.
- **Leave the network open.** Rejected: shell tools would give the agent unguarded web access.
- **Translating effect requests in the runner and forwarding the caller's headers through the broker.** Dropped: a method-override or similar header could make the request differ from the approved operation; the broker constructing the request closes that class.
- **A per-tool proxy inside the Harness.** Rejected: it sits in the process the design treats as untrusted.
- **A separate delivery worker process.** Dropped: one more service and a second holder of callback secrets; the broker already is the platform's only egress path.
- **MCP hosts in sandbox containers behind the broker in v1.** Deferred to Later: the first factory slice needs none, and hosting adds a container class, leasing and credential-injection rules.

## Consequences

- The `CONNECT` request line on the isolated internal network is cleartext, which is acceptable because single-host Compose has no internal TLS (ADR-0018); the TLS inside the tunnel is end to end.
