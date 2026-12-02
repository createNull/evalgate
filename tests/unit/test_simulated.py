"""Tests for the seeded simulated target (examples/simulated)."""

import json
import math
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from simulated import SimConfig, simulate, write_results
from simulated.__main__ import main

from evalgate.aggregate import aggregate_results
from evalgate.contract import load_results

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "contracts" / "evalgate-results-v1.schema.json"


def _cfg(**kw: float) -> SimConfig:
    base: dict[str, float] = {"cases": 30, "trials": 10, "seed": 5}
    base.update(kw)
    return SimConfig(**base)  # type: ignore[arg-type]


@pytest.mark.unit
def test_observed_rates_match_configured_probabilities() -> None:
    """20 cases x 20 000 trials: each observed pass rate is within 5 binomial standard
    errors sqrt(p(1-p)/N) of its true p (a 5-sigma miss has probability ~6e-7 per case),
    plus an absolute floor of 1e-3 for p near 0 or 1 where the standard error vanishes.
    Both variants are checked. At 2000 cases the mean of the p_i is within 5 standard
    errors of a/(a+b) = 0.8, using the Beta variance ab/((a+b)^2 (a+b+1)) / C."""
    n = 20_000
    res = simulate(_cfg(cases=20, trials=n, delta=0.2, fraction=0.5))
    for p, trials in ((res.p_baseline, res.baseline), (res.p_candidate, res.candidate)):
        rate = trials.outcomes.mean(axis=1)
        tol = 5 * np.sqrt(p * (1 - p) / n) + 1e-3
        assert np.all(np.abs(rate - p) <= tol)

    big = simulate(_cfg(cases=2000, trials=1))
    a, b = 2.0, 0.5
    se = math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)) / 2000)
    assert abs(big.p_baseline.mean() - a / (a + b)) <= 5 * se


@pytest.mark.unit
def test_same_config_gives_identical_files(tmp_path: Path) -> None:
    for d in ("x", "y"):
        write_results(simulate(_cfg(delta=0.1)), tmp_path / d)
    for name in ("baseline.jsonl", "candidate.jsonl"):
        assert (tmp_path / "x" / name).read_bytes() == (tmp_path / "y" / name).read_bytes()


@pytest.mark.unit
@pytest.mark.parametrize("change", [{"delta": 0.3}, {"fraction": 0.4}, {"latency_factor": 3.0}])
def test_candidate_knobs_do_not_change_baseline(change: dict[str, float]) -> None:
    a = simulate(_cfg(delta=0.1, fraction=0.7))
    b = simulate(_cfg(**{"delta": 0.1, "fraction": 0.7, **change}))
    assert np.array_equal(a.p_baseline, b.p_baseline)
    assert np.array_equal(a.baseline.outcomes, b.baseline.outcomes)
    assert np.array_equal(a.baseline.latency_ms, b.baseline.latency_ms)
    assert np.array_equal(a.baseline.cost_usd, b.baseline.cost_usd)


@pytest.mark.unit
def test_raising_delta_only_turns_passes_into_failures() -> None:
    low = simulate(_cfg(delta=0.1)).candidate.outcomes
    high = simulate(_cfg(delta=0.4)).candidate.outcomes
    assert not np.any(high & ~low)
    assert np.any(low & ~high)


@pytest.mark.unit
def test_baseline_and_candidate_are_independent_draws() -> None:
    res = simulate(_cfg(delta=0.0, cases=50, trials=20))
    assert np.array_equal(res.p_baseline, res.p_candidate)
    assert not np.array_equal(res.baseline.outcomes, res.candidate.outcomes)
    assert not np.array_equal(res.baseline.latency_ms, res.candidate.latency_ms)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("cases", "fraction"), [(30, 0.5), (7, 0.5), (10, 0.25), (10, 0.0), (10, 1.0)]
)
def test_degradation(cases: int, fraction: float) -> None:
    delta = 0.3
    res = simulate(_cfg(cases=cases, trials=1, delta=delta, fraction=fraction))
    k = math.floor(fraction * cases + 0.5)
    assert int(res.degraded.sum()) == k
    assert np.array_equal(res.p_candidate[~res.degraded], res.p_baseline[~res.degraded])
    expected = np.where(res.degraded, np.maximum(res.p_baseline - delta, 0.0), res.p_baseline)
    assert np.array_equal(res.p_candidate, expected)
    assert int((res.p_candidate < res.p_baseline).sum()) == int(
        (res.degraded & (res.p_baseline > 0)).sum()
    )
    assert res.true_mean_drop == pytest.approx(float(np.mean(res.p_baseline - res.p_candidate)))
    assert res.true_mean_drop <= k * delta / cases + 1e-12


@pytest.mark.unit
def test_degradation_clips_at_zero() -> None:
    delta = 0.5
    res = simulate(_cfg(cases=200, trials=1, delta=delta, fraction=1.0))
    assert np.any(res.p_baseline < delta)  # the clip is exercised
    assert np.array_equal(res.p_candidate, np.maximum(res.p_baseline - delta, 0.0))
    assert np.any(res.p_candidate == 0.0)
    assert res.true_mean_drop < delta

    gone = simulate(_cfg(delta=1.0, fraction=1.0))
    assert np.all(gone.p_candidate == 0.0)
    assert not np.any(gone.candidate.outcomes)


@pytest.mark.unit
def test_latency_and_cost_are_finite_and_positive_and_factor_scales() -> None:
    one = simulate(_cfg())
    two = simulate(_cfg(latency_factor=2.0))
    for t in (one.baseline, one.candidate, two.candidate):
        assert np.all(np.isfinite(t.latency_ms)) and np.all(t.latency_ms > 0)
        assert np.all(np.isfinite(t.cost_usd)) and np.all(t.cost_usd > 0)
    assert np.array_equal(two.candidate.latency_ms, one.candidate.latency_ms * 2.0)
    assert np.array_equal(two.candidate.cost_usd, one.candidate.cost_usd)


@pytest.mark.unit
def test_cli_files_load_aggregate_and_match_schema(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "out"
    argv = ["--cases", "6", "--trials", "4", "--delta", "0.2", "--seed", "9"]
    assert main([*argv, "--out-dir", str(out)]) == 0
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    for variant in ("baseline", "candidate"):
        path = out / f"{variant}.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines():
            jsonschema.validate(json.loads(line), schema)
        agg = aggregate_results(load_results(path))
        assert len(agg.variants) == 1
        summary = agg.variants[0]
        assert summary.variant == variant
        kinds = {m.metric: m.kind for m in summary.metrics}
        assert all(m.n_cases == 6 for m in summary.metrics)
        assert kinds == {"correct": "boolean", "cost_usd": "numeric", "latency_ms": "numeric"}
        assert summary.n_cases == 6
        assert summary.n_records == 24


@pytest.mark.unit
def test_written_records_match_the_arrays(tmp_path: Path) -> None:
    """Each JSONL line carries exactly its own array entry: right file, case id, trial and
    metric. The large-N test checks the arrays; this ties the files the gate reads to them."""
    res = simulate(_cfg(cases=4, trials=3, delta=0.3))
    write_results(res, tmp_path)
    for variant, trials in (("baseline", res.baseline), ("candidate", res.candidate)):
        text = (tmp_path / f"{variant}.jsonl").read_text(encoding="utf-8")
        lines = [json.loads(line) for line in text.splitlines()]
        expected_keys = [(f"case-{i:04d}", t) for i in range(1, 5) for t in range(3)]
        assert [(r["case_id"], r["trial"]) for r in lines] == expected_keys
        for r in lines:
            i, t = int(r["case_id"].removeprefix("case-")) - 1, r["trial"]
            assert r["variant"] == variant
            assert r["run_id"] == f"sim-seed5-{variant}"
            assert r["metrics"] == {
                "correct": bool(trials.outcomes[i, t]),
                "latency_ms": float(trials.latency_ms[i, t]),
                "cost_usd": float(trials.cost_usd[i, t]),
            }


@pytest.mark.unit
def test_overflowing_latency_factor_raises() -> None:
    with pytest.raises(ValueError, match="overflow"):
        simulate(_cfg(latency_factor=1e308))


@pytest.mark.unit
@pytest.mark.parametrize("case", ["overflow", "out_dir_is_a_file"])
def test_cli_errors_exit_2_without_writing(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    argv = ["--cases", "3", "--trials", "2", "--out-dir", str(out)]
    if case == "overflow":
        argv += ["--latency-factor", "1e308"]
    else:
        out.write_text("not a directory", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    assert "error:" in capsys.readouterr().err
    assert not (tmp_path / "out" / "baseline.jsonl").exists()


@pytest.mark.unit
@pytest.mark.parametrize(
    "kw",
    [
        {"cases": 0},
        {"trials": 0},
        {"seed": -1},
        {"beta_a": 0.0},
        {"beta_b": -1.0},
        {"beta_a": math.inf},
        {"beta_b": math.nan},
        {"delta": -0.1},
        {"delta": 1.1},
        {"delta": math.nan},
        {"fraction": -0.1},
        {"fraction": 1.5},
        {"latency_factor": 0.0},
        {"latency_factor": math.inf},
        {"latency_trial_sigma": 0.0},
        {"latency_trial_sigma": -0.1},
        {"latency_trial_sigma": math.inf},
        {"latency_trial_sigma": math.nan},
    ],
)
def test_invalid_config_raises(kw: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        _cfg(**kw)


@pytest.mark.unit
def test_latency_trial_sigma_changes_latency_but_not_outcomes() -> None:
    a = simulate(_cfg(delta=0.1))
    b = simulate(_cfg(delta=0.1, latency_trial_sigma=1.0))
    assert np.array_equal(a.baseline.outcomes, b.baseline.outcomes)
    assert np.array_equal(a.candidate.outcomes, b.candidate.outcomes)
    assert np.array_equal(a.baseline.cost_usd, b.baseline.cost_usd)
    assert not np.array_equal(a.baseline.latency_ms, b.baseline.latency_ms)
    assert not np.array_equal(a.candidate.latency_ms, b.candidate.latency_ms)
