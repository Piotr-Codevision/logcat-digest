# Development tasks. Everything runs inside the local virtual environment .venv.
# Usage: make venv && make check

PYTHON ?= python3
VENV   := .venv
BIN    := $(VENV)/bin

.PHONY: help venv lint format test check eval clean

help:
	@echo "make venv    - create .venv and install the package with dev dependencies"
	@echo "make lint    - ruff lint and format check"
	@echo "make format  - apply ruff formatting and safe fixes"
	@echo "make test    - unit tests (no API calls)"
	@echo "make check   - lint + test (same as CI)"
	@echo "make eval    - run evals against the real API (costs money, needs ANTHROPIC_API_KEY)"
	@echo "make clean   - remove .venv and caches"

$(BIN)/activate:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install -e ".[dev]"

venv: $(BIN)/activate

lint: venv
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format: venv
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

test: venv
	$(BIN)/pytest

check: lint test

eval: venv
	$(BIN)/python evals/run_eval.py

clean:
	rm -rf $(VENV) .pytest_cache .ruff_cache build dist src/*.egg-info
