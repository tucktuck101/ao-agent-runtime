.PHONY: setup lint format typecheck check test container-init container-up container-down container-smoke e2e

## Install Python dependencies from the lockfile.
setup:
	uv sync --locked

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

check: lint typecheck

## Run the test suite (no network, no real model).
test:
	uv run pytest

## Create ~/pukumahi/{workspace,config,.env} (the folders the container mounts).
container-init:
	scripts/init-home.sh

## Start the Agent on Colima (needs `colima start`), stop it, or smoke-test the container.
container-up: container-init
	docker compose up --detach --build --wait

container-down:
	docker compose down

## Not part of `make test`: builds the image and needs Colima running (fake provider).
container-smoke:
	scripts/container-smoke.sh

## Not part of `make test`: the nine "Done when" scenarios of the M1 milestone, end to end against
## the container on Colima, with a scripted model and a stand-in `gh` (the Agent's clock is
## fast-forwarded over cron firings and retry backoff; see ADR 0010).
e2e:
	uv run pytest -c e2e/pytest.ini e2e
