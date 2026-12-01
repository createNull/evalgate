"""Aggregation tests with hand-built records; expected numbers are worked by hand."""

import random
from collections.abc import Mapping

import pytest

from evalgate.aggregate import (
    Aggregation,
    AggregationError,
    CaseMetricSummary,
    MetricSummary,
    aggregate_results,
)
from evalgate.contract import SCHEMA_ID, ResultRecord

pytestmark = pytest.mark.unit

Metrics = Mapping[str, bool | int | float | None]


def rec(
    case: str,
    trial: int,
    metrics: Metrics,
    variant: str = "base",
    suite: str = "s",
    run_id: str = "r1",
) -> ResultRecord:
    return ResultRecord(
        schema=SCHEMA_ID,
        run_id=run_id,
        suite=suite,
        variant=variant,
        case_id=case,
        trial=trial,
        metrics=dict(metrics),
    )


def case_of(agg: Aggregation, case: str, metric: str, variant: str = "base") -> CaseMetricSummary:
    v = next(x for x in agg.variants if x.variant == variant)
    return next(c for c in v.cases if c.case_id == case and c.metric == metric)


def metric_of(agg: Aggregation, metric: str, variant: str = "base") -> MetricSummary:
    v = next(x for x in agg.variants if x.variant == variant)
    return next(m for m in v.metrics if m.metric == metric)


def test_boolean_flaky_case() -> None:
    # 2 true of 3 trials: pass_count 2, rate 2/3.
    agg = aggregate_results([rec("a", i, {"ok": b}) for i, b in enumerate([True, True, False])])
    c = case_of(agg, "a", "ok")
    assert (c.kind, c.n_trials, c.n_values, c.pass_count) == ("boolean", 3, 3, 2)
    assert c.pass_rate == pytest.approx(2 / 3)
    assert c.stability == "flaky"
    assert c.mean is None and c.median is None


def test_stable_and_single_trial() -> None:
    records = [
        rec("p", 0, {"ok": True}),
        rec("p", 1, {"ok": True}),
        rec("f", 0, {"ok": False}),
        rec("f", 1, {"ok": False}),
        rec("s", 0, {"ok": True}),
    ]
    agg = aggregate_results(records)
    assert case_of(agg, "p", "ok").stability == "stable_pass"
    assert case_of(agg, "f", "ok").stability == "stable_fail"
    assert case_of(agg, "s", "ok").stability is None
    m = metric_of(agg, "ok")
    assert (m.n_stable_pass, m.n_stable_fail, m.n_flaky, m.n_unclassified) == (1, 1, 0, 1)


def test_all_null_metric_is_empty() -> None:
    agg = aggregate_results(
        [rec("a", 0, {"x": None, "ok": True}), rec("a", 1, {"x": None, "ok": True})]
    )
    c = case_of(agg, "a", "x")
    assert (c.kind, c.n_values, c.n_null, c.n_missing) == ("empty", 0, 2, 0)
    assert c.pass_count is None and c.pass_rate is None
    assert c.mean is None and c.median is None and c.stability is None
    m = metric_of(agg, "x")
    assert (m.kind, m.n_cases, m.n_null) == ("empty", 0, 2)
    assert m.pass_rate is None and m.mean is None and m.case_mean is None


def test_missing_key_counted() -> None:
    records = [
        rec("a", 0, {"ok": True, "q": True}),
        rec("a", 1, {"ok": True}),
        rec("a", 2, {"ok": True, "q": None}),
    ]
    c = case_of(aggregate_results(records), "a", "q")
    assert (c.n_trials, c.n_values, c.n_null, c.n_missing) == (3, 1, 1, 1)
    assert c.n_trials == c.n_values + c.n_null + c.n_missing
    assert c.stability is None  # one value only


def test_metric_in_one_variant_only() -> None:
    records = [
        rec("a", 0, {"ok": True, "extra": 1.5}, variant="cand"),
        rec("a", 0, {"ok": True}, variant="base"),
        rec("a", 1, {"ok": False}, variant="base"),
    ]
    agg = aggregate_results(records)
    c = case_of(agg, "a", "extra", variant="base")
    assert (c.kind, c.n_trials, c.n_values, c.n_missing, c.mean) == ("numeric", 2, 0, 2, None)
    m = metric_of(agg, "extra", variant="base")
    assert (m.n_cases, m.n_values, m.n_missing, m.mean) == (0, 0, 2, None)
    assert metric_of(agg, "extra", variant="cand").mean == 1.5


def test_numeric_mean_median() -> None:
    odd = aggregate_results([rec("a", i, {"lat": v}) for i, v in enumerate([1, 2.5, 6])])
    c = case_of(odd, "a", "lat")
    # mean (1 + 2.5 + 6) / 3 = 3.1666...; median of 3 values = 2.5
    assert c.mean == pytest.approx(9.5 / 3) and c.median == 2.5
    even = aggregate_results([rec("a", i, {"n": v}) for i, v in enumerate([1, 2, 3, 10])])
    c = case_of(even, "a", "n")
    # mean 16/4 = 4; median (2 + 3) / 2 = 2.5
    assert c.mean == 4.0 and c.median == 2.5
    ints = aggregate_results([rec("a", i, {"n": v}) for i, v in enumerate([1, 3, 5])])
    c = case_of(ints, "a", "n")
    assert isinstance(c.mean, float) and isinstance(c.median, float)
    assert (c.mean, c.median) == (3.0, 3.0)
    assert c.pass_count is None and c.pass_rate is None and c.stability is None


def test_suite_pooled_vs_case_pass_rate() -> None:
    # case a: 1 of 1 passes (rate 1); case b: 1 of 3 pass (rate 1/3).
    records = [rec("a", 0, {"ok": True})] + [rec("b", i, {"ok": i == 0}) for i in range(3)]
    m = metric_of(aggregate_results(records), "ok")
    assert (m.n_cases, m.n_values, m.pass_count) == (2, 4, 2)
    assert m.pass_rate == 0.5  # pooled 2/4
    assert m.case_pass_rate == pytest.approx((1 + 1 / 3) / 2)  # 2/3
    assert m.n_unclassified == 1 and m.n_flaky == 1


def test_suite_numeric_pooled_vs_case_mean() -> None:
    # case a: [10] mean 10; case b: [0, 0, 0] mean 0. Pooled mean 10/4, case_mean 5.
    records = [rec("a", 0, {"n": 10})] + [rec("b", i, {"n": 0}) for i in range(3)]
    m = metric_of(aggregate_results(records), "n")
    assert m.mean == 2.5 and m.case_mean == 5.0
    assert m.median == 0.0  # sorted [0, 0, 0, 10]: (0 + 0) / 2


def test_errors() -> None:
    with pytest.raises(AggregationError, match="no records"):
        aggregate_results([])
    with pytest.raises(AggregationError, match="'mixed'"):
        aggregate_results([rec("a", 0, {"mixed": True}), rec("b", 0, {"mixed": 1})])
    with pytest.raises(AggregationError, match="suites"):
        aggregate_results(
            [rec("a", 0, {"ok": True}, suite="x"), rec("b", 0, {"ok": True}, suite="y")]
        )
    assert issubclass(AggregationError, ValueError)


def test_mixed_across_variants_is_error() -> None:
    with pytest.raises(AggregationError, match="'m'"):
        aggregate_results(
            [rec("a", 0, {"m": True}, variant="v1"), rec("a", 0, {"m": 0}, variant="v2")]
        )


def test_bool_never_numeric() -> None:
    agg = aggregate_results([rec("a", 0, {"ok": True}), rec("a", 1, {"ok": False})])
    c = case_of(agg, "a", "ok")
    assert c.kind == "boolean" and c.mean is None and c.pass_count == 1


def test_determinism_and_order() -> None:
    records = [
        rec(
            case,
            trial,
            {"ok": (trial + len(case)) % 2 == 0, "lat": float(trial)},
            variant=v,
            run_id=f"r-{v}",
        )
        for v in ("zeta", "alpha")
        for case in ("c2", "c1", "c3")
        for trial in range(3)
    ]
    base = aggregate_results(records)
    shuffled = list(records)
    random.Random(0).shuffle(shuffled)
    assert aggregate_results(shuffled).model_dump_json() == base.model_dump_json()
    assert [v.variant for v in base.variants] == ["alpha", "zeta"]
    first = base.variants[0]
    assert [m.metric for m in first.metrics] == ["lat", "ok"]
    assert [(c.case_id, c.metric) for c in first.cases] == sorted(
        (c.case_id, c.metric) for c in first.cases
    )
    assert first.run_ids == ["r-alpha"] and first.n_cases == 3 and first.n_records == 9


def test_duplicate_trials_do_not_crash() -> None:
    c = case_of(
        aggregate_results([rec("a", 0, {"ok": True}), rec("a", 0, {"ok": True})]), "a", "ok"
    )
    assert c.n_trials == 2


def test_signed_zero_does_not_make_output_order_dependent() -> None:
    # -0.0 == 0.0, so a stable sort would keep whichever came first; both fold to 0.0.
    records = [rec("a", 0, {"x": -0.0}), rec("a", 1, {"x": 0.0}), rec("a", 2, {"x": 0.0})]
    forward = aggregate_results(records).model_dump_json()
    backward = aggregate_results(list(reversed(records))).model_dump_json()
    assert forward == backward
    assert case_of(aggregate_results(records), "a", "x").median == 0.0
    assert '"median":-0.0' not in forward


def test_order_independent_result_near_float_limits() -> None:
    # fsum can overflow on intermediate sums depending on order; values are sorted first,
    # so every order gives the same mean: (1e308 + 1e308 - 1e308) / 3 = 1e308 / 3.
    values = [1e308, 1e308, -1e308]
    outputs = {
        aggregate_results([rec("a", i, {"x": v}) for i, v in enumerate(order)]).model_dump_json()
        for order in ([1e308, 1e308, -1e308], [1e308, -1e308, 1e308], [-1e308, 1e308, 1e308])
    }
    assert len(outputs) == 1
    agg = aggregate_results([rec("a", i, {"x": v}) for i, v in enumerate(values)])
    assert case_of(agg, "a", "x").mean == pytest.approx(1e308 / 3)


def test_numbers_too_large_to_summarise_raise() -> None:
    # An int beyond float range, and a median of two huge middle values that overflows.
    with pytest.raises(AggregationError, match="too large for a float"):
        aggregate_results([rec("a", 0, {"x": 10**400})])
    huge = [-1.7e308, 0.9e308, 0.9e308, 0.9e308]
    with pytest.raises(AggregationError, match="metric 'x'"):
        aggregate_results([rec("a", i, {"x": v}) for i, v in enumerate(huge)])


def test_mixed_type_error_message_is_stable() -> None:
    records = [
        rec("b", 0, {"x": True}),
        rec("a", 0, {"x": 1}),
        rec("a", 1, {"x": False}),
        rec("c", 0, {"x": 2.0}),
    ]
    messages = set()
    for seed in range(5):
        shuffled = records[:]
        random.Random(seed).shuffle(shuffled)
        with pytest.raises(AggregationError) as info:
            aggregate_results(shuffled)
        messages.add(str(info.value))
    assert len(messages) == 1
    (message,) = messages
    assert "case_id='a', trial=1" in message
    assert "case_id='a', trial=0" in message
