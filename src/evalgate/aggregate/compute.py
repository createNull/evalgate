"""Deterministic per-case, per-metric and per-variant summaries of result records."""

import math
from collections import defaultdict
from collections.abc import Sequence
from statistics import fmean, median

from evalgate.aggregate.model import (
    Aggregation,
    CaseMetricSummary,
    MetricKind,
    MetricSummary,
    Stability,
    VariantSummary,
)
from evalgate.contract import ResultRecord

Value = bool | int | float


class AggregationError(ValueError):
    """The records cannot be aggregated (empty, mixed metric types, mixed suites, or
    numbers too large for a float)."""


def _floats(values: Sequence[float], label: str) -> list[float]:
    """Sorted floats with -0.0 folded into 0.0, so no result depends on input order."""
    try:
        return sorted(float(v) + 0.0 for v in values)
    except OverflowError as exc:
        raise AggregationError(f"{label}: a value is too large for a float") from exc


def _finite(result: float, label: str) -> float:
    # A non-finite result would be written to JSON as null, i.e. "no data".
    if not math.isfinite(result):
        raise AggregationError(f"{label}: values too large to summarise")
    return result + 0.0


def _mean(values: Sequence[float], label: str) -> float | None:
    if not values:
        return None
    try:
        return _finite(fmean(_floats(values, label)), label)
    except OverflowError as exc:
        raise AggregationError(f"{label}: values too large to summarise") from exc


def _median(values: Sequence[float], label: str) -> float | None:
    return _finite(median(_floats(values, label)), label) if values else None


def _metric_kinds(records: Sequence[ResultRecord]) -> dict[str, MetricKind]:
    """Kind per metric over the whole input; a bool/number mix is an error."""
    example: dict[str, dict[str, ResultRecord]] = defaultdict(dict)
    for rec in records:
        for name, value in rec.metrics.items():
            if value is None:
                continue
            # Keep the smallest (variant, case_id, trial) so the error message is stable.
            kind = "boolean" if isinstance(value, bool) else "numeric"
            current = example[name].get(kind)
            if current is None or _key(rec) < _key(current):
                example[name][kind] = rec
    kinds: dict[str, MetricKind] = {}
    for rec in records:
        for name in rec.metrics:
            kinds.setdefault(name, "empty")
    for name, found in example.items():
        if len(found) == 2:
            raise AggregationError(
                f"metric {name!r} mixes booleans and numbers: boolean in "
                f"{_where(found['boolean'])}, number in {_where(found['numeric'])}"
            )
        kinds[name] = "boolean" if "boolean" in found else "numeric"
    return dict(sorted(kinds.items()))


def _key(rec: ResultRecord) -> tuple[str, str, int]:
    return (rec.variant, rec.case_id, rec.trial)


def _where(rec: ResultRecord) -> str:
    return f"(variant={rec.variant!r}, case_id={rec.case_id!r}, trial={rec.trial})"


def _stability(kind: MetricKind, values: Sequence[Value]) -> Stability | None:
    if kind != "boolean" or len(values) < 2:
        return None
    passes = sum(1 for v in values if v)
    if passes == len(values):
        return "stable_pass"
    return "stable_fail" if passes == 0 else "flaky"


def _case_summary(
    variant: str, case_id: str, metric: str, kind: MetricKind, recs: Sequence[ResultRecord]
) -> CaseMetricSummary:
    present = [r.metrics[metric] for r in recs if metric in r.metrics]
    values = [v for v in present if v is not None]
    is_bool = kind == "boolean"
    is_num = kind == "numeric"
    label = f"variant {variant!r}, case {case_id!r}, metric {metric!r}"
    pass_count = sum(1 for v in values if v) if is_bool else None
    return CaseMetricSummary(
        case_id=case_id,
        metric=metric,
        kind=kind,
        n_trials=len(recs),
        n_values=len(values),
        n_null=len(present) - len(values),
        n_missing=len(recs) - len(present),
        pass_count=pass_count,
        pass_rate=pass_count / len(values) if pass_count is not None and values else None,
        mean=_mean(values, label) if is_num else None,
        median=_median(values, label) if is_num else None,
        stability=_stability(kind, values),
    )


def _metric_summary(
    variant: str,
    metric: str,
    kind: MetricKind,
    cases: Sequence[CaseMetricSummary],
    values: Sequence[Value],
) -> MetricSummary:
    counted = [c for c in cases if c.n_values >= 1]
    is_bool = kind == "boolean"
    is_num = kind == "numeric"
    label = f"variant {variant!r}, metric {metric!r}"
    pass_count = sum(c.pass_count or 0 for c in cases) if is_bool else None
    stab = [c.stability for c in cases]
    return MetricSummary(
        metric=metric,
        kind=kind,
        n_cases=len(counted),
        n_values=sum(c.n_values for c in cases),
        n_null=sum(c.n_null for c in cases),
        n_missing=sum(c.n_missing for c in cases),
        pass_count=pass_count,
        pass_rate=pass_count / len(values) if pass_count is not None and values else None,
        case_pass_rate=_mean([c.pass_rate for c in counted if c.pass_rate is not None], label)
        if is_bool
        else None,
        n_stable_pass=stab.count("stable_pass") if is_bool else None,
        n_stable_fail=stab.count("stable_fail") if is_bool else None,
        n_flaky=stab.count("flaky") if is_bool else None,
        n_unclassified=sum(1 for c in counted if c.n_values == 1) if is_bool else None,
        mean=_mean(values, label) if is_num else None,
        median=_median(values, label) if is_num else None,
        case_mean=_mean([c.mean for c in counted if c.mean is not None], label) if is_num else None,
    )


def _variant_summary(
    variant: str, recs: Sequence[ResultRecord], kinds: dict[str, MetricKind]
) -> VariantSummary:
    suites = sorted({r.suite for r in recs})
    if len(suites) > 1:
        raise AggregationError(f"variant {variant!r} has records from several suites: {suites}")
    by_case: dict[str, list[ResultRecord]] = defaultdict(list)
    for rec in recs:
        by_case[rec.case_id].append(rec)
    cases: list[CaseMetricSummary] = []
    metrics: list[MetricSummary] = []
    for metric, kind in kinds.items():
        metric_cases = [
            _case_summary(variant, cid, metric, kind, by_case[cid]) for cid in sorted(by_case)
        ]
        cases.extend(metric_cases)
        values = [v for r in recs if (v := r.metrics.get(metric)) is not None]
        metrics.append(_metric_summary(variant, metric, kind, metric_cases, values))
    cases.sort(key=lambda c: (c.case_id, c.metric))
    return VariantSummary(
        variant=variant,
        suite=suites[0],
        run_ids=sorted({r.run_id for r in recs}),
        n_cases=len(by_case),
        n_records=len(recs),
        metrics=metrics,
        cases=cases,
    )


def aggregate_results(records: Sequence[ResultRecord]) -> Aggregation:
    """Summarize records per variant, case and metric; independent of input order."""
    if not records:
        raise AggregationError("no records to aggregate")
    kinds = _metric_kinds(records)
    by_variant: dict[str, list[ResultRecord]] = defaultdict(list)
    for rec in records:
        by_variant[rec.variant].append(rec)
    return Aggregation(
        variants=[_variant_summary(v, by_variant[v], kinds) for v in sorted(by_variant)]
    )
