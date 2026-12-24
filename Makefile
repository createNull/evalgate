.PHONY: setup lint fmt type test arch sim power readme example-eval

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

# Defaults scoped to `sim` only, so other targets (e.g. example-eval) don't inherit them.
# Override on the command line: make sim CASES=150 DELTA=0. Environment variables don't.
sim: CASES = 80
sim: TRIALS = 3
sim: DELTA = 0.10
sim: SEED = 1234
sim: OUT = examples/simulated/out
sim:
	uv run --all-packages python -m simulated --cases "$(CASES)" --trials "$(TRIALS)" --delta "$(DELTA)" --seed "$(SEED)" --out-dir "$(OUT)"

# Same scoping as `sim`. Override on the command line: make power REPS=50.
power: REPS = 1000
power: POWER_OUT = docs/power.md
power:
	uv run --all-packages python -m simulated.power --repetitions "$(REPS)" --out "$(POWER_OUT)"

# Fills the results tables in README.md from the committed reports.
readme:
	uv run python scripts/readme_results.py

# Same scoping as `sim`. Calls the local model. TRIAGE_* variables reach the script and switch
# the component; VARIANT only names the run: make example-eval VARIANT=weak TRIAGE_PROMPT=weak.
example-eval: SUITE = smoke
example-eval: TRIALS = 3
example-eval: VARIANT = baseline
example-eval: OUT = examples/ticket_triage/out/$(VARIANT).jsonl
example-eval:
	uv run --all-packages python -m ticket_triage.evaluate --suite "$(SUITE)" --trials "$(TRIALS)" --variant "$(VARIANT)" --out "$(OUT)"
