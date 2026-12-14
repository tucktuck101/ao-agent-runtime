# No internet access until a dedicated web capability exists

Web access is the easiest way for a prompt-injected or misbehaving agent to steal data or pull in hostile content, so the core Harness gives the agent no internet access by any means. Tool subprocesses run with networking blocked; commands such as `curl` exist but cannot reach the network. The web tool interfaces are present in the Harness, but they only return a statement that the capability is under development and will arrive in a later release. Agents and humans see the same message. Only the Harness itself talks out, to LLM providers, configured MCP servers and OTLP.

Web access will be a later, purpose-built capability: our own browser tool modelled on [vercel-labs/agent-browser](https://github.com/vercel-labs/agent-browser), shipped with security controls designed against exploitation by outsiders and by the agent itself. It comes only once the core is proven.

## Considered Options

- **A Harness egress proxy with a domain allowlist and credentials injected at the proxy, now.** Deferred so that web access gets its own design rather than a generic proxy.
- **Leave the network open until then.** Rejected because shell tools would give the agent unguarded web access in the meantime.

## Consequences

- Python Extension tools run inside the Harness process as trusted code and can make network calls. Keeping those safe is the Application's responsibility.
