#!/usr/bin/env bash
# Create the Mac-side folders the container mounts (default ~/pukumahi). Safe to re-run.
# Creating them here keeps them owned by you; Docker would create missing mount sources as root.
set -euo pipefail

home="${PUKUMAHI_HOME:-$HOME/pukumahi}"
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

mkdir -p "$home/workspace" "$home/memory" "$home/config"
# The Agent will not start without an agent.yaml; seed the example (never overwrite yours).
[ -e "$home/config/agent.yaml" ] || cp "$repo/agent.yaml" "$home/config/agent.yaml"
# permissions.example.yaml is a safe baseline: workspace reads, writes in agent/, a few exact
# informational commands; everything else asks you first.
[ -e "$home/config/permissions.yaml" ] || cp "$repo/permissions.example.yaml" "$home/config/permissions.yaml"
if [ ! -e "$home/.env" ]; then
    cp "$repo/.env.example" "$home/.env"
    chmod 600 "$home/.env"
    # The container cannot see the Mac's /etc/localtime; pass the IANA zone name explicitly.
    zone="$(readlink /etc/localtime | sed -n 's|.*/zoneinfo/||p')"
    [ -z "$zone" ] || printf 'TZ=%s\n' "$zone" >> "$home/.env"
    echo "created $home/.env (add your OPENROUTER_API_KEY)"
fi
echo "ready: $home"
