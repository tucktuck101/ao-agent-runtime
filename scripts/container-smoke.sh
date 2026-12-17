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
compose exec -T agent sh -c 'echo "- from-container" > /memory/index.md'
[ "$(cat "$PUKUMAHI_HOME/memory/index.md")" = "- from-container" ] \
    || fail "memory written in container not visible on the Mac"
echo "- from-mac" > "$PUKUMAHI_HOME/memory/index.md"
uv run pukumahi send "/memory" | grep -q "from-mac" || fail "/memory does not show the Mac's edit"
uv run pukumahi send "/remember the smoke test passed" >/dev/null || fail "/remember failed"
grep -q "the smoke test passed" "$PUKUMAHI_HOME/memory/index.md" || fail "/remember not stored on the Mac"

step "time zone is passed explicitly"
echo "TZ=Pacific/Auckland" >> "$PUKUMAHI_HOME/.env"
compose up --detach --wait
[ "$(compose exec -T agent date +%z)" != "+0000" ] || fail "TZ not applied in container"

step "config dir is mounted and the env file is loaded"
cmp -s "$repo/agent.yaml" "$PUKUMAHI_HOME/config/agent.yaml" || fail "agent.yaml was not seeded"
compose exec -T agent cmp /config/agent.yaml - < "$repo/agent.yaml" || fail "agent.yaml not mounted"
cmp -s "$repo/permissions.example.yaml" "$PUKUMAHI_HOME/config/permissions.yaml" || fail "permissions.yaml was not seeded"
compose exec -T agent cmp /config/permissions.yaml - < "$repo/permissions.example.yaml" || fail "permissions.yaml not mounted"
echo 'SMOKE_CREDENTIAL=from-env-file' >> "$PUKUMAHI_HOME/.env"
compose up --detach --wait   # recreates the container so it rereads the env file
[ "$(compose exec -T agent printenv SMOKE_CREDENTIAL)" = "from-env-file" ] || fail "env file not loaded"

step "state survives docker compose restart"
compose restart agent
compose up --detach --wait
view="$(curl -fsS "$PUKUMAHI_URL/threads/$thread")" || fail "thread lost after restart"
echo "$view" | grep -q "hello from the smoke test" || fail "thread content lost after restart"

echo
echo "SMOKE OK"
