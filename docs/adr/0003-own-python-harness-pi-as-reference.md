# Own Python harness, with Pi as the reference architecture

This project builds its own agent harness in Python, designed from the start to be always-on. The always-on capabilities (lifecycle, Triggers, the Work item queue, objectives, human-in-the-loop, state) are part of the harness itself, not a runtime wrapped around it. [Pi](https://github.com/earendil-works/pi) is the reference architecture: we study how it solves the agent loop, sessions and compaction, tools, skills, extensions and providers, and borrow ideas freely. We do not port its code or aim to match its behaviour. The maintainer works in Python, and wants full control over every part of the harness without having to work through another project's extension points or release cycle.

## Considered Options

- **Upstream Pi driven over RPC from Python, plus a thin TypeScript bridge extension.** Rejected because harness behaviour could only change through TypeScript extensions or upstream contributions, and the always-on capabilities would always be a wrapper outside the harness.
- **A full Python port of Pi, faithful to Pi and checked with differential tests.** Rejected because about 100k lines would be ported to match upstream behaviour that an always-on agent does not need, before any always-on work could start.

## Consequences

- **Vision superseded in part.** The vision's "Pi native first" principle, its success criterion about adopting upstream Pi improvements, and its three-layer split (Application / Runtime / Pi) no longer apply. There are two layers: Application and Harness.
- **No upstream dependency.** Upstream Pi improvements are not adopted automatically; they are a source of ideas.
- **Licence.** Copying any Pi source code requires keeping its MIT notice in `THIRD_PARTY_NOTICES.md`.
