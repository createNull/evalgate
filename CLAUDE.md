# evalgate — project rules

A pytest plugin and CI gate that decides, with statistics instead of single runs, whether a prompt, model or tool change made an LLM system worse. It reads eval results from any runner (JSONL, documented schema), compares a candidate against a baseline under a policy file, and returns PASS, FAIL or INCONCLUSIVE. It also runs mutation studies (seeded regressions the gate should catch), measures false alarms with A/A runs, and checks whether an LLM judge agrees with human labels.

The `evalgate` package never calls an LLM: it takes results as data, so its core CI needs no API keys. The repo also contains one example target, `examples/ticket_triage/`, a small LLM component that gives the gate a real non-deterministic system to judge. It runs on a local model (chosen in PLAN.md T5.0), so no cloud LLM API keys are used anywhere. It's a separate package with its own dependencies, and the only place an LLM SDK appears.

The task list lives in `PLAN.md` (local only, not committed). Start every session by reading this file and `PLAN.md`, then work the first unchecked task.

## Commands

| Command | What it does |
|---|---|
| `make setup` | Install dependencies with uv (core and example) |
| `make lint` / `make fmt` | Ruff lint / format |
| `make type` | mypy (strict) |
| `make test` | Unit tests (no network) |
| `make arch` | Architecture checks |
| `make sim` | Generate simulated results (examples/simulated) |
| `make power` | Run the power and false-alarm study, write docs/power.md |
| `make example-eval TRIALS=… VARIANT=… OUT=…` | Run the ticket-triage example eval (calls the local model, call-capped) |

## Architecture boundaries

Enforced by import-linter and `tests/architecture/`.

1. `stats` is pure: numbers in, numbers out. No I/O, no imports from other evalgate packages.
2. `contract` imports nothing else from evalgate.
3. `cli` and `pytest_plugin` are the only entry points; nothing imports them.
4. No LLM SDK is imported anywhere under `src/evalgate/`.
5. `src/evalgate/` never imports anything from `examples/`.
6. Every function that uses randomness takes an explicit seed or random generator.

Package map: `contract/` (results schema, loader, validation) · `aggregate/` (per-case and per-metric summaries, stability) · `stats/` (intervals, paired tests, bootstrap) · `gate/` (policy, verdicts) · `mutate/` (mutation runner, kill table, A/A) · `judge/` (labels, agreement) · `report/` (markdown and JSON) · `pytest_plugin/` · `cli.py`. Examples: `examples/simulated/`, `examples/pytest_demo/`, `examples/ticket_triage/`.

## Rules for every agent

1. **Docs first.** Before writing or changing any call to a third-party library, SDK, CLI, GitHub Action or service, read its current official documentation. Never rely on memory for function names, parameters, model IDs or versions. List the doc URLs in the PR description.
2. **No hand-written version pins.** Add dependencies with uv. GitHub Action versions come from each action's official README.
3. **Statistics are tested against known answers.** Every function in `stats/` has tests against a hand-computed or published worked example, with the source cited in the test docstring. Add property tests where they make sense (an interval stays within [0, 1]; it narrows with more data).
4. **Prefer a maintained library function** (for example SciPy) when one exists. Check its docs and wrap it. Implement your own only when none exists, and test it the same way.
5. **Reproducibility.** Same inputs and seed must give byte-identical reports.
6. **The input format** is `contracts/evalgate-results-v1.schema.json`. Changing it means a new schema version.
7. **Secrets.** Never print, log or commit secrets or tokens. No LLM API keys are used: the example target talks to a local model.
8. **The example target** calls the local model only through its own small client with a per-run cap on model calls (`TRIAGE_MAX_CALLS`). Its unit tests use a fake client; no network and no model server in unit tests.
9. **Numbers in README and docs** come from scripts reading reports. Never type a result by hand.
10. **Scope.** Touch only the files the task names. If the task needs more, stop and report.
11. **Done** means: `make lint type test arch` pass, the task's Done-when commands pass, and the PR description says what changed, why, which docs were used, and what is uncertain.

## Delegation

| Tag in PLAN.md | Who | Use for |
|---|---|---|
| `[haiku]` | `implementer-haiku` | Fully specified, mechanical work: scaffolding, config, CI YAML, CLI wiring, renderers, docs formatting. No design decisions. |
| `[sonnet]` | `implementer-sonnet` | Statistics, the verdict engine, the pytest plugin, the mutation runner, the example target, and other logic needing design or external docs. |
| `[main]` | Main session | Decisions, ADRs, reviewing every subagent diff, running verification, commits and PRs. |
| `[Laur]` | Human | Decisions, labels, checkpoints. |

## Conventions

- Python, src layout, mypy strict, Pydantic models for files we read and write (results, policy, mutants, labels).
- Conventional commits. One task per branch and PR. Squash merge when CI is green.
- Decisions with trade-offs get an ADR in `docs/adr/`. Statistical methods are explained in plain language in `docs/methods.md`.
- Example-target prompts live in `examples/ticket_triage/prompts/` as versioned files; the prompt version is recorded in every result.

## Agent skills

### Issue tracker

Tickets are task entries in the local `PLAN.md`; this repo has no GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default role names, written as a `Status:` sub-bullet on a task entry. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` at the root, ADRs in `docs/adr/`. See `docs/agents/domain.md`.
