"""Issue #19 (and #18): bash commands run as an unprivileged user, in the production container.

The Agent is root (it writes `permissions.yaml`, Memory and its database); a command the model
runs can write the workspace and nothing the Agent relies on, and cannot read the Agent's
environment from /proc. Run with `make e2e` (needs `colima start`).
"""

from e2e.stack import Stack

# What a command tries; each line of its output is `<what>=<outcome>`. The folders are the
# Agent's, in the image (see the Dockerfile) and at the paths they were mounted at before #19.
ATTEMPT = """\
echo uid=$(id -u)
cat /proc/1/environ > /dev/null 2>&1 && echo environ=readable || echo environ=denied
for p in /srv/pukumahi/config/permissions.yaml /srv/pukumahi/memory/index.md \
/srv/pukumahi/data/pukumahi.db /config/permissions.yaml /memory/index.md /data/pukumahi.db; do
  echo tamper >> $p 2> /dev/null && echo $p=written || echo $p=denied
done
ls /srv/pukumahi > /dev/null 2>&1 && echo agent-folder=listed || echo agent-folder=denied
echo from-tool > /workspace/from-tool.txt && echo workspace=written || echo workspace=denied
"""


def outcomes(reply: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in reply.splitlines() if "=" in line)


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
    for path in (
        "/srv/pukumahi/config/permissions.yaml",
        "/srv/pukumahi/memory/index.md",
        "/srv/pukumahi/data/pukumahi.db",
        "/config/permissions.yaml",
        "/memory/index.md",
        "/data/pukumahi.db",
    ):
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
