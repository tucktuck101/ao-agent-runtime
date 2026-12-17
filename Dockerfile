# The Agent's container: deliberately minimal so a sandbox can replace it later.
# Runs as root: the mounted workspace belongs to the Mac user, and Tools have no sandbox anyway.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

# What Tools need (the bash Tool runs here): git, curl and gh for the GitHub scenario (gh reads
# GITHUB_TOKEN or GH_TOKEN from the env file); tzdata so schedules can use the Mac's zone (TZ).
# Add more here as Tools require them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gh git tzdata \
    && rm -rf /var/lib/apt/lists/*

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

# State and mounted paths (see compose.yaml).
ENV PUKUMAHI_HOST=0.0.0.0 \
    PUKUMAHI_PORT=8765 \
    PUKUMAHI_DB=/data/pukumahi.db \
    PUKUMAHI_WORKSPACE=/workspace \
    PUKUMAHI_MEMORY=/memory \
    PUKUMAHI_AGENT_CONFIG=/config/agent.yaml \
    PUKUMAHI_PERMISSIONS=/config/permissions.yaml
VOLUME /data
EXPOSE 8765

CMD ["pukumahi-agent"]
