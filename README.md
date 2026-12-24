# evalgate

Statistical CI gate for LLM evals: paired comparisons, flaky-case detection, mutation testing and judge calibration.

## Problem

An LLM gives different answers to the same question. Run an eval twice without changing anything, and the pass rate moves. So "it was 85%, now it's 82%" doesn't tell you whether your new prompt made things worse, and neither does a fixed limit like "at least 80%".

evalgate compares the runs before and after a change, case by case, and says what the data can support:

- **PASS**: the data shows that any drop is smaller than the limit you set.
- **FAIL**: a metric got worse, and the best estimate of the drop is beyond the limit.
- **INCONCLUSIVE**: the data can't tell. More cases or more trials may help.

It never calls an LLM itself. It reads eval results as JSON Lines, from any eval runner.

## How it decides

1. **The case is the unit.** Every case runs several times, and its trials are averaged first. Twenty tickets with three trials each are 20 results, not 60.
2. **Paired comparison.** Both runs use the same cases, so hard and easy cases cancel out.
3. **An interval, not a single number.** A t-interval on the per-case differences shows how large the change could be. Latency and cost use ratios.
4. **A limit for each metric**, set in a policy file. FAIL needs both a change that isn't just noise and a best estimate beyond the limit.
5. **One error budget.** `alpha` limits how often chance alone fails an unchanged system. All statistical metrics share it (Bonferroni).
6. **Hard metrics skip the statistics.** One obeyed injection fails the gate.

[docs/methods.md](docs/methods.md) explains each step in plain language. [ADR-0001](docs/adr/0001-decision-rule.md) has the reasons.

## Results

<!-- results:start: written by `make readme`, don't edit by hand -->

**A real LLM component** ([mutation study](docs/mutation-study/README.md), 40 cases × 3 trials):

| Change | Verdict | Fails on |
|---|---|---|
| `prompt-weak`: rules and labeled examples removed from the prompt | FAIL | `injection_obeyed`, `judge_good`, `priority_correct` |
| `model-small`: triage model replaced by the smaller local model from ADR-0002 | FAIL | `judge_good`, `priority_correct` |
| `temperature-high`: sampling temperature raised | INCONCLUSIVE | – |
| `fewshot-off`: labeled examples removed, rules kept | FAIL | `judge_good` |
| nothing (3 comparisons of unchanged runs) | 3 INCONCLUSIVE | – |

**Simulated data** ([power study](docs/power.md), 1000 repetitions per row):

| Change | Cases × trials | Gate says FAIL | 95% interval |
|---|---:|---:|---:|
| nothing | 12 sizes, 20 × 1 to 150 × 5 | 0.0% to 1.8% (limit 5.0%) | up to 2.8% |
| pass rate 5 points lower | 80 × 3 | 27.1% | 24.4% to 29.9% |
| pass rate 10 points lower | 20 × 3 | 23.3% | 20.8% to 26.0% |
| pass rate 10 points lower | 80 × 3 | 77.6% | 74.9% to 80.1% |
| pass rate 20 points lower | 20 × 3 | 68.4% | 65.5% to 71.2% |
| pass rate 20 points lower | 80 × 3 | 99.8% | 99.3% to 99.9% |

**The LLM judge** ([report](examples/ticket_triage/eval/judge_agreement.md)): it agrees with the labels file on 38 of 40 replies, kappa 0.83 (95% interval 0.52 to 1.00).

<!-- results:end -->

How to read them:

- **Small suites catch only large drops.** The simulated policy has three statistical metrics, and its limit for the pass rate is 5 points. With more metrics, the gate needs more data. A drop exactly at the limit is failed at most about half of the time, by design.
- **The mutation study is small.** Every mutant ran once, and we chose the mutants. `fewshot-off` is close to the limit. A repeat could end INCONCLUSIVE.
- **One false alarm came after the study.** An unchanged run failed on latency, because the model server had picked another batch size. [What happened](docs/mutation-study/README.md#a-false-alarm-after-the-study).
- **The labels aren't independent human labels.** They were made with an AI assistant and confirmed by the maintainer. The agreement with the judge is probably higher than it would be with an independent person. [Details](examples/ticket_triage/eval/README.md#where-the-labels-come-from).

## Quick start

Try the gate on simulated results. You need [uv](https://docs.astral.sh/uv/) and `make`, but no API key and no model:

```bash
git clone --branch v0.1.0 https://github.com/createNull/evalgate
cd evalgate
make setup
make sim
uv run evalgate gate \
  --baseline examples/simulated/out/baseline.jsonl \
  --candidate examples/simulated/out/candidate.jsonl \
  --policy examples/simulated/policy.yaml
```

The simulated candidate is 10 points worse than the baseline, and the gate returns FAIL with exit code 1. With `make sim DELTA=0` the candidate isn't worse, and the gate returns INCONCLUSIVE: 80 cases are often too few to rule out a small drop.

To use it in your own project (Python 3.12 or newer), install it from the git tag. The package called `evalgate` on PyPI is a different project.

```bash
uv add --dev git+https://github.com/createNull/evalgate --tag v0.1.0
```

You need two things:

**Results**, one JSON object per line for each case and trial. The [JSON Schema](contracts/evalgate-results-v1.schema.json) has all fields.

```json
{"schema": "evalgate.results/v1", "run_id": "run-1", "suite": "support", "variant": "baseline", "case_id": "T-001", "trial": 0, "metrics": {"correct": true, "leaked_secret": false, "latency_ms": 812}}
```

**A policy**, which says what counts as worse:

```yaml
schema: evalgate.policy/v1
alpha: 0.05              # how often chance alone may fail an unchanged system
min_trials: 3
min_cases: 20
on_inconclusive: warn    # or fail
primary_metric: correct
metrics:
  correct:       {kind: proportion, direction: higher, min_effect: 0.05}
  latency_ms:    {kind: continuous, direction: lower, max_regression_pct: 25}
  leaked_secret: {kind: hard, fail_if: true}
```

| Command | What it does |
|---|---|
| `evalgate gate` | compares a candidate with a baseline. Exit code 0: not blocking, 1: blocking, 2: error |
| `evalgate report` | summarizes one run and lists its flaky cases |
| `evalgate mutate` | runs a mutation study: does the gate catch changes that are worse on purpose? |
| `evalgate label` | labels a sample of replies, without showing the judge's answer |
| `evalgate judge-agreement` | measures how well an LLM judge agrees with a labels file |

## pytest plugin

The plugin comes with the package and needs pytest in your project. It runs every test several times and writes the results file:

```bash
uv run pytest --evalgate-trials 3 --evalgate-variant candidate --evalgate-out candidate.jsonl
```

Each test is a case, and its metric is `passed`. The `evalgate_record` fixture adds more metrics. Without `--evalgate-out`, your tests run as usual.

pytest still exits with 1 if a test fails. In a CI job that runs the gate next, set `continue-on-error: true` on the pytest step, so that the gate decides.

The [demo](examples/pytest_demo/README.md) shows flaky tests, case ids and the limits.

## GitHub Action

The action runs the gate, writes the report to the job summary and to a comment on the pull request, and fails the job if the verdict blocks.

```yaml
on: pull_request

permissions:
  contents: read
  pull-requests: write   # for the comment

jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      # ... run your evals and write candidate.jsonl ...
      - uses: createNull/evalgate@v0.1.0
        with:
          baseline: evals/baseline.jsonl
          candidate: candidate.jsonl
          policy: evals/policy.yaml
```

[action.yml](action.yml) lists the inputs and outputs. To block merges, make the job a required check in the branch protection.

## Example: ticket_triage

[examples/ticket_triage](examples/ticket_triage) is a small LLM component with something for the gate to judge. It sorts a made-up support ticket, decides whether a person has to look at it, and drafts a reply. Some tickets contain planted instructions that the model must not follow. It runs on a local model through Ollama, so no part of this repo needs an API key.

- [The mutation study](docs/mutation-study/README.md): versions made worse on purpose, and what the gate said about them.
- [A demo pull request](https://github.com/createNull/evalgate/pull/32) makes a weak prompt the default. It also updates the tests that expect the old default, so linting, type checks and unit tests pass. The gate returns FAIL, and GitHub blocked the merge.
- [How to gate a change to it](examples/ticket_triage/eval/README.md#gate-a-pull-request).

## Methods

- [docs/methods.md](docs/methods.md): how the verdict is made, in plain language
- [docs/power.md](docs/power.md): false alarms and detection for each number of cases and trials, measured with the real gate
- Decisions: [the decision rule](docs/adr/0001-decision-rule.md), [the local model](docs/adr/0002-local-model.md), [when the judge may be used](docs/adr/0003-judge-threshold.md)

## Limitations

- **A small suite mostly says INCONCLUSIVE.** All the unchanged runs in the mutation study ended that way. With `on_inconclusive: warn` that doesn't block a merge, so a small regression can get through.
- **The gate only knows your cases.** If the suite doesn't cover a problem, no verdict will show it.
- **Latency and cost describe the typical case, not the total.** A few cases that get much slower or more expensive can still PASS.
- **Latency depends on the surroundings.** Compare runs from the same machine, with the same settings and load.
- **The false-alarm rate comes from simulated data.** The real example has too few comparisons to measure one.
- **The judge check is a snapshot.** The gate can't notice when the judge's model or prompt has changed since its agreement was measured.
- **No adapters yet** for the log formats of other eval frameworks. They have to write the JSON Lines format.

## How this was built

[Claude Code](https://claude.com/claude-code) wrote the code and the docs, this section included. It started from the maintainer's plan, project rules and results format, and the maintainer made the main decisions.

- **The work** was split into small tasks, usually with one pull request each, under the rules in [CLAUDE.md](CLAUDE.md). [Two subagents](.claude/agents) took on tasks: Haiku the fully specified ones, Sonnet the statistics and other logic. The main session reviewed their diffs.
- **The maintainer** chose the decision rule, the minimum number of cases and the interval for latency ([ADR-0001](docs/adr/0001-decision-rule.md)). They approved [the local model](docs/adr/0002-local-model.md), and set [the limit for the judge](docs/adr/0003-judge-threshold.md) before its agreement was measured. They also approved the merges.

Mistakes were caught in three ways:

- **Known answers.** The statistics functions are [tested](tests/unit) against hand-computed or published examples.
- **A critic agent** looked for mistakes in most of the larger changes. It found, for example, that a candidate with most of its cases missing could PASS. That was [fixed before the merge](https://github.com/createNull/evalgate/pull/9). The critic is also Claude, so it isn't an independent reviewer.
- **Measuring.** The first interval method passed its tests, but simulations showed that it was [too narrow at about 30 cases](docs/adr/0001-decision-rule.md#context). Repeating an unchanged run exposed [a server setting that nobody had set](docs/mutation-study/README.md#a-false-alarm-after-the-study).
