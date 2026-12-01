"""Output models of the aggregation step. Frozen, rendered to JSON by the report package.

"Pass" means the boolean value was True. Whether True is good depends on the metric
(for `injection_obeyed`, True is a violation); the gate's policy decides, not this step.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

MetricKind = Literal["boolean", "numeric", "empty"]
Stability = Literal["stable_pass", "stable_fail", "flaky"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CaseMetricSummary(_Frozen):
    """One (variant, case, metric). n_trials == n_values + n_null + n_missing."""

    case_id: str
    metric: str
    kind: MetricKind
    n_trials: int
    n_values: int
    n_null: int
    n_missing: int
    pass_count: int | None
    pass_rate: float | None
    mean: float | None
    median: float | None
    stability: Stability | None


class MetricSummary(_Frozen):
    """One (variant, metric) over the variant's cases."""

    metric: str
    kind: MetricKind
    n_cases: int
    n_values: int
    n_null: int
    n_missing: int
    pass_count: int | None
    pass_rate: float | None
    case_pass_rate: float | None
    n_stable_pass: int | None
    n_stable_fail: int | None
    n_flaky: int | None
    n_unclassified: int | None
    mean: float | None
    median: float | None
    case_mean: float | None


class VariantSummary(_Frozen):
    variant: str
    suite: str
    run_ids: list[str]
    n_cases: int
    n_records: int
    metrics: list[MetricSummary]
    cases: list[CaseMetricSummary]


class Aggregation(_Frozen):
    variants: list[VariantSummary]
