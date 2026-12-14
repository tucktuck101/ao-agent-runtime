"""Tool runner: the supervisor inside each slot and MCP-host container.

Serves the control protocol to the Harness and starts tool processes under an unprivileged uid.
Holds no credentials and no Harness code; its only network route is the egress broker.
"""
