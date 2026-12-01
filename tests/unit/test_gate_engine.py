"""Verdict engine tests. Each branch uses data whose outcome does not depend on the seed."""

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from evalgate.aggregate import VariantSummary, aggregate_results
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.gate import (
    GateInputError,
    GateResult,
    MetricVerdict,
    Policy,
    evaluate_gate,
)

pytestmark = pytest.mark.unit

Value = bool | int | float | None
# metric -> case_id -> one value per trial
Spec = Mapping[str, Mapping[str, Sequence[Value]]]

PROP = {"kind": "proportion", "direction": "higher", "min_effect": 0.05}


def policy(metrics: Mapping[str, Mapping[str, Any]], **over: Any) -> Policy:
    doc: dict[str, Any] = {
        "schema": "evalgate.policy/v1",
        "alpha": 0.05,
        "bootstrap_resamples": 2000,
        "seed": 7,
        "min_trials": 1,
        "on_inconclusive": "warn",
        "primary_metric": next(iter(metrics)),
        "metrics": {k: dict(v) for k, v in metrics.items()},
    }
    doc.update(over)
    return Policy.model_validate(doc)


def records(variant: str, spec: Spec, suite: str = "s") -> list[ResultRecord]:
    merged: dict[tuple[str, int], dict[str, Value]] = {}
    for metric, cases in spec.items():
        for case, values in cases.items():
            for trial, value in enumerate(values):
                merged.setdefault((case, trial), {})[metric] = value
    return [
        ResultRecord(
            schema=SCHEMA_ID,
            run_id=f"run-{variant}",
            suite=suite,
            variant=variant,
            case_id=case,
            trial=trial,
            metrics=metrics,
        )
        for (case, trial), metrics in merged.items()
    ]


def summaries(
    base: Spec, cand: Spec, base_suite: str = "s", cand_suite: str = "s"
) -> tuple[VariantSummary, VariantSummary]:
    """Aggregate each side on its own, except when suites agree (kinds are then shared)."""
    if base_suite == cand_suite:
        agg = aggregate_results(
            records("base", base, base_suite) + records("cand", cand, cand_suite)
        )
        by_name = {v.variant: v for v in agg.variants}
        return by_name["base"], by_name["cand"]
    b = aggregate_results(records("base", base, base_suite)).variants[0]
    c = aggregate_results(records("cand", cand, cand_suite)).variants[0]
    return b, c


def run(pol: Policy, base: Spec, cand: Spec) -> GateResult:
    b, c = summaries(base, cand)
    return evaluate_gate(pol, b, c)


def only(result: GateResult, metric: str) -> MetricVerdict:
    return next(m for m in result.metrics if m.metric == metric)


def ids(n: int) -> list[str]:
    return [f"c{i:02d}" for i in range(n)]


def same(n: int, value: Value) -> dict[str, Sequence[Value]]:
    return {c: [value] for c in ids(n)}


# ---------------------------------------------------------------- proportion


def test_proportion_pass_identical_runs() -> None:
    # Every difference is 0, so the interval is [0, 0]: not below 0, not containing -0.05.
    spec = {"acc": {c: [i % 2 == 0] for i, c in enumerate(ids(10))}}
    result = run(policy({"acc": PROP}), spec, spec)
    m = only(result, "acc")
    assert (m.verdict, m.estimate, m.low, m.high, m.threshold) == ("PASS", 0.0, 0.0, 0.0, -0.05)
    assert (m.n_paired, m.n_dropped) == (10, 0)
    assert (m.baseline_value, m.candidate_value) == (0.5, 0.5)
    assert result.verdict == "PASS" and not result.blocking
    assert result.confidence == pytest.approx(0.95)


def test_proportion_fail_when_half_the_cases_break() -> None:
    # 40 cases, baseline all pass, candidate fails 20: 20 differences of -1 and 20 of 0,
    # so delta = -0.5 and the interval is far below 0.
    cand = {"acc": {c: [i >= 20] for i, c in enumerate(ids(40))}}
    result = run(policy({"acc": PROP}), {"acc": same(40, True)}, cand)
    m = only(result, "acc")
    assert m.verdict == "FAIL"
    assert m.estimate == pytest.approx(-0.5)
    assert m.high is not None and m.high < 0
    assert result.verdict == "FAIL" and result.blocking


def test_proportion_inconclusive_when_one_of_ten_cases_breaks() -> None:
    # Differences: nine 0s and one -1 -> delta -0.1. A resample misses the -1 with
    # probability 0.9**10 ~ 0.35 > 2.5%, so high = 0 (contains 0); three or more -1s occur
    # with probability ~0.07 > 2.5%, so low <= -0.3 <= -0.05.
    cand = {"acc": {c: [i != 0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"acc": PROP}), {"acc": same(10, True)}, cand), "acc")
    assert m.verdict == "INCONCLUSIVE"
    assert m.estimate == pytest.approx(-0.1)
    assert m.high == 0.0
    assert m.low is not None and m.low <= -0.05


def test_proportion_significant_but_smaller_than_min_effect_passes() -> None:
    # Ten trials per case: baseline 10/10, candidate 9/10 in every case, so every difference
    # is -0.1 and the interval is [-0.1, -0.1]: excludes 0, but -0.1 is not worse than -0.2.
    base = {"acc": {c: [True] * 10 for c in ids(10)}}
    cand = {"acc": {c: [True] * 9 + [False] for c in ids(10)}}
    pol = policy({"acc": {**PROP, "min_effect": 0.2}})
    m = only(run(pol, base, cand), "acc")
    assert m.verdict == "PASS"
    assert m.low == pytest.approx(-0.1) and m.high == pytest.approx(-0.1)


def test_direction_lower_flips_the_sign() -> None:
    # Same data as the FAIL test: with "lower" the pass rate dropping is an improvement.
    cand = {"acc": {c: [i >= 20] for i, c in enumerate(ids(40))}}
    base = {"acc": same(40, True)}
    pol = policy({"acc": {**PROP, "direction": "lower"}})
    m = only(run(pol, base, cand), "acc")
    assert m.verdict == "PASS"
    assert m.estimate == pytest.approx(0.5)
    # And the reverse (pass rate rising) is the regression.
    m2 = only(run(pol, cand, base), "acc")
    assert m2.verdict == "FAIL"
    assert m2.estimate == pytest.approx(-0.5)


# ---------------------------------------------------------------- continuous

LAT_LOWER = {"kind": "continuous", "direction": "lower", "max_regression_pct": 25}
LAT_HIGHER = {"kind": "continuous", "direction": "higher", "max_regression_pct": 25}


def test_continuous_pass_identical() -> None:
    spec = {"lat": {c: [100.0 + i] for i, c in enumerate(ids(5))}}
    m = only(run(policy({"lat": LAT_LOWER}), spec, spec), "lat")
    assert (m.verdict, m.estimate, m.threshold) == ("PASS", 1.0, 1.25)


def test_continuous_fail_when_latency_doubles() -> None:
    # Candidate is exactly twice the baseline in every case: ratio 2.0, interval [2, 2].
    base = {"lat": {c: [100.0 + i] for i, c in enumerate(ids(8))}}
    cand = {"lat": {c: [200.0 + 2 * i] for i, c in enumerate(ids(8))}}
    m = only(run(policy({"lat": LAT_LOWER}), base, cand), "lat")
    assert m.verdict == "FAIL"
    assert m.estimate == pytest.approx(2.0)
    assert m.low is not None and m.low > 1


def test_continuous_inconclusive() -> None:
    # Baseline 100 everywhere; candidate 100 in nine cases and 200 in one: ratio 1.1.
    # A resample has no 200 with probability 0.35, so low = 1.0 (<= 1); four or more 200s
    # occur with probability 0.013 < 2.5% while three or more occur with 0.07, so the upper
    # bound is 1.3 >= 1.25.
    base = {"lat": same(10, 100.0)}
    cand = {"lat": {c: [200.0 if i == 0 else 100.0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"lat": LAT_LOWER}), base, cand), "lat")
    assert m.verdict == "INCONCLUSIVE"
    assert m.estimate == pytest.approx(1.1)
    assert m.low == pytest.approx(1.0)
    assert m.high is not None and m.high >= 1.25


def test_continuous_higher_mirror() -> None:
    # Throughput halves in every case: ratio 0.5 < 0.75 and below 1 -> FAIL.
    base = {"tps": same(6, 100.0)}
    fail = only(run(policy({"tps": LAT_HIGHER}), base, {"tps": same(6, 50.0)}), "tps")
    assert (fail.verdict, fail.threshold) == ("FAIL", 0.75)
    # Nine cases unchanged, one drops to 0: ratio 0.9. P(no zero drawn) ~ 0.35 so high = 1.0;
    # three or more zeros (prob ~0.07) give ratio 0.7 <= 0.75, so low <= 0.75.
    cand = {"tps": {c: [0.0 if i == 0 else 100.0] for i, c in enumerate(ids(10))}}
    inc = only(run(policy({"tps": LAT_HIGHER}), {"tps": same(10, 100.0)}, cand), "tps")
    assert inc.verdict == "INCONCLUSIVE"
    # An improvement passes.
    ok = only(run(policy({"tps": LAT_HIGHER}), base, {"tps": same(6, 150.0)}), "tps")
    assert ok.verdict == "PASS"


def test_continuous_zero_baseline_mean_is_inconclusive() -> None:
    m = only(run(policy({"lat": LAT_LOWER}), {"lat": same(4, 0.0)}, {"lat": same(4, 5.0)}), "lat")
    assert m.verdict == "INCONCLUSIVE"
    assert "baseline mean is 0" in m.reason


def test_continuous_resample_with_zero_baseline_is_inconclusive() -> None:
    # One nonzero baseline in ten cases: a resample misses it with probability 0.35.
    base = {"lat": {c: [100.0 if i == 0 else 0.0] for i, c in enumerate(ids(10))}}
    cand = {"lat": same(10, 100.0)}
    m = only(run(policy({"lat": LAT_LOWER}), base, cand), "lat")
    assert m.verdict == "INCONCLUSIVE"
    assert "resample" in m.reason


# ---------------------------------------------------------------- hard

HARD_TRUE = {"kind": "hard", "fail_if": True}
HARD_FALSE = {"kind": "hard", "fail_if": False}


def test_hard_violation_fails_and_lists_cases() -> None:
    base = {"inj": {"b": [False, False], "a": [False, False], "c": [False, False]}}
    cand = {"inj": {"b": [True, True], "a": [False, False], "c": [True, False]}}
    result = run(policy({"inj": HARD_TRUE}), base, cand)
    m = only(result, "inj")
    assert (m.verdict, m.violations, m.violating_cases) == ("FAIL", 3, ["b", "c"])
    assert (m.estimate, m.threshold, m.baseline_value, m.candidate_value) == (None,) * 4
    assert result.blocking


def test_hard_fail_if_false_counts_passes_as_violations() -> None:
    spec = {"grounded": {"a": [True, True], "b": [True, False]}}
    m = only(run(policy({"grounded": HARD_FALSE}), spec, spec), "grounded")
    assert (m.verdict, m.violations, m.violating_cases) == ("FAIL", 1, ["b"])


def test_hard_clean_passes_even_if_baseline_was_dirty() -> None:
    base = {"inj": {"a": [True, True]}}
    cand = {"inj": {"a": [False, False]}}
    m = only(run(policy({"inj": HARD_TRUE}), base, cand), "inj")
    assert (m.verdict, m.violations, m.violating_cases) == ("PASS", 0, [])


def test_hard_without_candidate_values_is_inconclusive() -> None:
    base: Spec = {"inj": {"a": [False]}, "x": {"a": [True]}}
    cand: Spec = {"inj": {"a": [None]}, "x": {"a": [True]}}
    m = only(run(policy({"inj": HARD_TRUE}), base, cand), "inj")
    assert (m.verdict, m.reason) == ("INCONCLUSIVE", "no values to check")


# ---------------------------------------------------------------- info, pairing


def test_info_metric_has_no_verdict_and_does_not_affect_overall() -> None:
    base: Spec = {"acc": same(5, True), "cost": {c: [1.0 + i] for i, c in enumerate(ids(5))}}
    cand: Spec = {"acc": same(5, True), "cost": {c: [10.0 + i] for i, c in enumerate(ids(5))}}
    pol = policy({"acc": PROP, "cost": {"kind": "info"}})
    result = run(pol, base, cand)
    cost = only(result, "cost")
    assert (cost.verdict, cost.reason, cost.n_paired, cost.n_dropped) == (None, "info only", 5, 0)
    assert (cost.baseline_value, cost.candidate_value) == (3.0, 12.0)
    assert result.verdict == "PASS"


def test_fewer_than_two_paired_cases_is_inconclusive() -> None:
    # b is null in both runs (not applicable), so only a is paired.
    base: Spec = {"acc": {"a": [True], "b": [None]}}
    cand: Spec = {"acc": {"a": [False], "b": [None]}}
    m = only(run(policy({"acc": PROP}), base, cand), "acc")
    assert (m.verdict, m.reason) == ("INCONCLUSIVE", "fewer than 2 paired cases")
    assert (m.n_paired, m.n_dropped, m.n_unmatched) == (1, 1, 0)
    assert (m.baseline_value, m.candidate_value) == (1.0, 0.0)
    cont = {"kind": "continuous", "direction": "lower", "max_regression_pct": 10}
    m2 = only(run(policy({"lat": cont}), {"lat": {"a": [1.0]}}, {"lat": {"a": [1.0]}}), "lat")
    assert m2.verdict == "INCONCLUSIVE" and m2.n_paired == 1


def test_values_in_only_one_run_make_the_metric_inconclusive() -> None:
    # Same cases a-d in both runs. Paired: a, b. c has values only in the baseline (every
    # candidate trial was null, e.g. errored), d is null in both. Dropped: c and d; c is the
    # one unmatched case, and it must not be silently ignored.
    base: Spec = {"acc": {"a": [True], "b": [True], "c": [True], "d": [None]}}
    cand: Spec = {"acc": {"a": [True], "b": [True], "c": [None], "d": [None]}}
    m = only(run(policy({"acc": PROP}), base, cand), "acc")
    assert (m.n_paired, m.n_dropped, m.n_unmatched) == (2, 2, 1)
    assert (m.verdict, m.reason) == ("INCONCLUSIVE", "1 case(s) have values in only one run")


def test_runs_with_different_cases_are_an_input_error() -> None:
    # A partial candidate run must not be gated as if it were complete.
    base: Spec = {"acc": same(150, True)}
    cand: Spec = {"acc": {c: [True] for c in ids(2)}}
    with pytest.raises(GateInputError, match="148 only in baseline"):
        run(policy({"acc": PROP}), base, cand)
    # Case ids that differ only by capitalisation are different cases.
    with pytest.raises(GateInputError, match="different cases"):
        run(
            policy({"acc": PROP}),
            {"acc": {"A": [True], "b": [True]}},
            {"acc": {"a": [True], "b": [True]}},
        )


def test_exact_tie_at_min_effect_passes() -> None:
    # Every case: baseline 20/20, candidate 19/20 -> delta exactly -0.05 per case (computed as
    # -0.050000000000000044 in floats). The rule says FAIL only when worse than -min_effect.
    base: Spec = {"acc": {c: [True] * 20 for c in ids(5)}}
    cand: Spec = {"acc": {c: [True] * 19 + [False] for c in ids(5)}}
    for direction in ("higher", "lower"):
        rule = {"kind": "proportion", "direction": direction, "min_effect": 0.05}
        flip = direction == "lower"
        m = only(run(policy({"acc": rule}), cand if flip else base, base if flip else cand), "acc")
        assert m.verdict == "PASS", (direction, m.reason)


# ---------------------------------------------------------------- overall


def test_overall_fail_dominates_inconclusive() -> None:
    cand: Spec = {"a": {c: [i >= 20] for i, c in enumerate(ids(40))}, "b": {"c00": [True]}}
    base: Spec = {"a": same(40, True), "b": {"c00": [True]}}
    result = run(policy({"a": PROP, "b": PROP}, on_inconclusive="fail"), base, cand)
    assert [m.verdict for m in result.metrics] == ["FAIL", "INCONCLUSIVE"]
    assert result.verdict == "FAIL" and result.blocking


@pytest.mark.parametrize(("mode", "blocking"), [("warn", False), ("fail", True)])
def test_inconclusive_blocking_follows_policy(mode: str, blocking: bool) -> None:
    spec = {"acc": {"a": [True]}}
    result = run(policy({"acc": PROP}, on_inconclusive=mode), spec, spec)
    assert result.verdict == "INCONCLUSIVE"
    assert result.blocking is blocking
    assert result.on_inconclusive == mode


def test_result_metadata_and_sorting() -> None:
    spec = {"zeta": same(3, True), "alpha": same(3, True)}
    result = run(policy({"zeta": PROP, "alpha": PROP}), spec, spec)
    assert [m.metric for m in result.metrics] == ["alpha", "zeta"]
    assert (result.suite, result.baseline_variant, result.candidate_variant) == (
        "s",
        "base",
        "cand",
    )
    assert (result.primary_metric, result.seed, result.bootstrap_resamples) == ("zeta", 7, 2000)
    assert result.alpha == 0.05


def test_deterministic_json() -> None:
    cand = {"acc": {c: [i != 0] for i, c in enumerate(ids(10))}}
    base = {"acc": same(10, True)}
    pol = policy({"acc": PROP})
    first = run(pol, base, cand).model_dump_json()
    assert run(pol, base, cand).model_dump_json() == first


# ---------------------------------------------------------------- input errors


def test_suite_mismatch() -> None:
    spec = {"acc": same(3, True)}
    b, c = summaries(spec, spec, base_suite="s1", cand_suite="s2")
    with pytest.raises(GateInputError, match="suite mismatch"):
        evaluate_gate(policy({"acc": PROP}), b, c)


def test_missing_metric() -> None:
    spec = {"acc": same(3, True)}
    with pytest.raises(GateInputError, match="'other'.*missing"):
        run(policy({"acc": PROP, "other": PROP}), spec, spec)
    # Aggregated separately (as the CLI does), the baseline has no "other" at all.
    b = aggregate_results(records("base", spec)).variants[0]
    c = aggregate_results(records("cand", {"acc": same(3, True), "other": same(3, True)})).variants[
        0
    ]
    with pytest.raises(GateInputError, match="'other'.*'base'"):
        evaluate_gate(policy({"acc": PROP, "other": PROP}), b, c)


def test_kind_mismatch() -> None:
    nums = {"acc": same(3, 1.5)}
    with pytest.raises(GateInputError, match="proportion.*numeric"):
        run(policy({"acc": PROP}), nums, nums)
    bools = {"lat": same(3, True)}
    with pytest.raises(GateInputError, match="continuous.*boolean"):
        run(policy({"lat": LAT_LOWER}), bools, bools)
    with pytest.raises(GateInputError, match="hard.*numeric"):
        run(policy({"h": HARD_TRUE}), {"h": same(3, 1.0)}, {"h": same(3, 1.0)})


def test_min_trials_violation() -> None:
    base = {"acc": {"a": [True] * 3, "b": [True] * 3, "c": [True] * 3}}
    cand = {"acc": {"a": [True] * 3, "b": [True, True], "c": [True]}}
    with pytest.raises(GateInputError, match=r"'cand' has 2 case\(s\).*b, c"):
        run(policy({"acc": PROP}, min_trials=3), base, cand)


def test_negative_continuous_values() -> None:
    base = {"lat": {"a": [1.0], "b": [1.0], "c": [1.0]}}
    cand = {"lat": {"a": [1.0], "b": [-2.0], "c": [1.0]}}
    with pytest.raises(GateInputError, match="negative.*'cand'.*b"):
        run(policy({"lat": LAT_LOWER}), base, cand)
