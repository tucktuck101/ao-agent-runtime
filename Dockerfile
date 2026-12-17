# The Agent's container: deliberately minimal so a sandbox can replace it later.
# The Agent runs as root (it owns config, Memory and the database); the bash Tool's commands run
# as the unprivileged user `tool` (see README "Run the Agent"). Tools have no other sandbox.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

# What Tools need (the bash Tool runs here): git, curl and gh for the GitHub scenario (gh reads
# GITHUB_TOKEN or GH_TOKEN from the env file); tzdata so schedules can use the Mac's zone (TZ).
# Add more here as Tools require them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gh git tzdata \
    && rm -rf /var/lib/apt/lists/*

# The account bash commands run as, and what the Agent reads to apply it. These are the only
# place the container names it: the account is created from them, and compose.yaml mounts its
# home as a fresh folder that the Agent hands over to this uid on every start.
ENV PUKUMAHI_TOOL_UID=10001 \
    PUKUMAHI_TOOL_GID=10001 \
    PUKUMAHI_TOOL_HOME=/home/tool
# git must accept the workspace and the folders in it, which belong to another user (bind
# mounts show up owned by root), and nothing else.
RUN useradd --uid "$PUKUMAHI_TOOL_UID" --user-group --create-home \
        --home-dir "$PUKUMAHI_TOOL_HOME" --shell /bin/bash tool \
    && git config --system --add safe.directory /workspace \
    && git config --system --add safe.directory '/workspace/*'

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# State and mounted paths (see compose.yaml). Everything but the workspace lives under
# /srv/pukumahi, a folder only root can enter: the Tool user cannot reach config, Memory or the
# database even though a Colima bind mount ignores file permissions inside the container.
RUN mkdir -m 0700 /srv/pukumahi
ENV PUKUMAHI_HOST=0.0.0.0 \
    PUKUMAHI_PORT=8765 \
    PUKUMAHI_DB=/srv/pukumahi/data/pukumahi.db \
    PUKUMAHI_WORKSPACE=/workspace \
    PUKUMAHI_MEMORY=/srv/pukumahi/memory \
    PUKUMAHI_AGENT_CONFIG=/srv/pukumahi/config/agent.yaml \
    PUKUMAHI_PERMISSIONS=/srv/pukumahi/config/permissions.yaml
VOLUME /srv/pukumahi/data
EXPOSE 8765

CMD ["pukumahi-agent"]
