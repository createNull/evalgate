"""The verdict engine: compare a candidate run to a baseline under a policy.

Per metric the cases are paired (same case in both runs, at least one value each). Negative
always means worse. Proportion metrics use a paired t-interval of the difference of pass
rates; continuous metrics use a bootstrap interval of the ratio of means; hard metrics count
violations. Alpha is split across the statistical metrics (Bonferroni), and PASS means
non-inferiority was shown (ADR-0001).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from evalgate.aggregate import CaseMetricSummary, MetricSummary, VariantSummary
from evalgate.gate.policy import (
    ContinuousMetric,
    Direction,
    HardMetric,
    InfoMetric,
    Policy,
    ProportionMetric,
)
from evalgate.stats import (
    Interval,
    paired_bootstrap_ratio_of_means,
    paired_t_interval,
)

Verdict = Literal["PASS", "FAIL", "INCONCLUSIVE"]
MetricKindName = Literal["proportion", "continuous", "hard", "info"]

# Values this close to a threshold count as equal, so float rounding (0.95 - 1.0 is
# -0.050000000000000044) can't turn an exact tie at -min_effect into a FAIL.
_EPS = 1e-9


def _below(a: float, b: float) -> bool:
    return a < b - _EPS


def _above(a: float, b: float) -> bool:
    return a > b + _EPS


class GateInputError(ValueError):
    """The two runs cannot be compared under this policy."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class MetricVerdict(_Frozen):
    metric: str
    kind: MetricKindName
    direction: Direction | None
    verdict: Verdict | None
    reason: str
    n_paired: int
    n_dropped: int
    n_unmatched: int
    baseline_value: float | None
    candidate_value: float | None
    estimate: float | None
    low: float | None
    high: float | None
    threshold: float | None
    violations: int | None
    violating_cases: list[str]


class GateResult(_Frozen):
    verdict: Verdict
    blocking: bool
    on_inconclusive: Literal["warn", "fail"]
    alpha: float
    n_statistical_metrics: int
    # Each interval bound is a one-sided bound at bound_confidence = 1 - alpha/k; the
    # interval as a whole is two-sided at interval_confidence = 1 - 2*alpha/k.
    bound_confidence: float | None
    interval_confidence: float | None
    bootstrap_resamples: int
    seed: int
    suite: str
    baseline_variant: str
    candidate_variant: str
    primary_metric: str
    metrics: list[MetricVerdict]


_ACCEPTED_AGGREGATION_KINDS: dict[str, set[str]] = {
    "proportion": {"boolean", "empty"},
    "hard": {"boolean", "empty"},
    "continuous": {"numeric", "empty"},
}


def _find_metric(variant: VariantSummary, name: str) -> MetricSummary:
    for m in variant.metrics:
        if m.metric == name:
            return m
    raise GateInputError(f"metric {name!r} is missing from variant {variant.variant!r}")


def _case_value(case: CaseMetricSummary) -> float | None:
    return case.pass_rate if case.kind == "boolean" else case.mean


def _metric_cases(variant: VariantSummary, name: str) -> list[CaseMetricSummary]:
    return [c for c in variant.cases if c.metric == name]


def _values(variant: VariantSummary, name: str) -> dict[str, float]:
    """Per-case value for cases with at least one non-null value."""
    out: dict[str, float] = {}
    for c in _metric_cases(variant, name):
        value = _case_value(c)
        if c.n_values >= 1 and value is not None:
            out[c.case_id] = value
    return out


def _preview(case_ids: list[str], limit: int = 10) -> str:
    shown = ", ".join(case_ids[:limit])
    more = f", … (+{len(case_ids) - limit})" if len(case_ids) > limit else ""
    return f"[{shown}{more}]"


def _check_inputs(policy: Policy, baseline: VariantSummary, candidate: VariantSummary) -> None:
    if baseline.suite != candidate.suite:
        raise GateInputError(
            f"suite mismatch: baseline is {baseline.suite!r}, candidate is {candidate.suite!r}"
        )
    # A partial run (cases missing from one side) must not be gated as if it were complete.
    base_cases = {c.case_id for c in baseline.cases}
    cand_cases = {c.case_id for c in candidate.cases}
    if base_cases != cand_cases:
        only_base = sorted(base_cases - cand_cases)
        only_cand = sorted(cand_cases - base_cases)
        raise GateInputError(
            "the runs have different cases: "
            f"{len(only_base)} only in baseline {_preview(only_base)}, "
            f"{len(only_cand)} only in candidate {_preview(only_cand)}"
        )
    for variant in (baseline, candidate):
        short = sorted({c.case_id for c in variant.cases if c.n_trials < policy.min_trials})
        if short:
            raise GateInputError(
                f"variant {variant.variant!r} has {len(short)} case(s) with fewer than "
                f"{policy.min_trials} trials: {', '.join(short)}"
            )
    for name, rule in policy.metrics.items():
        for variant in (baseline, candidate):
            summary = _find_metric(variant, name)
            accepted = _ACCEPTED_AGGREGATION_KINDS.get(rule.kind)
            if accepted is not None and summary.kind not in accepted:
                raise GateInputError(
                    f"metric {name!r} is {rule.kind} in the policy but its values in variant "
                    f"{variant.variant!r} are {summary.kind}"
                )
            if rule.kind == "continuous":
                negative = sorted(
                    c.case_id for c in _metric_cases(variant, name) if (c.mean or 0.0) < 0
                )
                if negative:
                    raise GateInputError(
                        f"metric {name!r} has negative values in variant {variant.variant!r} "
                        f"(cases: {', '.join(negative)}); continuous metrics must be non-negative"
                    )


class _Pairing(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_ids: list[str]
    baseline: list[float]
    candidate: list[float]
    n_dropped: int
    n_unmatched: int


def _pair(baseline: VariantSummary, candidate: VariantSummary, name: str) -> _Pairing:
    b = _values(baseline, name)
    c = _values(candidate, name)
    paired = sorted(b.keys() & c.keys())
    all_cases = {x.case_id for x in baseline.cases} | {x.case_id for x in candidate.cases}
    return _Pairing(
        case_ids=paired,
        baseline=[b[i] for i in paired],
        candidate=[c[i] for i in paired],
        n_dropped=len(all_cases) - len(paired),
        # Values in one run but not the other (e.g. every candidate trial of a case errored).
        n_unmatched=len(b.keys() ^ c.keys()),
    )


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _verdict(
    name: str,
    kind: MetricKindName,
    direction: Direction | None,
    verdict: Verdict | None,
    reason: str,
    pairing: _Pairing,
    *,
    interval: Interval | None = None,
    threshold: float | None = None,
    violations: int | None = None,
    violating_cases: list[str] | None = None,
    show_values: bool = True,
) -> MetricVerdict:
    return MetricVerdict(
        metric=name,
        kind=kind,
        direction=direction,
        verdict=verdict,
        reason=reason,
        n_paired=len(pairing.case_ids),
        n_dropped=pairing.n_dropped,
        n_unmatched=pairing.n_unmatched,
        baseline_value=_mean(pairing.baseline) if show_values else None,
        candidate_value=_mean(pairing.candidate) if show_values else None,
        estimate=interval.estimate if interval else None,
        low=interval.low if interval else None,
        high=interval.high if interval else None,
        threshold=threshold,
        violations=violations,
        violating_cases=violating_cases or [],
    )


def _unmatched_reason(pairing: _Pairing) -> str:
    return f"{pairing.n_unmatched} case(s) have values in only one run"


def _too_few_cases(pairing: _Pairing, min_cases: int) -> str | None:
    """Reason to stay INCONCLUSIVE when there are too few paired cases (ADR-0001 §5)."""
    n = len(pairing.case_ids)
    return f"fewer than {min_cases} paired cases ({n})" if n < min_cases else None


def _proportion(
    name: str,
    rule: ProportionMetric,
    pairing: _Pairing,
    policy: Policy,
    interval_confidence: float,
) -> MetricVerdict:
    m = rule.min_effect

    def make(verdict: Verdict, reason: str, interval: Interval | None = None) -> MetricVerdict:
        return _verdict(
            name,
            "proportion",
            rule.direction,
            verdict,
            reason,
            pairing,
            interval=interval,
            threshold=-m,
        )

    if pairing.n_unmatched:
        return make("INCONCLUSIVE", _unmatched_reason(pairing))
    if too_few := _too_few_cases(pairing, policy.min_cases):
        return make("INCONCLUSIVE", too_few)
    first, second = (
        (pairing.baseline, pairing.candidate)
        if rule.direction == "higher"
        else (pairing.candidate, pairing.baseline)
    )
    iv = paired_t_interval(first, second, confidence=interval_confidence)
    summary = f"delta {iv.estimate:+.4f}, interval [{iv.low:+.4f}, {iv.high:+.4f}]"
    if _below(iv.high, 0) and _below(iv.estimate, -m):
        return make("FAIL", f"{summary}: worse than -{m} and excludes 0", iv)
    if _above(iv.low, -m):
        return make("PASS", f"{summary}: lower bound above -{m}", iv)
    return make(
        "INCONCLUSIVE", f"{summary}: neither a regression beyond -{m} nor non-inferiority shown", iv
    )


def _continuous(
    name: str,
    rule: ContinuousMetric,
    pairing: _Pairing,
    policy: Policy,
    interval_confidence: float,
) -> MetricVerdict:
    t = rule.max_regression_pct / 100
    threshold = 1 + t if rule.direction == "lower" else 1 - t

    def make(verdict: Verdict, reason: str, interval: Interval | None = None) -> MetricVerdict:
        return _verdict(
            name,
            "continuous",
            rule.direction,
            verdict,
            reason,
            pairing,
            interval=interval,
            threshold=threshold,
        )

    if pairing.n_unmatched:
        return make("INCONCLUSIVE", _unmatched_reason(pairing))
    if too_few := _too_few_cases(pairing, policy.min_cases):
        return make("INCONCLUSIVE", too_few)
    if sum(pairing.baseline) == 0:
        return make("INCONCLUSIVE", "baseline mean is 0 over paired cases; ratio undefined")
    try:
        iv = paired_bootstrap_ratio_of_means(
            pairing.baseline,
            pairing.candidate,
            confidence=interval_confidence,
            n_resamples=policy.bootstrap_resamples,
            seed=policy.seed,
        )
    except ValueError as exc:
        return make("INCONCLUSIVE", str(exc))
    summary = f"ratio {iv.estimate:.4f}, interval [{iv.low:.4f}, {iv.high:.4f}]"
    if rule.direction == "lower":
        fail = _above(iv.low, 1) and _above(iv.estimate, threshold)
        passed = _below(iv.high, threshold)
    else:
        fail = _below(iv.high, 1) and _below(iv.estimate, threshold)
        passed = _above(iv.low, threshold)
    if fail:
        return make("FAIL", f"{summary}: beyond {threshold:.4f} and excludes 1", iv)
    if passed:
        bound = "upper" if rule.direction == "lower" else "lower"
        return make("PASS", f"{summary}: {bound} bound within {threshold:.4f}", iv)
    return make(
        "INCONCLUSIVE",
        f"{summary}: neither a regression beyond {threshold:.4f} nor non-inferiority shown",
        iv,
    )


def _hard(
    name: str, rule: HardMetric, candidate: VariantSummary, pairing: _Pairing
) -> MetricVerdict:
    cases = _metric_cases(candidate, name)
    n_values = sum(c.n_values for c in cases)
    per_case = {
        c.case_id: (c.pass_count or 0) if rule.fail_if else c.n_values - (c.pass_count or 0)
        for c in cases
    }
    violating = sorted(i for i, n in per_case.items() if n > 0)
    violations = sum(per_case.values())

    def make(verdict: Verdict, reason: str) -> MetricVerdict:
        return _verdict(
            name,
            "hard",
            None,
            verdict,
            reason,
            pairing,
            violations=violations,
            violating_cases=violating,
            show_values=False,
        )

    if n_values == 0:
        return make("INCONCLUSIVE", "no values to check")
    if violations > 0:
        return make(
            "FAIL",
            f"{violations} violating trial(s) in {len(violating)} case(s) of {n_values} trials",
        )
    return make("PASS", f"0 violations in {n_values} trials")


def _required(interval_confidence: float | None) -> float:
    if interval_confidence is None:  # unreachable: k >= 1 whenever a statistical metric exists
        raise AssertionError("statistical metric without an interval confidence")
    return interval_confidence


def _evaluate_metric(
    name: str,
    rule: ProportionMetric | ContinuousMetric | HardMetric | InfoMetric,
    policy: Policy,
    baseline: VariantSummary,
    candidate: VariantSummary,
    interval_confidence: float | None,
) -> MetricVerdict:
    pairing = _pair(baseline, candidate, name)
    if isinstance(rule, ProportionMetric):
        return _proportion(name, rule, pairing, policy, _required(interval_confidence))
    if isinstance(rule, ContinuousMetric):
        return _continuous(name, rule, pairing, policy, _required(interval_confidence))
    if isinstance(rule, HardMetric):
        return _hard(name, rule, candidate, pairing)
    return _verdict(name, "info", None, None, "info only", pairing)


def _overall(verdicts: list[Verdict | None]) -> Verdict:
    if "FAIL" in verdicts:
        return "FAIL"
    if "INCONCLUSIVE" in verdicts:
        return "INCONCLUSIVE"
    return "PASS"


def evaluate_gate(
    policy: Policy, baseline: VariantSummary, candidate: VariantSummary
) -> GateResult:
    """Per-metric and overall verdicts; GateInputError if the runs cannot be compared."""
    _check_inputs(policy, baseline, candidate)
    k = sum(1 for r in policy.metrics.values() if r.kind in ("proportion", "continuous"))
    # Bonferroni: each bound is one-sided at 1 - alpha/k, i.e. two-sided at 1 - 2*alpha/k.
    interval_confidence = 1 - 2 * policy.alpha / k if k else None
    results = [
        _evaluate_metric(
            name, policy.metrics[name], policy, baseline, candidate, interval_confidence
        )
        for name in sorted(policy.metrics)
    ]
    verdict = _overall([r.verdict for r in results])
    blocking = verdict == "FAIL" or (verdict == "INCONCLUSIVE" and policy.on_inconclusive == "fail")
    return GateResult(
        verdict=verdict,
        blocking=blocking,
        on_inconclusive=policy.on_inconclusive,
        alpha=policy.alpha,
        n_statistical_metrics=k,
        bound_confidence=1 - policy.alpha / k if k else None,
        interval_confidence=interval_confidence,
        bootstrap_resamples=policy.bootstrap_resamples,
        seed=policy.seed,
        suite=baseline.suite,
        baseline_variant=baseline.variant,
        candidate_variant=candidate.variant,
        primary_metric=policy.primary_metric,
        metrics=results,
    )
