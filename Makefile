.PHONY: setup lint format typecheck check test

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
