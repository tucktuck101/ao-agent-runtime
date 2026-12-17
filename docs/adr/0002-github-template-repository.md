# Distributed as a GitHub template repository

New agent projects start by creating a repository from this one ("Use this template"), not by installing `pukumahi.harness` from a package index. Each project owns `agent/` (its Application) and keeps `src/pukumahi.harness/` as a shared foundation that it does not edit, so a later diff against the template shows only the project's own changes. This keeps the starting experience to one clone. The repo also stays readable as a portfolio piece.

## Considered Options

- **Published `pukumahi.harness` package plus a project generator.** This gives cleaner upgrades: bump a version instead of merging template changes. It was deferred until the Harness API is stable enough to version. The `src/` layout and `uv_build` backend keep this option open.
