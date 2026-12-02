"""Paired Student-t interval for the mean of per-case differences."""

from collections.abc import Sequence

import numpy as np
from scipy.stats import ttest_1samp

from evalgate.stats.intervals import Interval, check_confidence


def paired_t_interval(
    baseline: Sequence[float], candidate: Sequence[float], *, confidence: float
) -> Interval:
    """Two-sided t-interval (n - 1 degrees of freedom) for mean(candidate - baseline)."""
    if len(baseline) == 0 or len(candidate) == 0:
        raise ValueError("baseline and candidate must not be empty")
    if len(baseline) != len(candidate):
        raise ValueError(
            f"baseline and candidate must have equal length, got {len(baseline)} and "
            f"{len(candidate)}"
        )
    if len(baseline) < 2:
        # One case can't show variation: a zero-width interval would look certain.
        raise ValueError(f"need at least 2 cases for a t-interval, got {len(baseline)}")
    check_confidence(confidence)
    b = np.asarray(baseline, dtype=np.float64)
    c = np.asarray(candidate, dtype=np.float64)
    if not (np.all(np.isfinite(b)) and np.all(np.isfinite(c))):
        raise ValueError("values must be finite")
    diff = c - b
    if np.all(diff == diff[0]):
        # Zero spread: SciPy would divide by zero. The interval has no width.
        d = float(diff[0])
        return Interval(estimate=d, low=d, high=d)
    if float(np.ptp(diff)) <= 1e-12 * max(1.0, float(np.max(np.abs(diff)))):
        # Spread at float-rounding level only (e.g. 0.95 - 1.0 vs 0.90 - 0.95): SciPy warns
        # about catastrophic cancellation. Treat it as zero spread.
        mean = float(np.mean(diff))
        return Interval(estimate=mean, low=mean, high=mean)
    ci = ttest_1samp(diff, 0.0).confidence_interval(confidence_level=confidence)
    return Interval(estimate=float(np.mean(diff)), low=float(ci.low), high=float(ci.high))


def paired_log_ratio_t_interval(
    baseline: Sequence[float], candidate: Sequence[float], *, confidence: float
) -> Interval:
    """Two-sided t-interval for the geometric mean of the per-case ratios candidate / baseline.

    A paired t-interval on log(candidate_i) - log(baseline_i), exponentiated. The estimate is
    the geometric mean of candidate_i / baseline_i: the change in the typical case, not the
    ratio of the two totals. Every value must be finite and strictly positive.
    """
    if len(baseline) != len(candidate):
        raise ValueError(
            f"baseline and candidate must have equal length, got {len(baseline)} and "
            f"{len(candidate)}"
        )
    b = np.asarray(baseline, dtype=np.float64)
    c = np.asarray(candidate, dtype=np.float64)
    if not (np.all(np.isfinite(b)) and np.all(np.isfinite(c))):
        raise ValueError("values must be finite")
    if np.any(b <= 0) or np.any(c <= 0):
        raise ValueError("values must be strictly positive for a log ratio")
    iv = paired_t_interval(np.log(b).tolist(), np.log(c).tolist(), confidence=confidence)
    with np.errstate(over="ignore", under="ignore"):
        out = np.exp([iv.estimate, iv.low, iv.high])
    if not np.all(np.isfinite(out)) or out[1] <= 0:
        raise ValueError("geometric mean ratio is outside the floating-point range")
    return Interval(estimate=float(out[0]), low=float(out[1]), high=float(out[2]))
