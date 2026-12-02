"""Property tests for the stats module (derandomized so CI is deterministic)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evalgate.stats import (
    mcnemar_exact,
    paired_bootstrap_mean_diff,
    paired_log_ratio_t_interval,
    paired_t_interval,
    wilson_interval,
)

PROFILE = settings(derandomize=True, max_examples=40, deadline=None)
BOOT = settings(derandomize=True, max_examples=15, deadline=None)

trials_st = st.integers(min_value=1, max_value=500)
conf_st = st.floats(min_value=0.5, max_value=0.999)


@st.composite
def counts(draw: st.DrawFn) -> tuple[int, int]:
    n = draw(trials_st)
    return draw(st.integers(min_value=0, max_value=n)), n


@pytest.mark.unit
@PROFILE
@given(kn=counts(), conf=conf_st)
def test_wilson_bounds(kn: tuple[int, int], conf: float) -> None:
    k, n = kn
    r = wilson_interval(k, n, confidence=conf)
    assert 0.0 <= r.low <= r.estimate + 1e-12
    assert r.estimate - 1e-12 <= r.high <= 1.0


@pytest.mark.unit
@PROFILE
@given(kn=counts(), c1=conf_st, c2=conf_st)
def test_wilson_wider_at_higher_confidence(kn: tuple[int, int], c1: float, c2: float) -> None:
    k, n = kn
    lo_c, hi_c = sorted((c1, c2))
    a = wilson_interval(k, n, confidence=lo_c)
    b = wilson_interval(k, n, confidence=hi_c)
    assert (b.high - b.low) >= (a.high - a.low) - 1e-12


@pytest.mark.unit
@PROFILE
@given(kn=counts(), conf=conf_st)
def test_wilson_narrows_with_more_trials(kn: tuple[int, int], conf: float) -> None:
    k, n = kn
    small = wilson_interval(k, n, confidence=conf)
    big = wilson_interval(10 * k, 10 * n, confidence=conf)
    assert (big.high - big.low) <= (small.high - small.low) + 1e-12


diffs_st = st.lists(st.integers(min_value=-5, max_value=5), min_size=2, max_size=12)


@pytest.mark.unit
@BOOT
@given(d=diffs_st, seed=st.integers(min_value=0, max_value=10_000))
def test_bootstrap_mean_diff_within_range(d: list[int], seed: int) -> None:
    zeros = [0.0] * len(d)
    vals = [float(x) for x in d]
    r = paired_bootstrap_mean_diff(zeros, vals, confidence=0.95, n_resamples=500, seed=seed)
    assert r.low <= r.high
    assert min(vals) - 1e-9 <= r.low
    assert r.high <= max(vals) + 1e-9


@pytest.mark.unit
@BOOT
@given(d=diffs_st, seed=st.integers(min_value=0, max_value=10_000))
def test_bootstrap_mean_diff_narrows_with_repeated_data(d: list[int], seed: int) -> None:
    """Repeating each case 4 times quarters the variance of the resampled mean, so the
    width should roughly halve (ratio 0.5). The 0.8 bound leaves room for Monte Carlo
    noise at 2000 resamples (worst ratio seen over 1485 random draws: 0.75) but fails an
    implementation that doesn't narrow."""
    zeros = [0.0] * len(d)
    vals = [float(x) for x in d]
    small = paired_bootstrap_mean_diff(zeros, vals, confidence=0.95, n_resamples=2000, seed=seed)
    big = paired_bootstrap_mean_diff(
        zeros * 4, vals * 4, confidence=0.95, n_resamples=2000, seed=seed
    )
    assert (big.high - big.low) <= 0.8 * (small.high - small.low) + 1e-9


# Differences that are not all equal (the zero-width case has its own test).
spread_st = diffs_st.filter(lambda d: len(set(d)) > 1)


@pytest.mark.unit
@PROFILE
@given(d=spread_st, conf=conf_st)
def test_t_interval_contains_and_centres_on_estimate(d: list[int], conf: float) -> None:
    vals = [float(x) for x in d]
    r = paired_t_interval([0.0] * len(d), vals, confidence=conf)
    assert r.low <= r.estimate <= r.high
    assert (r.high - r.estimate) == pytest.approx(r.estimate - r.low, abs=1e-9)


@pytest.mark.unit
@PROFILE
@given(d=spread_st)
def test_t_interval_narrows_with_repeated_data(d: list[int]) -> None:
    """Repeating each case 4 times keeps the sd (about) the same, halves the standard error
    and shrinks the t quantile too, so the width ratio is below 0.5; 0.6 is the bound."""
    vals = [float(x) for x in d]
    small = paired_t_interval([0.0] * len(d), vals, confidence=0.95)
    big = paired_t_interval([0.0] * (4 * len(d)), vals * 4, confidence=0.95)
    assert (big.high - big.low) <= 0.6 * (small.high - small.low) + 1e-9


@pytest.mark.unit
@PROFILE
@given(d=spread_st, c1=conf_st, c2=conf_st)
def test_t_interval_wider_at_higher_confidence(d: list[int], c1: float, c2: float) -> None:
    vals = [float(x) for x in d]
    lo_c, hi_c = sorted((c1, c2))
    a = paired_t_interval([0.0] * len(d), vals, confidence=lo_c)
    b = paired_t_interval([0.0] * len(d), vals, confidence=hi_c)
    assert (b.high - b.low) >= (a.high - a.low) - 1e-9


bools_st = st.lists(st.tuples(st.booleans(), st.booleans()), min_size=1, max_size=60)


@pytest.mark.unit
@PROFILE
@given(pairs=bools_st)
def test_mcnemar_p_in_unit_interval_and_symmetric(pairs: list[tuple[bool, bool]]) -> None:
    base = [p[0] for p in pairs]
    cand = [p[1] for p in pairs]
    a = mcnemar_exact(base, cand)
    b = mcnemar_exact(cand, base)
    assert 0.0 <= a.p_value <= 1.0
    assert a.p_value == pytest.approx(b.p_value)
    assert (a.baseline_only, a.candidate_only) == (b.candidate_only, b.baseline_only)


positive_pairs_st = st.lists(
    st.tuples(st.floats(0.01, 1000.0), st.floats(0.01, 1000.0)), min_size=2, max_size=40
)


@pytest.mark.unit
@PROFILE
@given(pairs=positive_pairs_st, conf=conf_st)
def test_log_ratio_interval_is_positive_and_ordered(
    pairs: list[tuple[float, float]], conf: float
) -> None:
    r = paired_log_ratio_t_interval([p[0] for p in pairs], [p[1] for p in pairs], confidence=conf)
    assert 0 < r.low <= r.estimate * (1 + 1e-9)
    assert r.estimate <= r.high * (1 + 1e-9)
