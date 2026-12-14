# Own provider interface over official SDKs

The Harness defines its own message, event and provider interface, as Pi does with pi-ai. Each LLM provider is an adapter over that provider's official Python SDK, starting with `anthropic` and `openai`; the latter also covers OpenAI-compatible servers. Owning the interface keeps prompt caching, thinking, and stop and error semantics under our control, which matters for long-running agents. Official SDKs avoid re-implementing each provider's HTTP API, streaming and retries.

## Considered Options

- **LiteLLM.** Rejected because it is a heavy dependency, its OpenAI-shaped lowest-common-denominator semantics hide provider-specific features, and it has had supply-chain incidents.
- **Raw HTTP clients.** Rejected because we would re-implement what the official SDKs already maintain.
