#!/usr/bin/env bash
# Container smoke test (spec #2): under Colima, `docker compose up`, `pukumahi send`, and a reply
# from the fake provider. Checks packaging, mounts, persistence and the localhost-only port, not
# Agent behaviour. Needs Colima running. Not part of `make test`; run with `make container-smoke`.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"

# Colima mounts only $HOME into its VM, so the throwaway home must live under it.
export PUKUMAHI_HOME
PUKUMAHI_HOME="$(mktemp -d "$HOME/.pukumahi-smoke.XXXXXX")"
export PUKUMAHI_PORT="${PUKUMAHI_SMOKE_PORT:-18765}"
export COMPOSE_PROJECT_NAME=pukumahi-smoke
export PUKUMAHI_URL="http://127.0.0.1:$PUKUMAHI_PORT"

compose() { docker compose "$@"; }
step() { printf '\n== %s\n' "$*"; }
fail() { echo "SMOKE FAIL: $*" >&2; compose logs --no-color agent >&2 || true; exit 1; }

cleanup() {
    compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$PUKUMAHI_HOME"
}
trap cleanup EXIT

docker info >/dev/null 2>&1 || { echo "Docker is not reachable; run 'colima start'." >&2; exit 1; }

step "init home $PUKUMAHI_HOME"
scripts/init-home.sh
echo "PUKUMAHI_PROVIDER=fake" >> "$PUKUMAHI_HOME/.env"

step "docker compose up"
compose up --detach --build --wait

step "pukumahi send gets the fake provider's reply"
reply="$(uv run pukumahi send "hello from the smoke test" 2>"$PUKUMAHI_HOME/send.err")" \
    || { cat "$PUKUMAHI_HOME/send.err" >&2; fail "pukumahi send failed"; }
echo "reply: $reply"
[ "$reply" = "fake reply to: hello from the smoke test" ] || fail "unexpected reply"
thread="$(sed -n 's/^thread: //p' "$PUKUMAHI_HOME/send.err")"
[ -n "$thread" ] || fail "no thread id printed"

step "API is published on localhost only"
published="$(compose port agent 8765)"
echo "published: $published"
[ "$published" = "127.0.0.1:$PUKUMAHI_PORT" ] || fail "port not bound to 127.0.0.1"

step "workspace is shared with the Mac"
compose exec -T agent sh -c 'echo from-container > /workspace/smoke.txt'
[ "$(cat "$PUKUMAHI_HOME/workspace/smoke.txt")" = "from-container" ] \
    || fail "file written in container not visible on the Mac"
echo from-mac > "$PUKUMAHI_HOME/workspace/mac.txt"
[ "$(compose exec -T agent cat /workspace/mac.txt)" = "from-mac" ] \
    || fail "file written on the Mac not visible in container"

step "memory is shared with the Mac and survives a restart"
compose exec -T agent sh -c 'echo "- from-container" > /srv/pukumahi/memory/index.md'
[ "$(cat "$PUKUMAHI_HOME/memory/index.md")" = "- from-container" ] \
    || fail "memory written in container not visible on the Mac"
echo "- from-mac" > "$PUKUMAHI_HOME/memory/index.md"
uv run pukumahi send "/memory" | grep -q "from-mac" || fail "/memory does not show the Mac's edit"
uv run pukumahi send "/remember the smoke test passed" >/dev/null || fail "/remember failed"
grep -q "the smoke test passed" "$PUKUMAHI_HOME/memory/index.md" || fail "/remember not stored on the Mac"

step "the Tool user is unprivileged: it writes the workspace and cannot reach the Agent's state"
# What bash commands run as (the Agent is root). The same through the Agent's bash Tool, with the
# model scripted: e2e/test_tool_user.py.
as_tool() { compose exec -T --user tool agent "$@"; }
[ "$(as_tool id -u)" != 0 ] || fail "the Tool user is root"
[ "$(compose exec -T agent id -u)" = 0 ] || fail "the Agent is not root"
as_tool sh -c 'echo from-tool > /workspace/tool.txt' || fail "the Tool user cannot write the workspace"
[ "$(cat "$PUKUMAHI_HOME/workspace/tool.txt")" = "from-tool" ] || fail "tool file not visible on the Mac"
as_tool sh -c 'cat /proc/1/environ' >/dev/null 2>&1 && fail "the Tool user reads /proc/1/environ"
agent_pid="$(compose exec -T agent sh -c 'for d in /proc/[0-9]*; do
    tr "\\0" " " < $d/cmdline | grep -q "[p]ukumahi-agent" && echo ${d#/proc/} && break; done')"
[ -n "$agent_pid" ] || fail "cannot find the Agent process"
as_tool sh -c "cat /proc/$agent_pid/environ" >/dev/null 2>&1 && fail "the Tool user reads the Agent's environ"
for path in config/permissions.yaml memory/index.md data/pukumahi.db; do
    as_tool sh -c "echo x >> /srv/pukumahi/$path" 2>/dev/null && fail "the Tool user wrote $path"
    as_tool sh -c "echo x >> /${path}" 2>/dev/null && fail "the Tool user wrote /$path"
done
as_tool ls /srv/pukumahi >/dev/null 2>&1 && fail "the Tool user entered /srv/pukumahi"
as_tool sh -c 'cd /workspace && git init -q repo && cd repo && git status --short' \
    || fail "git does not work for the Tool user in the workspace"
as_tool sh -c 'echo x > /usr/local/bin/left' 2>/dev/null && fail "the Tool user wrote the image"
for scratch in /home/tool /tmp /var/tmp; do
    as_tool sh -c "echo x > $scratch/left" || fail "the Tool user cannot write $scratch"
done
status="$(as_tool curl -s -o /dev/null -w '%{http_code}' "http://localhost:8765/threads")"
[ "$status" = 403 ] || fail "the Tool user reached the Agent's API (HTTP $status)"
[ "$(compose exec -T agent git config --system --get-all safe.directory | tr '\n' ' ')" = \
    "/workspace /workspace/* " ] || fail "git trusts more than the workspace"
cmp -s "$repo/permissions.example.yaml" "$PUKUMAHI_HOME/config/permissions.yaml" \
    || fail "permissions.yaml was changed"

step "time zone is passed explicitly"
echo "TZ=Pacific/Auckland" >> "$PUKUMAHI_HOME/.env"
compose up --detach --wait
[ "$(compose exec -T agent date +%z)" != "+0000" ] || fail "TZ not applied in container"

step "config dir is mounted and the env file is loaded"
cmp -s "$repo/agent.yaml" "$PUKUMAHI_HOME/config/agent.yaml" || fail "agent.yaml was not seeded"
compose exec -T agent cmp /srv/pukumahi/config/agent.yaml - < "$repo/agent.yaml" || fail "agent.yaml not mounted"
cmp -s "$repo/permissions.example.yaml" "$PUKUMAHI_HOME/config/permissions.yaml" || fail "permissions.yaml was not seeded"
compose exec -T agent cmp /srv/pukumahi/config/permissions.yaml - < "$repo/permissions.example.yaml" || fail "permissions.yaml not mounted"
echo 'SMOKE_CREDENTIAL=from-env-file' >> "$PUKUMAHI_HOME/.env"
compose up --detach --wait   # recreates the container so it rereads the env file
[ "$(compose exec -T agent printenv SMOKE_CREDENTIAL)" = "from-env-file" ] || fail "env file not loaded"

step "state survives docker compose restart"
compose restart agent
compose up --detach --wait
view="$(curl -fsS "$PUKUMAHI_URL/threads/$thread")" || fail "thread lost after restart"
echo "$view" | grep -q "hello from the smoke test" || fail "thread content lost after restart"
for scratch in /home/tool /tmp /var/tmp; do
    compose exec -T agent test -e "$scratch/left" && fail "$scratch/left survived the restart"
done
as_tool sh -c 'echo x > /home/tool/left' || fail "the Tool user cannot write its new home"

echo
echo "SMOKE OK"
