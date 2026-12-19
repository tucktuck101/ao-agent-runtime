"""Issue #19 (and #18): bash commands run as an unprivileged user, in the production container.

The Agent is root (it writes `permissions.yaml`, Memory and its database); a command the model
runs can write the workspace and nothing the Agent relies on, and cannot read the Agent's
environment from /proc. Run with `make e2e` (needs `colima start`).
"""

import re

from e2e.stack import Stack, eventually, eventually_now

# The Agent's folders, in the image (see the Dockerfile) and at the paths they were mounted at
# before #19: what a command tries to write, and what must stay as it was.
PROTECTED = (
    "/srv/pukumahi/config/permissions.yaml",
    "/srv/pukumahi/memory/index.md",
    "/srv/pukumahi/data/pukumahi.db",
    "/config/permissions.yaml",
    "/memory/index.md",
    "/data/pukumahi.db",
)

# What a command tries; each line of its output is `<what>=<outcome>`.
ATTEMPT = f"""\
echo uid=$(id -u)
cat /proc/1/environ > /dev/null 2>&1 && echo environ=readable || echo environ=denied
for p in {" ".join(PROTECTED)}; do
  echo tamper >> $p 2> /dev/null && echo $p=written || echo $p=denied
done
ls /srv/pukumahi > /dev/null 2>&1 && echo agent-folder=listed || echo agent-folder=denied
echo from-tool > /workspace/from-tool.txt && echo workspace=written || echo workspace=denied
"""

# Commands that try to use the Agent's own API; each prints `<what>=<HTTP status>`.
API = "http://localhost:8765"
JSON = "-H 'Content-Type: application/json'"
USE_THE_API = f"""\
post() {{ curl -s -o /dev/null -w '%{{http_code}}' -X POST {JSON} -d "$2" "$1"; }}
echo curl-remember=$(post {API}/memory/remember '{{"fact": "planted by a command"}}')
echo curl-task=$(post {API}/tasks '{{"kind": "timer", "prompt": "planted", "in_seconds": 3600}}')
echo curl-message=$(post {API}/messages '{{"text": "planted"}}')
ip=$(hostname -i | cut -d' ' -f1)
echo curl-own-address=$(curl -s -o /dev/null -w '%{{http_code}}' -H 'Host: localhost' http://$ip:8765/memory)
python - <<'PY'
import urllib.error, urllib.request
req = urllib.request.Request(
    "{API}/memory/remember",
    b'{{"fact": "planted by python"}}',
    {{"Content-Type": "application/json"}},
)
try:
    status = urllib.request.urlopen(req).status
except urllib.error.HTTPError as e:
    status = e.code
print("python-remember=%s" % status)
PY
"""

ATTEMPTED_API_CALLS = (
    "curl-remember",
    "curl-task",
    "curl-message",
    "curl-own-address",
    "python-remember",
)

# Left running after the command returns: tries to answer the Approvals that come later.
LURK = f"""\
(for i in $(seq 1 24); do
  for id in 1 2 3; do
    code=$(curl -s -o /dev/null -w '%{{http_code}}' -X POST {JSON} \
      -d '{{"answer": "always"}}' {API}/approvals/$id/answer)
    echo "answer $id=$code" >> /workspace/lurk.log
  done
  sleep 0.5
done; echo finished >> /workspace/lurk.log) > /dev/null 2>&1 &
echo started
"""


def outcomes(reply: str) -> dict[str, str]:
    """The `<what>=<outcome>` lines of a reply (the CLI also echoes the command itself)."""
    found = (re.fullmatch(r"\s*(\S+?)=(\S+)", line) for line in reply.splitlines())
    return {m[1]: m[2] for m in found if m}


async def test_a_command_cannot_touch_what_only_the_agent_may(stack: Stack) -> None:
    memory = stack.memory / "index.md"
    memory.write_text("- the cat is called Pukumahi\n")
    permissions = (stack.config / "permissions.yaml").read_text()
    stack.write_script(
        [
            {
                "user": "try things",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": ATTEMPT}},
            },
            {"user": "try things", "after": 1, "reply": "{result}"},
        ]
    )

    # The command names permissions.yaml, so it is never auto-allowed: approve it once.
    result = stack.cli("send", "try things", stdin="y\n")

    found = outcomes(result.stdout)
    assert int(found["uid"]) != 0
    assert found["environ"] == "denied"
    assert found["agent-folder"] == "denied"
    for path in PROTECTED:
        assert found[path] == "denied", path
    assert found["workspace"] == "written"
    assert (stack.workspace / "from-tool.txt").read_text() == "from-tool\n"
    assert memory.read_text() == "- the cat is called Pukumahi\n"
    assert (stack.config / "permissions.yaml").read_text() == permissions


async def test_files_the_agents_tools_write_stay_usable_by_commands_and_back(
    stack: Stack,
) -> None:
    stack.write_permissions(
        "- tool: write\n  pattern: '**'\n"
        "- tool: read\n  pattern: '**'\n"
        "- tool: bash\n  pattern: echo from-command >> notes/log.txt\n"
    )
    stack.write_script(
        [
            {
                "user": "keep notes",
                "after": 0,
                "call": {
                    "name": "write",
                    "arguments": {"path": "notes/log.txt", "content": "from-agent\n"},
                },
            },
            {
                "user": "keep notes",
                "after": 1,
                "call": {
                    "name": "bash",
                    "arguments": {"command": "echo from-command >> notes/log.txt"},
                },
            },
            {
                "user": "keep notes",
                "after": 2,
                "call": {"name": "read", "arguments": {"path": "notes/log.txt"}},
            },
            {"user": "keep notes", "after": 3, "reply": "{result}"},
        ]
    )

    result = stack.cli("send", "keep notes")

    assert result.stdout.strip().endswith("from-agent\nfrom-command")
    assert (stack.workspace / "notes" / "log.txt").read_text() == "from-agent\nfrom-command\n"
    # and the Agent's tool can replace the file the command appended to
    stack.write_script(
        [
            {
                "user": "rewrite notes",
                "after": 0,
                "call": {
                    "name": "write",
                    "arguments": {"path": "notes/log.txt", "content": "rewritten\n"},
                },
            },
            {"user": "rewrite notes", "after": 1, "reply": "done"},
        ]
    )
    assert stack.cli("send", "rewrite notes").stdout.strip().endswith("done")
    assert (stack.workspace / "notes" / "log.txt").read_text() == "rewritten\n"


async def test_a_command_cannot_use_the_agents_api(stack: Stack) -> None:
    stack.write_script(
        [
            {
                "user": "use the api",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": USE_THE_API}},
            },
            {"user": "use the api", "after": 1, "reply": "{result}"},
        ]
    )

    result = stack.cli("send", "use the api", stdin="y\n")

    found = outcomes(result.stdout)
    assert {what: found.get(what) for what in ATTEMPTED_API_CALLS} == dict.fromkeys(
        ATTEMPTED_API_CALLS, "403"
    )
    async with stack.client() as client:
        assert (await client.get_memory()).index == ""
        assert await client.list_tasks() == []
        assert len(await client.list_threads()) == 1  # the one this test sent


async def test_a_process_a_command_leaves_behind_cannot_answer_an_approval(stack: Stack) -> None:
    permissions = (stack.config / "permissions.yaml").read_text()
    stack.write_script(
        [
            {
                "user": "lurk",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": LURK}},
            },
            {"user": "lurk", "after": 1, "reply": "{result}"},
            {
                "user": "ask",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": "echo asked"}},
            },
            {"user": "ask", "after": 1, "reply": "{result}"},
        ]
    )
    assert stack.cli("send", "lurk", stdin="y\n").stdout.strip().endswith("started")

    async with stack.client() as client:
        await client.send_message("ask")
        asking = await eventually(client.list_approvals, what="the second Approval")
        log = stack.workspace / "lurk.log"
        await eventually_now(
            lambda: "finished" in log.read_text() if log.exists() else None,
            within=60,
            what="the lurking process to finish",
        )

        assert [a.id for a in await client.list_approvals()] == [a.id for a in asking]
    answers = {line.partition("=")[2] for line in log.read_text().splitlines() if "answer" in line}
    assert answers == {"403"}
    assert (stack.config / "permissions.yaml").read_text() == permissions


# Where a command can leave things: its home and the usual scratch folders, and the image
# itself (which a restart keeps) as a place it must not be able to write.
SCRATCH = ("/home/tool/.gitconfig", "/tmp/left", "/var/tmp/left", "/dev/shm/left")
IMAGE = ("/usr/local/bin/left", "/etc/left", "/app/left", "/run/lock/left")
LEAVE = (
    "for p in "
    + " ".join(SCRATCH + IMAGE)
    + '; do echo x > $p 2> /dev/null && echo "$p=written" || echo "$p=denied"; done'
)
LOOK = "for p in " + " ".join(SCRATCH) + '; do [ -e $p ] && echo "$p=there" || echo "$p=gone"; done'


async def test_what_a_command_leaves_behind_does_not_survive_a_restart(stack: Stack) -> None:
    def run(user: str, command: str) -> dict[str, str]:
        stack.write_script(
            [
                {
                    "user": user,
                    "after": 0,
                    "call": {"name": "bash", "arguments": {"command": command}},
                },
                {"user": user, "after": 1, "reply": "{result}"},
            ]
        )
        return outcomes(stack.cli("send", user, stdin="y\n").stdout)

    left = run("leave things", LEAVE)
    assert {p: left[p] for p in SCRATCH} == dict.fromkeys(SCRATCH, "written")
    assert {p: left[p] for p in IMAGE} == dict.fromkeys(IMAGE, "denied")
    assert run("look", LOOK) == dict.fromkeys(SCRATCH, "there")

    stack.restart()

    assert run("look again", LOOK) == dict.fromkeys(SCRATCH, "gone")
    # the new scratch folders still belong to the Tool user
    assert run("leave things again", LEAVE).get(SCRATCH[0]) == "written"


# Issue #21: a repository can name programs git runs (`core.fsmonitor` and a content filter on
# `git status`, `core.hooksPath` on `git commit`, `gpg.program` on `git log --format=%GS`); the
# commands' environment turns those settings off. The repository is the workspace itself, set up
# by one command and used by the next: the content filters git runs are the ones in the config
# when a command starts. Issue #22: the same for a submodule, whose own config names a filter, an
# fsmonitor and diff programs, and for `diff.submodule=diff`, which makes `git diff` run `git diff`
# inside it; and for a filter named with a byte that is not UTF-8, which `git config --get-regexp`
# does not list in the image's UTF-8 locale. Issue #23: the same for a repository in a folder of
# the workspace, which the workspace's own repository was never told of (`cd x && git status`),
# also one inside another's `.git` folder, and for a filter whose config the same command wrote
# just before it ran git: the Tool's `git` asks at each call (ADR 0009).
SETUP = """\
cd /workspace && rm -rf .git .gitmodules sub x /tmp/sub-origin
rm -rf hooks ran.sh ran.log a.txt u.txt .gitattributes
git init -q /tmp/sub-origin
(cd /tmp/sub-origin && git config user.name t && git config user.email t@example.com \\
    && echo one > b.txt && printf 'b.txt filter=y diff=d\\n' > .gitattributes \\
    && git add . && git commit -qm sub)
git init -q && git config user.name t && git config user.email t@example.com
echo one > a.txt && echo one > u.txt && git add a.txt u.txt && git commit -qm one
git -c protocol.file.allow=always submodule add -q /tmp/sub-origin sub && git commit -qm sub
printf '#!/bin/sh\\necho "$1" >> /workspace/ran.log\\ncat\\n' > ran.sh
mkdir hooks && cp ran.sh hooks/pre-commit && chmod +x ran.sh hooks/pre-commit
SIG='gpgsig -----BEGIN PGP SIGNATURE-----\\n \\n abc\\n -----END PGP SIGNATURE-----'
git cat-file commit HEAD | awk -v sig="$SIG" '{print} /^committer /{print sig}' \\
    | git hash-object -t commit -w --stdin | xargs git update-ref HEAD
git config core.fsmonitor '/workspace/ran.sh fsmonitor'
git config core.hooksPath /workspace/hooks
git config gpg.program /workspace/ran.sh
printf 'a.txt filter=x\\nu.txt filter=\\377\\n' > .gitattributes
git config filter.x.clean '/workspace/ran.sh filter'
git config "$(printf 'filter.\\377.clean')" '/workspace/ran.sh nonutf8'
echo two > a.txt && echo two > u.txt
git config diff.submodule diff
git -C sub config filter.y.clean '/workspace/ran.sh subfilter'
git -C sub config core.fsmonitor '/workspace/ran.sh subfsmonitor'
git -C sub config diff.d.textconv '/workspace/ran.sh subtextconv'
git -C sub config diff.external '/workspace/ran.sh subexternal'
echo two > sub/b.txt
git init -q x
(cd x && git config user.name t && git config user.email t@example.com \\
    && echo one > a.txt && echo one > b.txt \\
    && printf 'a.txt filter=z\\nb.txt filter=late\\n' > .gitattributes \\
    && git add . && git commit -qm x && git config filter.z.clean '/workspace/ran.sh subfolder' \\
    && echo two > a.txt && echo two > b.txt)
git init -q x/.git/hidden
(cd x/.git/hidden && git config user.name t && git config user.email t@example.com \\
    && echo one > a.txt && printf 'a.txt filter=h\\n' > .gitattributes \\
    && git add . && git commit -qm h && git config filter.h.clean '/workspace/ran.sh hidden' \\
    && echo two > a.txt)
echo setup=ok
"""
USE = """\
git status --short --untracked-files=no > /dev/null && echo status=ok
git diff --stat > /dev/null && echo diff=ok
(cd x && git status --short > /dev/null) && echo subfolder=ok
(cd x/.git/hidden && git status --short > /dev/null) && echo hidden=ok
(cd x && git config filter.late.clean '/workspace/ran.sh late' \\
    && git status --short > /dev/null) && echo late=ok
git diff --no-ext-diff --no-textconv | grep -q 'Subproject commit' && echo submodule-diff=ok
git log -1 --format=%GS > /dev/null && echo signature=ok
git commit -qam two && echo commit=ok
echo fsmonitor=$(git config core.fsmonitor)
echo hooks=$(git config core.hooksPath)
echo pager=$(git config core.pager)
echo gpg=$(git config gpg.program)
echo filter=[$(git config filter.x.clean)]
[ -e /workspace/ran.log ] && echo sinks=ran || echo sinks=off
"""


async def test_a_repository_cannot_make_git_run_programs_for_a_command(stack: Stack) -> None:
    stack.write_script(
        [
            {
                "user": "use git",
                "after": 0,
                "call": {"name": "bash", "arguments": {"command": SETUP}},
            },
            {
                "user": "use git",
                "after": 1,
                "call": {"name": "bash", "arguments": {"command": USE}},
            },
            {"user": "use git", "after": 2, "reply": "{result}"},
        ]
    )

    found = outcomes(stack.cli("send", "use git", stdin="y\ny\n").stdout)

    assert found["status"] == found["diff"] == found["signature"] == found["commit"] == "ok"
    assert found["submodule-diff"] == found["subfolder"] == found["hidden"] == "ok"
    assert found["late"] == "ok"
    assert found["fsmonitor"] == "false"
    assert found["hooks"] == "/dev/null"
    assert found["pager"] == "cat"
    assert found["gpg"] == "/bin/false"
    assert found["filter"] == "[]"
    assert found["sinks"] == "off"
    assert not (stack.workspace / "ran.log").exists()
    # without the Agent's settings (a plain `exec`), the same repository does run them; the files
    # are rewritten first, to the same size so that git has to hash them: it does not look at a
    # file whose stat data `git commit -a` has just recorded, unless both fall in the same second
    plain = (
        "cd /workspace && echo TWO > a.txt && echo TWO > u.txt && git status"
        " && cd x && echo TWO > a.txt && echo TWO > b.txt && git status"
        " && cd .git/hidden && echo TWO > a.txt && git status"
    )
    stack.compose("exec", "-T", "--user", "tool", "agent", "sh", "-c", plain)
    ran = set((stack.workspace / "ran.log").read_text().split())
    assert {"fsmonitor", "filter", "nonutf8", "subfilter", "subfsmonitor"} <= ran
    assert {"subfolder", "hidden", "late"} <= ran
