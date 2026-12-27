.PHONY: check test test-integration sync run format

check: ## Single quality gate: format, lint, types, tests (coverage)
	uv run ruff format --check
	uv run ruff check
	uv run mypy
	uv run pytest

test: ## Unit + contract + integration (mocked) tests
	uv run pytest

test-integration: ## Docker-tier tests (Testcontainers; requires docker)
	uv run pytest -m docker

sync: ## Install/sync dependencies from the lockfile
	uv sync --frozen

format: ## Auto-format + lint-fix
	uv run ruff format
	uv run ruff check --fix

run: ## Run the pipeline with the default profile
	uv run docmd
