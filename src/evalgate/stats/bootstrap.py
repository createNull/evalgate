"""Paired percentile bootstraps over cases (the case is the resampling unit)."""

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
from scipy.stats import bootstrap

from evalgate.stats.intervals import Interval, check_confidence

FloatArray = npt.NDArray[np.float64]


def _prepare(
    baseline: Sequence[float], candidate: Sequence[float], confidence: float, n_resamples: int
) -> tuple[FloatArray, FloatArray]:
    """Validate the shared inputs and return them as float arrays."""
    if len(baseline) == 0 or len(candidate) == 0:
        raise ValueError("baseline and candidate must not be empty")
    if len(baseline) != len(candidate):
        raise ValueError(
            f"baseline and candidate must have equal length, got {len(baseline)} and "
            f"{len(candidate)}"
        )
    if len(baseline) < 2:
        # One case can't show variation: a zero-width interval would look certain.
        raise ValueError(f"need at least 2 cases to bootstrap, got {len(baseline)}")
    check_confidence(confidence)
    if n_resamples < 1:
        raise ValueError(f"n_resamples must be at least 1, got {n_resamples}")
    b = np.asarray(baseline, dtype=np.float64)
    c = np.asarray(candidate, dtype=np.float64)
    if not (np.all(np.isfinite(b)) and np.all(np.isfinite(c))):
        raise ValueError("values must be finite")
    return b, c


def paired_bootstrap_mean_diff(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    confidence: float,
    n_resamples: int,
    seed: int,
) -> Interval:
    """Percentile bootstrap CI for mean(candidate - baseline), resampling cases."""
    b, c = _prepare(baseline, candidate, confidence, n_resamples)
    diff = c - b
    estimate = float(np.mean(diff))
    if np.all(diff == diff[0]):
        return Interval(estimate=float(diff[0]), low=float(diff[0]), high=float(diff[0]))
    res = bootstrap(
        (diff,),
        lambda x, axis: np.mean(x, axis=axis),
        vectorized=True,
        n_resamples=n_resamples,
        confidence_level=confidence,
        method="percentile",
        rng=np.random.default_rng(seed),
    )
    ci = res.confidence_interval
    return Interval(estimate=estimate, low=float(ci.low), high=float(ci.high))


def _ratio_of_means(b: FloatArray, c: FloatArray, axis: int = -1) -> FloatArray:
    with np.errstate(divide="ignore", invalid="ignore"):
        out: FloatArray = np.mean(c, axis=axis) / np.mean(b, axis=axis)
    return out


def paired_bootstrap_ratio_of_means(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    confidence: float,
    n_resamples: int,
    seed: int,
) -> Interval:
    """Percentile bootstrap CI for mean(candidate) / mean(baseline), resampling cases."""
    b, c = _prepare(baseline, candidate, confidence, n_resamples)
    if np.any(b < 0) or np.any(c < 0):
        raise ValueError("baseline and candidate values must be non-negative")
    if np.mean(b) == 0:
        raise ValueError("baseline mean must be greater than 0")
    with np.errstate(over="ignore"):  # checked just below
        estimate = float(np.mean(c) / np.mean(b))
    if not np.isfinite(estimate):
        # E.g. a baseline mean of 1e-300 against 1e10: the ratio overflows to inf.
        raise ValueError("ratio of means is not finite")
    if np.all(b == b[0]) and np.all(c == c[0]):
        return Interval(estimate=estimate, low=estimate, high=estimate)
    with np.errstate(invalid="ignore"):  # a zero-mean resample yields inf; checked below
        res = bootstrap(
            (b, c),
            _ratio_of_means,
            paired=True,
            vectorized=True,
            n_resamples=n_resamples,
            confidence_level=confidence,
            method="percentile",
            rng=np.random.default_rng(seed),
        )
    if not np.all(np.isfinite(res.bootstrap_distribution)):
        raise ValueError("a bootstrap resample had a baseline mean of 0; ratio undefined")
    ci = res.confidence_interval
    return Interval(estimate=estimate, low=float(ci.low), high=float(ci.high))
