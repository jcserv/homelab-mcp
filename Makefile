.PHONY: setup run dev serve lint format typecheck test check docker docker-run clean

# Install deps + pre-commit hook.
setup:
	uv sync
	uv run pre-commit install

# Run the server over stdio (local / piped clients).
run:
	APP_TRANSPORT=stdio uv run app

# Launch the MCP Inspector against the server (stdio).
dev:
	uv run mcp dev src/app/server.py

# Run the server over streamable-http (homelab / LibreChat).
serve:
	APP_TRANSPORT=streamable-http uv run app

lint:
	uv run ruff check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy

test:
	uv run pytest

# Full local gauntlet (mirrors CI).
check: lint typecheck test

docker:
	docker build -t python-mcp-template .

docker-run:
	docker run --rm -p 8000:8000 --env-file .env python-mcp-template

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov dist
