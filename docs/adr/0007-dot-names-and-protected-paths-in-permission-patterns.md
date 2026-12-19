# Path patterns skip dot-names, and writes to protected paths always ask

`*`, `?` and `**` in a `read`/`write` pattern no longer match a name that starts with `.`, as in shell globbing and gitignore, and a built-in list of protected paths (`src/pukumahi/harness/protected_paths.py`: `.git/`, `.vscode/`, `.envrc`, shell rc files, other agents' config folders, `package.json`, `Makefile`, ...) is checked before any rule for `write`: it always asks and never offers "always allow". A rule cannot lift it, not even one that names the path. Why: `write: "**"` otherwise reaches files that make code run on the Mac later (`.git/config` names programs git runs; CVE-2025-53773, -54135, -59536), and the workspace is a bind mount of a Mac folder, so whatever the Agent writes there the Mac's tools run.

- **Matching.** Names are compared after Unicode decomposition and case folding, because the Mac folder is case- and normalisation-insensitive while the container sees it as case-sensitive (CVE-2025-59944 was a case variant). A protected name counts at any depth. The check walks the path one component at a time, following links, and judges every name it passes (a link's own name and its target's), so neither `agent/x -> ../.git` nor `.vscode -> agent/real` hides it; a path with more than 40 links asks. A link loop is refused.
- **Writes only.** Reading `.git/config` or `package.json` runs nothing, and a read of a protected path is already behind the dot rule for wildcards. A rule that names the path still allows it. This is Claude Code's choice too ("Protected paths" are about writes). The cost of widening later is low (add the check to `read`); the cost of asking on every `package.json` read would make the baseline's `read: "**"` unusable on most projects.
- **Rules from before.** A rule that relied on `*`/`**` for a dot-name stops matching, and one that allowed a protected write stops applying: the Agent asks instead. The person can name a dot-path in a rule (`read: ".github/**"`) but cannot pre-approve a protected write.
- **Not covered.** `bash`: an approved command can still change these paths (the person sees the command). A hard link made earlier to a protected file is not detected.

## Considered Options

- **Deny rules or a protected list in `permissions.yaml`.** Rejected: a list the operator edits can be emptied by an "always allow" that is too broad, which is the failure to prevent; a built-in list cannot.
- **Protect reads too.** Rejected, as above.
- **Match with `pathspec`/gitignore semantics.** Rejected: its `*.py` matches at any depth, and the existing patterns (`*` within one folder) would change meaning for no gain.
