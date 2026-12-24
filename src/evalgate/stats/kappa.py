"""Cohen's kappa between two raters, and a percentile bootstrap over the rated items."""

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
from scipy.stats import bootstrap

from evalgate.stats.intervals import Interval, check_confidence

IntArray = npt.NDArray[np.int64]


def _prepare(a: Sequence[int], b: Sequence[int]) -> tuple[IntArray, IntArray]:
    """Validate the two raters' category numbers and return them as arrays."""
    if len(a) == 0 or len(b) == 0:
        raise ValueError("a and b must not be empty")
    if len(a) != len(b):
        raise ValueError(f"a and b must have equal length, got {len(a)} and {len(b)}")
    return np.asarray(a, dtype=np.int64), np.asarray(b, dtype=np.int64)


def _kappa(a: IntArray, b: IntArray) -> float | None:
    # Undefined (0/0) exactly when both raters use one and the same category: agreement by
    # chance is then already 100%. Checked here so that scikit-learn doesn't warn.
    if np.all(a == a[0]) and np.all(b == a[0]):
        return None
    # Imported here: it takes a noticeable time, and most commands never need it.
    from sklearn.metrics import cohen_kappa_score

    # Rounded, and + 0.0 turns -0.0 into 0.0: an exact 0 can come out as -2e-16.
    return round(float(cohen_kappa_score(a, b)), 12) + 0.0


def cohen_kappa(a: Sequence[int], b: Sequence[int]) -> float | None:
    """Unweighted Cohen's kappa (scikit-learn) of two raters' categories of the same items.

    None when kappa is undefined: both raters use one and the same category.
    """
    return _kappa(*_prepare(a, b))


def cohen_kappa_interval(
    a: Sequence[int], b: Sequence[int], *, confidence: float, n_resamples: int, seed: int
) -> Interval | None:
    """Percentile bootstrap CI for Cohen's kappa, resampling the rated items.

    None when kappa is undefined. A resample in which kappa is undefined counts as 0: it
    shows no agreement beyond chance.
    """
    x, y = _prepare(a, b)
    if len(x) < 2:
        raise ValueError(f"need at least 2 items to bootstrap, got {len(x)}")
    check_confidence(confidence)
    if n_resamples < 1:
        raise ValueError(f"n_resamples must be at least 1, got {n_resamples}")
    estimate = _kappa(x, y)
    if estimate is None:
        return None

    def statistic(first: IntArray, second: IntArray) -> float:
        value = _kappa(first, second)
        return 0.0 if value is None else value

    res = bootstrap(
        (x, y),
        statistic,
        paired=True,
        vectorized=False,
        n_resamples=n_resamples,
        confidence_level=confidence,
        method="percentile",
        rng=np.random.default_rng(seed),
    )
    ci = res.confidence_interval
    return Interval(estimate=estimate, low=float(ci.low), high=float(ci.high))
