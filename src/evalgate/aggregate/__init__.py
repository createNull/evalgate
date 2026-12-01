"""Per-case and per-metric summaries and stability. Imports only evalgate.contract."""

from evalgate.aggregate.compute import AggregationError, aggregate_results
from evalgate.aggregate.model import (
    Aggregation,
    CaseMetricSummary,
    MetricKind,
    MetricSummary,
    Stability,
    VariantSummary,
)

__all__ = [
    "Aggregation",
    "AggregationError",
    "CaseMetricSummary",
    "MetricKind",
    "MetricSummary",
    "Stability",
    "VariantSummary",
    "aggregate_results",
]
