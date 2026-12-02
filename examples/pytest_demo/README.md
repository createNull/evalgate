# pytest demo

Five small tests for the evalgate pytest plugin: two deterministic passes (one records an
extra metric with `evalgate_record`), one deterministic fail, and two seeded-flaky tests
(pass probability 0.6 and 0.8). The seeds make the outcomes identical on every run.

The plugin is installed with evalgate and does nothing unless `--evalgate-out` is given.
Run the demo with 5 trials (exit code 1 is expected: one test always fails):

```sh
uv run pytest examples/pytest_demo --evalgate-trials 5 --evalgate-out examples/pytest_demo/out/results.jsonl
```

The terminal summary lists the flaky cases. For the full stability tables:

```sh
uv run python -c "from pathlib import Path; from evalgate.contract import load_results; from evalgate.aggregate import aggregate_results; from evalgate.report import render_markdown; print(render_markdown(aggregate_results(load_results(Path('examples/pytest_demo/out/results.jsonl')))))"
```

Without `--evalgate-out`, the tests run once each like any other pytest tests.

Things to know:

- **Case ids of unmarked tests are pytest node ids**, which depend on the rootdir: this demo's
  unmarked test is `examples/pytest_demo/test_demo.py::…` from the repository root. Run the
  baseline and the candidate the same way, or give every test an `evalgate_case` id.
- **The file is written only when at least one trial finished.** `--collect-only`,
  `--setup-only`, an empty selection or a usage error leave an existing file untouched.
- **A run stopped early** (`-x`, `--maxfail`, Ctrl-C) writes the trials that finished, and the
  summary warns that the run is incomplete.
- **Reruns** (for example pytest-rerunfailures): only the first run of each trial is recorded,
  so a rerun can't hide a failure.
- **pytest-xdist** (`-n`) is not supported with `--evalgate-out`.
- **A module- or session-scoped fixture that fails in teardown** fails the last trial that used
  it, as pytest reports it, so that trial's case can show up as flaky.
