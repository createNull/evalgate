"""Verdict engine tests. The gate is deterministic: each branch uses hand-checkable data."""

import math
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
from evalgate.stats import paired_log_ratio_t_interval, paired_t_interval

pytestmark = pytest.mark.unit

Value = bool | int | float | None
# metric -> case_id -> one value per trial
Spec = Mapping[str, Mapping[str, Sequence[Value]]]

PROP = {"kind": "proportion", "direction": "higher", "min_effect": 0.05}


def policy(metrics: Mapping[str, Mapping[str, Any]], **over: Any) -> Policy:
    doc: dict[str, Any] = {
        "schema": "evalgate.policy/v1",
        "alpha": 0.05,
        "min_trials": 1,
        # Rule tests use small hand-checkable data; the default of 20 has its own test.
        "min_cases": 2,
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
    # One statistical metric: each bound is one-sided at 1 - 0.05, so the interval is 90%.
    assert result.n_statistical_metrics == 1
    assert result.interval_confidence == pytest.approx(0.90)
    assert "confidence" not in GateResult.model_fields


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
    # Differences: nine 0s and one -1 -> mean -0.1, sd = sqrt(0.1 * 0.9 * 10 / 9) = 0.3162,
    # standard error 0.1, t(0.95, 9 df) = 1.833. Interval -0.1 +/- 0.1833 = [-0.283, 0.083]:
    # contains 0 (so not FAIL) and reaches below -0.05 (so not PASS).
    cand = {"acc": {c: [i != 0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"acc": PROP}), {"acc": same(10, True)}, cand), "acc")
    assert m.verdict == "INCONCLUSIVE"
    assert m.estimate == pytest.approx(-0.1)
    assert m.low == pytest.approx(-0.2833, abs=1e-3)
    assert m.high == pytest.approx(0.0833, abs=1e-3)
    assert "non-inferiority" in m.reason


def test_proportion_significant_regression_inside_min_effect_is_inconclusive() -> None:
    # The old rule PASSed this. 100 cases, 3 break: differences are three -1s and 97 0s, mean
    # -0.03 (within min_effect 0.05, so not FAIL). sd = 0.1714, se = 0.01714, t(0.95, 99) =
    # 1.660, interval [-0.0585, -0.0015]: entirely below 0, yet it reaches below -0.05, so a
    # drop of 0.05 or more is not ruled out -> INCONCLUSIVE.
    cand = {"acc": {c: [i >= 3] for i, c in enumerate(ids(100))}}
    m = only(run(policy({"acc": PROP}), {"acc": same(100, True)}, cand), "acc")
    assert m.verdict == "INCONCLUSIVE"
    assert m.estimate == pytest.approx(-0.03)
    assert m.high is not None and m.high < 0
    assert m.low is not None and m.low < -0.05


def test_proportion_confidently_smaller_than_min_effect_passes() -> None:
    # 400 cases, 12 break: mean -0.03, sd = 0.1707, se = 0.00854, t(0.95, 399) = 1.649,
    # interval [-0.0441, -0.0159]: excludes 0 but low > -0.05 -> non-inferiority shown.
    cand = {"acc": {c: [i >= 12] for i, c in enumerate(ids(400))}}
    m = only(run(policy({"acc": PROP}), {"acc": same(400, True)}, cand), "acc")
    assert m.verdict == "PASS"
    assert m.high is not None and m.high < 0
    assert m.low is not None and m.low > -0.05
    assert "lower bound above -0.05" in m.reason


def test_proportion_significant_but_smaller_than_min_effect_passes() -> None:
    # Ten trials per case: baseline 10/10, candidate 9/10 in every case, so every difference
    # is -0.1 and the interval is [-0.1, -0.1]: excludes 0, but low -0.1 > -0.2.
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
    # Candidate is exactly twice the baseline in every case: geometric mean ratio 2.0, zero width.
    base = {"lat": {c: [100.0 + i] for i, c in enumerate(ids(8))}}
    cand = {"lat": {c: [200.0 + 2 * i] for i, c in enumerate(ids(8))}}
    m = only(run(policy({"lat": LAT_LOWER}), base, cand), "lat")
    assert m.verdict == "FAIL"
    assert m.estimate == pytest.approx(2.0)
    assert m.low is not None and m.low > 1


def test_continuous_inconclusive() -> None:
    """Baseline 100 in all 10 cases; candidate 100 in nine and 300 in one (ratio 3).

    Log ratios: nine 0 and one ln 3, so mean = ln3 / 10 and sd = ln3 / sqrt(10)
    (variance = ln3^2 * (1/10)(9/10) * 10/9 = ln3^2 / 10), se = sd / sqrt(10) = ln3 / 10.
    Interval confidence is 90% (k = 1), t quantile for 9 df at 0.95 is 1.833113 (standard t
    table). So low = exp(ln3/10 * (1 - 1.833113)) = 0.9125 and
    high = exp(ln3/10 * (1 + 1.833113)) = 1.3651, estimate 3^0.1 = 1.1161. Low is not above 1
    (not FAIL) and high is above 1.25 (not PASS).
    """
    base = {"lat": same(10, 100.0)}
    cand = {"lat": {c: [300.0 if i == 0 else 100.0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"lat": LAT_LOWER}), base, cand), "lat")
    k = math.log(3) / 10
    assert m.verdict == "INCONCLUSIVE"
    assert m.estimate == pytest.approx(3**0.1)
    assert m.low == pytest.approx(math.exp(k * (1 - 1.833113)), abs=1e-5)
    assert m.high == pytest.approx(math.exp(k * (1 + 1.833113)), abs=1e-5)
    assert "geometric mean ratio" in m.reason


def test_continuous_non_inferiority_both_directions() -> None:
    # A constant scale factor gives a zero-width interval [r, r]: the verdict follows r alone.
    base_lat = {"lat": {c: [100.0 * (1 + i)] for i, c in enumerate(ids(6))}}

    def scaled(factor: float) -> Spec:
        return {"lat": {c: [100.0 * (1 + i) * factor] for i, c in enumerate(ids(6))}}

    # Lower is better, threshold 1.25: 1.1 is inside (PASS), 1.25 is a tie (neither FAIL nor
    # PASS), 1.5 is beyond (FAIL), 0.8 is an improvement (PASS).
    for factor, expected in [(1.1, "PASS"), (1.25, "INCONCLUSIVE"), (1.5, "FAIL"), (0.8, "PASS")]:
        m = only(run(policy({"lat": LAT_LOWER}), base_lat, scaled(factor)), "lat")
        assert m.verdict == expected, (factor, m.reason)
    # Higher is better, threshold 0.75: mirrored.
    for factor, expected in [(0.9, "PASS"), (0.75, "INCONCLUSIVE"), (0.5, "FAIL"), (1.3, "PASS")]:
        m = only(run(policy({"lat": LAT_HIGHER}), base_lat, scaled(factor)), "lat")
        assert m.verdict == expected, (factor, m.reason)


def test_continuous_higher_mirror() -> None:
    # Throughput halves in every case: ratio 0.5 < 0.75 and below 1 -> FAIL.
    base = {"tps": same(6, 100.0)}
    fail = only(run(policy({"tps": LAT_HIGHER}), base, {"tps": same(6, 50.0)}), "tps")
    assert (fail.verdict, fail.threshold) == ("FAIL", 0.75)
    # Nine cases at 300, one drops to 100 (ratio 1/3): mirror image of the INCONCLUSIVE test
    # above, so estimate 3^-0.1 = 0.896, low = exp(-ln3/10 * (1 + 1.833113)) = 0.7325 (not above
    # 0.75: not PASS) and high = exp(-ln3/10 * (1 - 1.833113)) = 1.0959 (not below 1: not FAIL).
    cand = {"tps": {c: [100.0 if i == 0 else 300.0] for i, c in enumerate(ids(10))}}
    inc = only(run(policy({"tps": LAT_HIGHER}), {"tps": same(10, 300.0)}, cand), "tps")
    assert inc.verdict == "INCONCLUSIVE"
    assert inc.low == pytest.approx(0.7325, abs=1e-4)
    assert inc.high == pytest.approx(1.0959, abs=1e-4)
    # An improvement passes.
    ok = only(run(policy({"tps": LAT_HIGHER}), base, {"tps": same(6, 150.0)}), "tps")
    assert ok.verdict == "PASS"


def test_continuous_zero_values_are_inconclusive_and_counted() -> None:
    # Every baseline value is 0: four cases have a 0.
    m = only(run(policy({"lat": LAT_LOWER}), {"lat": same(4, 0.0)}, {"lat": same(4, 5.0)}), "lat")
    assert m.verdict == "INCONCLUSIVE"
    assert m.reason == "4 case(s) have a value of 0; log ratio undefined"
    # One zero in the candidate only.
    cand = {"lat": {c: [0.0 if i == 0 else 100.0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"lat": LAT_LOWER}), {"lat": same(10, 100.0)}, cand), "lat")
    assert (m.verdict, m.reason) == (
        "INCONCLUSIVE",
        "1 case(s) have a value of 0; log ratio undefined",
    )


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
    assert (m.verdict, m.reason) == ("INCONCLUSIVE", "fewer than 2 paired cases (1)")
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


def test_exact_tie_at_min_effect_is_inconclusive() -> None:
    # Every case: baseline 20/20, candidate 19/20 -> delta exactly -0.05 per case (computed as
    # -0.050000000000000044 in floats), interval [-0.05, -0.05]. FAIL needs an estimate worse
    # than -min_effect and PASS needs low above -min_effect: a drop of exactly m is neither
    # "bigger than m" nor "smaller than m". The 1e-9 tolerance keeps float noise out of it.
    base: Spec = {"acc": {c: [True] * 20 for c in ids(5)}}
    cand: Spec = {"acc": {c: [True] * 19 + [False] for c in ids(5)}}
    for direction in ("higher", "lower"):
        rule = {"kind": "proportion", "direction": direction, "min_effect": 0.05}
        flip = direction == "lower"
        m = only(run(policy({"acc": rule}), cand if flip else base, base if flip else cand), "acc")
        assert m.verdict == "INCONCLUSIVE", (direction, m.reason)


def test_bonferroni_splits_alpha_across_statistical_metrics_only() -> None:
    # Same data for the first metric; the 5-metric policy adds four more proportion metrics
    # plus a hard and an info metric, which must not count toward k.
    cand = {"acc": {c: [i >= 5] for i, c in enumerate(ids(10))}}  # half the cases break
    base = {"acc": same(10, True)}
    one = run(policy({"acc": PROP}), base, cand)
    names = ["acc", "m1", "m2", "m3", "m4"]
    extra: dict[str, Mapping[str, Any]] = {n: PROP for n in names}
    extra["inj"] = HARD_TRUE
    extra["note"] = {"kind": "info"}
    b5: dict[str, Mapping[str, Sequence[Value]]] = {n: same(10, True) for n in names}
    c5: dict[str, Mapping[str, Sequence[Value]]] = {n: cand["acc"] for n in names}
    b5["inj"] = c5["inj"] = same(10, False)
    b5["note"] = c5["note"] = same(10, 1.0)
    five = run(policy(extra), b5, c5)
    assert (one.n_statistical_metrics, five.n_statistical_metrics) == (1, 5)
    # Two-sided 1 - 2*alpha/k: 0.90 for k=1, 0.98 for k=5; per bound 1 - alpha/k: 0.95, 0.99.
    assert one.interval_confidence == pytest.approx(0.90)
    assert five.interval_confidence == pytest.approx(0.98)
    assert one.bound_confidence == pytest.approx(0.95)
    assert five.bound_confidence == pytest.approx(0.99)
    a, b = only(one, "acc"), only(five, "acc")
    assert a.estimate == b.estimate == pytest.approx(-0.5)
    assert a.low is not None and a.high is not None and b.low is not None and b.high is not None
    assert (b.high - b.low) > (a.high - a.low)


def test_no_statistical_metric_has_no_interval_confidence() -> None:
    spec = {"inj": same(3, False)}
    result = run(policy({"inj": HARD_TRUE}), spec, spec)
    assert (result.n_statistical_metrics, result.interval_confidence) == (0, None)
    assert result.verdict == "PASS"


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
    assert result.primary_metric == "zeta"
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


def test_intervals_use_the_bonferroni_level_for_both_kinds() -> None:
    # One statistical metric per policy, so k = 1 and every interval must be two-sided at
    # 1 - 2*0.05/1 = 0.90, not at 1 - alpha = 0.95. Each engine interval must equal the stats
    # function called directly at 0.90 (cases sorted c00..c07, as the engine pairs them).
    rates = [1.0, 0.5, 1.0, 0.5, 1.0, 1.0, 0.5, 1.0]
    base_p: Spec = {"acc": {c: [True, True] for c in ids(8)}}
    cand_p: Spec = {"acc": {c: [True, r == 1.0] for c, r in zip(ids(8), rates, strict=True)}}
    m = only(run(policy({"acc": PROP}), base_p, cand_p), "acc")
    want = paired_t_interval([1.0] * 8, rates, confidence=0.90)
    assert (m.estimate, m.low, m.high) == (want.estimate, want.low, want.high)
    assert m.low != paired_t_interval([1.0] * 8, rates, confidence=0.95).low

    base_l = [100.0, 120.0, 90.0, 110.0, 105.0, 95.0, 130.0, 100.0]
    cand_l = [110.0, 118.0, 99.0, 140.0, 100.0, 97.0, 150.0, 104.0]
    base_c: Spec = {"lat": {c: [v] for c, v in zip(ids(8), base_l, strict=True)}}
    cand_c: Spec = {"lat": {c: [v] for c, v in zip(ids(8), cand_l, strict=True)}}
    lat = only(run(policy({"lat": LAT_LOWER}), base_c, cand_c), "lat")
    want_r = paired_log_ratio_t_interval(base_l, cand_l, confidence=0.90)
    assert (lat.estimate, lat.low, lat.high) == (want_r.estimate, want_r.low, want_r.high)
    assert lat.low != paired_log_ratio_t_interval(base_l, cand_l, confidence=0.95).low


def test_continuous_large_estimate_without_low_above_one_is_not_fail() -> None:
    """Ten cases at 1.0 in both runs, except one candidate case at 10.0 (ratio 10).

    Log ratios: nine 0 and one ln10, so mean = se = ln10 / 10 (as in the ratio-3 test), and
    the 90% interval (t = 1.833113, 9 df) is exp(ln10/10 * (1 -/+ ... )): low =
    exp(ln10/10 * (1 - 1.833113)) = 0.8255, high = exp(ln10/10 * (1 + 1.833113)) = 1.9201,
    estimate 10^0.1 = 1.2589, above the 1.25 threshold. But low <= 1 so it is not a FAIL,
    and high > 1.25 so not a PASS: INCONCLUSIVE.
    """
    base: Spec = {"lat": same(10, 1.0)}
    cand: Spec = {"lat": {c: [10.0 if i == 0 else 1.0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"lat": LAT_LOWER}), base, cand), "lat")
    k = math.log(10) / 10
    assert m.estimate == pytest.approx(10**0.1)
    assert m.low == pytest.approx(math.exp(k * (1 - 1.833113)), abs=1e-5)
    assert m.high == pytest.approx(math.exp(k * (1 + 1.833113)), abs=1e-5)
    assert m.verdict == "INCONCLUSIVE"


def test_continuous_higher_low_estimate_without_high_below_one_is_not_fail() -> None:
    """Mirror of the test above for direction "higher": ten cases at 1.0 in both runs, except
    one candidate case at 0.05 (ratio 1/20).

    Log ratios: nine 0 and one -ln20, so mean = -ln20 / 10 and se = ln20 / 10. The 90% interval
    (t = 1.833113, 9 df) has low = exp(-ln20/10 * (1 + 1.833113)) = 0.4280 and high =
    exp(-ln20/10 * (1 - 1.833113)) = 1.2835; estimate 20^-0.1 = 0.7411, below the 0.75
    threshold. But high >= 1 so it is not a FAIL, and low <= 0.75 so not a PASS: INCONCLUSIVE.
    """
    base: Spec = {"tps": same(10, 1.0)}
    cand: Spec = {"tps": {c: [0.05 if i == 0 else 1.0] for i, c in enumerate(ids(10))}}
    m = only(run(policy({"tps": LAT_HIGHER}), base, cand), "tps")
    k = math.log(20) / 10
    assert m.estimate == pytest.approx(20**-0.1)
    assert m.low == pytest.approx(math.exp(-k * (1 + 1.833113)), abs=1e-5)
    assert m.high == pytest.approx(math.exp(-k * (1 - 1.833113)), abs=1e-5)
    assert m.verdict == "INCONCLUSIVE"


def test_default_min_cases_keeps_small_suites_inconclusive() -> None:
    # Without min_cases in the policy the default is 20 (ADR-0001 §5). Half of 10 cases
    # breaking is a clear regression, but 10 paired cases are too few: INCONCLUSIVE. The same
    # pattern over 20 cases FAILs.
    doc_without_min_cases = policy({"acc": PROP}).model_dump(by_alias=True, exclude={"min_cases"})
    default = Policy.model_validate(doc_without_min_cases)
    assert default.min_cases == 20
    small = {"acc": {c: [i >= 5] for i, c in enumerate(ids(10))}}
    m = only(run(default, {"acc": same(10, True)}, small), "acc")
    assert (m.verdict, m.reason) == ("INCONCLUSIVE", "fewer than 20 paired cases (10)")
    big = {"acc": {c: [i >= 10] for i, c in enumerate(ids(20))}}
    assert only(run(default, {"acc": same(20, True)}, big), "acc").verdict == "FAIL"
    # Continuous metrics follow the same minimum: latency doubled on all 10 cases would FAIL
    # with enough cases, but stays INCONCLUSIVE below 20.
    lat_policy = policy({"lat": LAT_LOWER}).model_copy(update={"min_cases": 20})
    doubled = {"lat": {c: [2.0] for c in ids(10)}}
    lat = only(run(lat_policy, {"lat": same(10, 1.0)}, doubled), "lat")
    assert (lat.verdict, lat.reason) == ("INCONCLUSIVE", "fewer than 20 paired cases (10)")


def test_overflowing_latency_ratio_is_inconclusive() -> None:
    # Baseline 1e-300 against candidate 1e10 on every case: the ratio overflows to inf, which
    # can't be judged (or written as JSON), so the metric is INCONCLUSIVE, not a crash.
    m = only(
        run(policy({"lat": LAT_LOWER}), {"lat": same(3, 1e-300)}, {"lat": same(3, 1e10)}), "lat"
    )
    assert (m.verdict, m.reason) == (
        "INCONCLUSIVE",
        "geometric mean ratio is outside the floating-point range",
    )
