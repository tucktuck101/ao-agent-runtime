PI := pi/node_modules/.bin/pi

.PHONY: setup lint format typecheck pi-check check

## Install Python (uv) and Pi harness (npm) dependencies from lockfiles.
setup:
	uv sync --locked
	npm ci --prefix pi

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

## Confirm the pinned Pi harness is installed and runnable.
pi-check:
	$(PI) --version

check: lint typecheck pi-check
