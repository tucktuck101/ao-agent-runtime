# The bash Tool runs as an unprivileged user; the Agent's state sits in a root-only folder

The Agent runs as root so it can write `permissions.yaml`, Memory and the database; the commands the `bash` Tool runs go to the unprivileged user `tool` (via `user=`/`group=`/`extra_groups=[]` when the Agent is root, a no-op otherwise). That alone closes `/proc/<pid>/environ` (#18), but not the folders: on Colima a bind mount (virtiofs) shows every file as `root` and ignores permission bits inside the container, so a non-root user could still write `/config` and `/memory`. So the container mounts config, Memory and the data volume under `/srv/pukumahi`, a `0700` folder in the image's own filesystem, which the kernel does enforce.

## Considered Options

- **Root-owned `0755` `/config`, `/memory`, `/data`** (the proposal in #19). Rejected because it does not hold on Colima bind mounts, as above.
- **`:ro` bind mounts, or `CAP_SYS_ADMIN` and a per-command mount namespace.** Rejected: the Agent itself must write the first two, and the capability widens the whole container for a feature a hidden folder gives for free.
- **`chown` workspace files to the Tool user.** Not needed on Colima, where the Mac decides who may write; on a Linux host set `PUKUMAHI_TOOL_UID` to the workspace owner.

## Consequences

Commands cannot read config, Memory or the database either, only write the workspace. `GITHUB_TOKEN` stays in the commands' environment because `gh` needs it, so the README recommends a fine-grained read-only token.
