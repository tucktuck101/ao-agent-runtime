# Distributed as a GitHub template repository

New agent projects start by creating a repository from this one ("Use this template"), not by installing `ao_runtime` from a package index. Each project owns `agent/` (its application layer) and keeps `src/ao_runtime/` and `pi/` as shared foundations that it does not edit, so a later diff against the template shows only the project's own changes. This keeps the starting experience to one clone. The repo also stays readable as a portfolio piece.

## Considered Options

- **Published `ao_runtime` package plus a project generator.** This gives cleaner upgrades: bump a version instead of merging template changes. It was deferred until the runtime API is stable enough to version. The `src/` layout and `uv_build` backend keep this option open.
