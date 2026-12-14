# Docker deployment

Docker is the initial supported deployment environment ([vision](../../docs/vision.md#deployment-model)). Not yet implemented.

The image will contain Python (runtime), Node.js (Pi harness, pinned by `pi/package-lock.json`) and the project's `agent/` directory. Planned properties:

- One container per agent; each has its own lifecycle and state volume.
- Runs as a non-root user; agent state, Pi sessions and Pi config on a mounted volume, never the host `~/.pi/agent`.
- Credentials passed as environment variables or secrets, not baked into the image.
- Graceful shutdown on `SIGTERM`, restart handled by the container restart policy.
- Nothing in `src/ao_runtime/` depends on Docker; other hosts must remain possible.
