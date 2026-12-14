# Layered tool isolation inside the Harness process

Tool calls run in the same process as the Harness, which holds provider credentials and state, so an unattended agent that reads untrusted input is open to prompt injection. Isolation is therefore layered:

- Built-in shell and file tools run as subprocesses confined to a workspace directory, with a scrubbed environment that contains no credentials.
- Every tool call passes a policy check: an allow or deny list in configuration, plus optional Extension hooks.
- Policy can require human approval for chosen tools.
- The container is the outer wall: a non-root user, with only the volumes the agent needs.

## Considered Options

- **Container boundary only.** Rejected because a prompt-injected agent could read credentials and state inside the container.
- **A separate sandbox per tool call (gVisor, Firecracker, a second container).** Rejected for now as heavy, and because it ties the Harness to particular infrastructure. The policy layer leaves room to add a sandboxed tool executor later.
