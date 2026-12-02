"""Tests for the paired t-interval."""

import math
import warnings

import pytest
from scipy.stats import t as student_t

from evalgate.stats import paired_t_interval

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
