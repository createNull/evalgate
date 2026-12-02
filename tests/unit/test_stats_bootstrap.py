"""Tests for the paired bootstraps."""

import pytest

from evalgate.stats import paired_bootstrap_mean_diff, paired_bootstrap_ratio_of_means

N = 4000


@pytest.mark.unit
def test_mean_diff_two_cases_enumerated() -> None:
    """Hand enumeration: differences [0, 1] (baseline [0, 0], candidate [0, 1]).
    Resampling 2 cases with replacement gives samples (0,0), (0,1), (1,0), (1,1) with
    means 0, 0.5, 0.5, 1, so the bootstrap mean is 0, 0.5, 1 w.p. 1/4, 1/2, 1/4.
    The 2.5% and 97.5% percentiles are therefore 0 and 1; the estimate is 0.5."""
    r = paired_bootstrap_mean_diff([0, 0], [0, 1], confidence=0.95, n_resamples=N, seed=1)
    assert r.estimate == 0.5
    assert r.low == pytest.approx(0.0)
    assert r.high == pytest.approx(1.0)


@pytest.mark.unit
def test_mean_diff_uses_candidate_minus_baseline() -> None:
    r = paired_bootstrap_mean_diff([1, 1], [0, 0], confidence=0.95, n_resamples=100, seed=1)
    assert r.estimate == -1.0


@pytest.mark.unit
def test_ratio_two_cases_enumerated() -> None:
    """Hand enumeration: baseline [1, 1], candidate [1, 3]. The baseline mean is always
    1, and the candidate mean of a resample of 2 cases is 1, 2, 3 w.p. 1/4, 1/2, 1/4
    (samples (1,1), (1,3)/(3,1), (3,3)), so the ratio is 1, 2, 3 with those
    probabilities: 95% percentile interval (1, 3), estimate 2."""
    r = paired_bootstrap_ratio_of_means([1, 1], [1, 3], confidence=0.95, n_resamples=N, seed=1)
    assert r.estimate == 2.0
    assert r.low == pytest.approx(1.0)
    assert r.high == pytest.approx(3.0)


@pytest.mark.unit
def test_ratio_keeps_pairs_together() -> None:
    """Pairs (1, 2) and (3, 6) both have ratio 2; if pairs are resampled together every
    resample has ratio exactly 2, so the interval has zero width."""
    r = paired_bootstrap_ratio_of_means([1, 3], [2, 6], confidence=0.95, n_resamples=500, seed=3)
    assert (r.low, r.estimate, r.high) == pytest.approx((2.0, 2.0, 2.0))


@pytest.mark.unit
def test_degenerate_inputs_give_zero_width() -> None:
    d = paired_bootstrap_mean_diff([1, 2, 3], [2, 3, 4], confidence=0.9, n_resamples=100, seed=1)
    assert (d.low, d.estimate, d.high) == (1.0, 1.0, 1.0)
    r = paired_bootstrap_ratio_of_means([2, 2], [3, 3], confidence=0.9, n_resamples=100, seed=1)
    assert (r.low, r.estimate, r.high) == (1.5, 1.5, 1.5)


@pytest.mark.unit
def test_same_seed_identical_and_results_are_plain_floats() -> None:
    base = [0.1, 0.5, 0.3, 0.9, 0.2, 0.4]
    cand = [0.2, 0.4, 0.6, 0.8, 0.1, 0.7]
    a = paired_bootstrap_mean_diff(base, cand, confidence=0.95, n_resamples=1000, seed=7)
    b = paired_bootstrap_mean_diff(base, cand, confidence=0.95, n_resamples=1000, seed=7)
    c = paired_bootstrap_mean_diff(base, cand, confidence=0.95, n_resamples=1000, seed=8)
    assert a == b
    assert type(a.low) is float and type(a.estimate) is float
    assert (a.low, a.high) != (c.low, c.high)
    ra = paired_bootstrap_ratio_of_means(base, cand, confidence=0.95, n_resamples=1000, seed=7)
    rb = paired_bootstrap_ratio_of_means(base, cand, confidence=0.95, n_resamples=1000, seed=7)
    assert ra == rb


@pytest.mark.unit
def test_ratio_resample_with_zero_baseline_mean_raises() -> None:
    """Baseline [0, 0, 0, 1]: about 32% of resamples (3/4)**4 have baseline mean 0,
    so with 200 resamples one is certain to occur."""
    with pytest.raises(ValueError, match="resample"):
        paired_bootstrap_ratio_of_means(
            [0, 0, 0, 1], [1, 2, 3, 4], confidence=0.95, n_resamples=200, seed=1
        )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("base", "cand", "conf", "n"),
    [
        ([], [], 0.95, 100),
        ([1.0], [1.0, 2.0], 0.95, 100),
        ([1.0, float("nan")], [1.0, 2.0], 0.95, 100),
        ([1.0, 2.0], [1.0, float("inf")], 0.95, 100),
        ([1.0, 2.0], [1.0, 2.0], 0.0, 100),
        ([1.0, 2.0], [1.0, 2.0], 1.0, 100),
        ([1.0, 2.0], [1.0, 2.0], 0.95, 0),
    ],
)
def test_shared_validation(base: list[float], cand: list[float], conf: float, n: int) -> None:
    with pytest.raises(ValueError):
        paired_bootstrap_mean_diff(base, cand, confidence=conf, n_resamples=n, seed=1)
    with pytest.raises(ValueError):
        paired_bootstrap_ratio_of_means(base, cand, confidence=conf, n_resamples=n, seed=1)


@pytest.mark.unit
def test_single_case_is_rejected() -> None:
    # One case would give a zero-width interval that looks certain; require two.
    with pytest.raises(ValueError, match="at least 2 cases"):
        paired_bootstrap_mean_diff([0.5], [0.0], confidence=0.95, n_resamples=10, seed=1)
    with pytest.raises(ValueError, match="at least 2 cases"):
        paired_bootstrap_ratio_of_means([1.0], [2.0], confidence=0.95, n_resamples=10, seed=1)


@pytest.mark.unit
def test_ratio_baseline_validation() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        paired_bootstrap_ratio_of_means(
            [-1.0, 2.0], [1.0, 1.0], confidence=0.95, n_resamples=10, seed=1
        )
    with pytest.raises(ValueError, match="non-negative"):
        paired_bootstrap_ratio_of_means(
            [1.0, 2.0], [1.0, -1.0], confidence=0.95, n_resamples=10, seed=1
        )
    with pytest.raises(ValueError, match="mean"):
        paired_bootstrap_ratio_of_means(
            [0.0, 0.0], [1.0, 1.0], confidence=0.95, n_resamples=10, seed=1
        )


@pytest.mark.unit
def test_ratio_that_overflows_is_rejected() -> None:
    """mean([1e10, 1e10]) / mean([1e-300, 1e-300]) = 1e310, beyond float range (inf)."""
    with pytest.raises(ValueError, match="not finite"):
        paired_bootstrap_ratio_of_means(
            [1e-300, 1e-300], [1e10, 1e10], confidence=0.95, n_resamples=10, seed=1
        )
