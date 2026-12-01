.PHONY: setup lint fmt type test arch sim power example-eval

setup:
	uv sync --locked --all-packages

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff format .
	uv run ruff check --fix .

type:
	uv run mypy

test:
	uv run --all-packages pytest

arch:
	uv run --all-packages lint-imports
	uv run --all-packages pytest tests/architecture

sim:
	@echo "sim: not implemented"

power:
	@echo "power: not implemented"

example-eval:
	@echo "example-eval: not implemented"
