"""Tests for the paired t-interval."""

import math
import warnings

import pytest
from scipy.stats import t as student_t

from evalgate.stats import paired_log_ratio_t_interval, paired_t_interval

pytestmark = pytest.mark.unit

# R's `sleep` dataset (Cushny and Peebles 1905, used by Student 1908): extra hours of sleep
# for 10 patients under drug 1 and drug 2. Values as printed at
# https://favtutor.com/blogs/paired-sample-t-test-r
DRUG_1 = [0.7, -1.6, -0.2, -1.2, -0.1, 3.4, 3.7, 0.8, 0.0, 2.0]
DRUG_2 = [1.9, 0.8, 1.1, 0.1, -0.1, 4.4, 5.5, 1.6, 4.6, 3.4]


def test_student_sleep_data_matches_published_r_output() -> None:
    """R's paired `t.test` on `sleep` (drug 1 minus drug 2) prints, per
    https://uc-r.github.io/t_test and https://favtutor.com/blogs/paired-sample-t-test-r:

        t = -4.0621, df = 9, p-value = 0.002833
        95 percent confidence interval: -2.4598858 -0.7001142
        mean of the differences: -1.58

    Here baseline = drug 1 and candidate = drug 2 gives candidate - baseline = +1.58, so the
    interval is the mirror image: [0.7001142, 2.4598858].
    """
    iv = paired_t_interval(DRUG_1, DRUG_2, confidence=0.95)
    assert iv.estimate == pytest.approx(1.58, abs=1e-9)
    assert iv.low == pytest.approx(0.7001142, abs=1e-7)
    assert iv.high == pytest.approx(2.4598858, abs=1e-7)
    # R's x - y direction: baseline = drug 2, candidate = drug 1.
    r = paired_t_interval(DRUG_2, DRUG_1, confidence=0.95)
    assert (r.estimate, r.low, r.high) == pytest.approx((-1.58, -2.4598858, -0.7001142), abs=1e-7)


def test_hand_computed_example() -> None:
    """Differences [0, 0.5, 1, 0.5]: n = 4, mean = 0.5, squared deviations 0.25 + 0 + 0.25 +
    0 = 0.5, variance 0.5 / 3, sd = sqrt(1/6) = 0.40825, se = sd / 2 = 0.204124. The two-sided
    95% t quantile with 3 df is 3.182446 (standard t table), so the half width is
    3.182446 * 0.204124 = 0.649608 and the interval is [-0.149608, 1.149608].
    """
    iv = paired_t_interval([0.0] * 4, [0.0, 0.5, 1.0, 0.5], confidence=0.95)
    se = math.sqrt(0.5 / 3) / 2
    assert iv.estimate == pytest.approx(0.5, abs=1e-12)
    assert iv.low == pytest.approx(0.5 - 3.182446 * se, abs=1e-6)
    assert iv.high == pytest.approx(0.5 + 3.182446 * se, abs=1e-6)
    # The same quantile from SciPy, written out as mean +/- t * sd / sqrt(n), to ~1e-9.
    half = float(student_t.ppf(0.975, 3)) * se
    assert iv.low == pytest.approx(0.5 - half, abs=1e-9)
    assert iv.high == pytest.approx(0.5 + half, abs=1e-9)


def test_interval_is_candidate_minus_baseline() -> None:
    up = paired_t_interval([0.0, 0.0, 0.0], [1.0, 2.0, 3.0], confidence=0.9)
    down = paired_t_interval([1.0, 2.0, 3.0], [0.0, 0.0, 0.0], confidence=0.9)
    assert up.estimate == pytest.approx(2.0)
    assert (down.estimate, down.low, down.high) == pytest.approx((-up.estimate, -up.high, -up.low))


def test_all_differences_equal_is_zero_width() -> None:
    iv = paired_t_interval([1.0, 2.0, 3.0], [0.5, 1.5, 2.5], confidence=0.95)
    assert (iv.estimate, iv.low, iv.high) == (-0.5, -0.5, -0.5)
    same = paired_t_interval([1.0, 1.0], [1.0, 1.0], confidence=0.95)
    assert (same.estimate, same.low, same.high) == (0.0, 0.0, 0.0)


@pytest.mark.parametrize(
    ("baseline", "candidate", "confidence", "match"),
    [
        ([], [], 0.95, "empty"),
        ([1.0, 2.0], [1.0], 0.95, "equal length"),
        ([1.0], [2.0], 0.95, "at least 2"),
        ([1.0, 2.0], [1.0, float("nan")], 0.95, "finite"),
        ([1.0, float("inf")], [1.0, 2.0], 0.95, "finite"),
        ([1.0, 2.0], [2.0, 3.0], 0.0, "confidence"),
        ([1.0, 2.0], [2.0, 3.0], 1.0, "confidence"),
    ],
)
def test_validation_errors(
    baseline: list[float], candidate: list[float], confidence: float, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        paired_t_interval(baseline, candidate, confidence=confidence)


@pytest.mark.unit
def test_float_noise_spread_is_zero_width_without_scipy_warnings() -> None:
    # Pass rates 20/20 -> 19/20, 19/20 -> 18/20, 18/20 -> 17/20: every difference is -0.05 up
    # to float rounding (-0.050000000000000044, -0.04999999999999993, ...). SciPy warns about
    # catastrophic cancellation on this input; it must be treated as zero spread instead.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        r = paired_t_interval([1.0, 0.95, 0.9], [0.95, 0.9, 0.85], confidence=0.95)
    assert r.low == r.estimate == r.high
    assert r.estimate == pytest.approx(-0.05)


def test_log_ratio_hand_computed_example() -> None:
    """Baseline [1, 2, 5, 10], candidate [1, 4, 20, 20]: per-case ratios 1, 2, 4, 2.

    Log differences are ln2 * [0, 1, 2, 1] (ln 1 = 0, ln 2, ln 4 = 2 ln 2). n = 4, mean =
    ln2 * 1, deviations ln2 * [-1, 0, 1, 0], sum of squares 2 ln2^2, variance 2/3 ln2^2,
    sd = ln2 * sqrt(2/3), se = sd / 2 = ln2 * sqrt(1/6) = ln2 * 0.408248. The two-sided 95%
    t quantile with 3 df is 3.182446 (standard t table), so the half width on the log scale is
    ln2 * 3.182446 * 0.408248 = ln2 * 1.299227. Exponentiating, the interval is
    [2^(1 - 1.299227), 2^1, 2^(1 + 1.299227)] = [2^-0.299227, 2, 2^2.299227] =
    [0.81266, 2, 4.9219]. The estimate 2 is the geometric mean (1 * 2 * 4 * 2)^(1/4) = 16^(1/4).
    """
    iv = paired_log_ratio_t_interval([1.0, 2.0, 5.0, 10.0], [1.0, 4.0, 20.0, 20.0], confidence=0.95)
    half = 3.182446 * math.sqrt(1 / 6)
    assert iv.estimate == pytest.approx(2.0, abs=1e-12)
    assert iv.low == pytest.approx(2.0 ** (1 - half), abs=1e-6)
    assert iv.high == pytest.approx(2.0 ** (1 + half), abs=1e-6)
    assert iv.low == pytest.approx(0.81266, abs=1e-4)
    assert iv.high == pytest.approx(4.9219, abs=1e-3)
    # The same quantile from SciPy.
    half_sp = float(student_t.ppf(0.975, 3)) * math.sqrt(1 / 6)
    assert iv.low == pytest.approx(2.0 ** (1 - half_sp), rel=1e-9)
    assert iv.high == pytest.approx(2.0 ** (1 + half_sp), rel=1e-9)


def test_log_ratio_identical_runs_give_one() -> None:
    iv = paired_log_ratio_t_interval([1.0, 2.5, 7.0], [1.0, 2.5, 7.0], confidence=0.95)
    assert (iv.estimate, iv.low, iv.high) == (1.0, 1.0, 1.0)


def test_log_ratio_is_scale_invariant() -> None:
    base, cand = [1.0, 2.0, 5.0, 10.0], [1.5, 4.0, 20.0, 12.0]
    a = paired_log_ratio_t_interval(base, cand, confidence=0.9)
    b = paired_log_ratio_t_interval(
        [x * 37.0 for x in base], [x * 37.0 for x in cand], confidence=0.9
    )
    assert (b.estimate, b.low, b.high) == pytest.approx((a.estimate, a.low, a.high), rel=1e-9)


def test_log_ratio_swap_gives_reciprocal() -> None:
    base, cand = [1.0, 2.0, 5.0, 10.0], [1.5, 4.0, 20.0, 12.0]
    fwd = paired_log_ratio_t_interval(base, cand, confidence=0.9)
    rev = paired_log_ratio_t_interval(cand, base, confidence=0.9)
    assert (rev.estimate, rev.low, rev.high) == pytest.approx(
        (1 / fwd.estimate, 1 / fwd.high, 1 / fwd.low), rel=1e-9
    )


def test_log_ratio_uniform_factor_is_zero_width() -> None:
    base = [1.0, 2.0, 5.0, 10.0]
    iv = paired_log_ratio_t_interval(base, [x * 1.3 for x in base], confidence=0.95)
    assert iv.estimate == pytest.approx(1.3, rel=1e-9)
    assert iv.low == iv.estimate == iv.high


def test_log_ratio_lower_bound_underflow_raises() -> None:
    """Log ratios -700, -600, -500: mean -600, sd 100, se 100/sqrt(3) = 57.735. The 95% t
    quantile with 2 df is 4.302653, so the log half-width is 248.41 and the log bounds are
    -848.4 and -351.6. exp(-848.4) underflows to 0 (the smallest double is about exp(-744.4)),
    while the estimate exp(-600) and high exp(-351.6) are finite. A zero lower bound is not a
    usable ratio, so it raises."""
    cand = [math.exp(-700.0), math.exp(-600.0), math.exp(-500.0)]
    with pytest.raises(ValueError, match="floating-point range"):
        paired_log_ratio_t_interval([1.0, 1.0, 1.0], cand, confidence=0.95)


@pytest.mark.parametrize(
    ("baseline", "candidate", "match"),
    [
        ([1.0, 0.0], [1.0, 2.0], "strictly positive"),
        ([1.0, 2.0], [1.0, 0.0], "strictly positive"),
        ([1.0, -2.0], [1.0, 2.0], "strictly positive"),
        ([1.0, 2.0], [1.0, float("nan")], "finite"),
        ([1.0, float("inf")], [1.0, 2.0], "finite"),
        ([1.0, 2.0], [1.0], "equal length"),
        ([1.0], [2.0], "at least 2"),
        ([], [], "empty"),
    ],
)
def test_log_ratio_validation_errors(
    baseline: list[float], candidate: list[float], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        paired_log_ratio_t_interval(baseline, candidate, confidence=0.95)
