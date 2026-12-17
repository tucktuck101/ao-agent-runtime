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

# The account bash commands run as (PUKUMAHI_TOOL_UID/GID/HOME below). git must accept a
# workspace that belongs to another user (bind mounts show up owned by root).
RUN useradd --uid 10001 --user-group --create-home --home-dir /home/tool --shell /bin/bash tool \
    && git config --system --add safe.directory '*'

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
    PUKUMAHI_PERMISSIONS=/srv/pukumahi/config/permissions.yaml \
    PUKUMAHI_TOOL_UID=10001 \
    PUKUMAHI_TOOL_GID=10001 \
    PUKUMAHI_TOOL_HOME=/home/tool
VOLUME /srv/pukumahi/data
EXPOSE 8765

CMD ["pukumahi-agent"]
