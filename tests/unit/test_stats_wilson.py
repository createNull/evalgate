"""Tests for the Wilson interval."""

import math

import pytest

from evalgate.stats import wilson_interval

Z95 = 1.959963984540054  # two-sided 95% normal quantile


def wilson_closed_form(k: int, n: int, z: float) -> tuple[float, float]:
    """Wilson (1927) score interval, written out independently of SciPy."""
    p = k / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    denom = 1 + z * z / n
    return (centre - half) / denom, (centre + half) / denom


# Example cases 81/263 and 15/148 are from Newcombe RG (1998), "Two-sided confidence
# intervals for the single proportion: comparison of seven methods", Statistics in
# Medicine 17:857-872, Table I; the Wilson score interval is his Method 3. Provenance
# checked 2026-12-02 via the MRC CBU statistics wiki, which reproduces Newcombe's code
# and data (https://imaging.mrc-cbu.cam.ac.uk/statswiki/FAQ/SPSSchiCIs). The paper's
# printed bounds could not be read, so the expected values below are hand-computed
# from the closed-form Wilson formula above and the 4-d.p. values are that formula,
# rounded — not quotations from the paper.


@pytest.mark.unit
def test_wilson_81_of_263_hand_computed() -> None:
    """81/263 at 95% (Newcombe 1998 Table I case): closed form gives 0.2553 to 0.3662."""
    r = wilson_interval(81, 263, confidence=0.95)
    assert r.estimate == pytest.approx(81 / 263)
    assert round(r.low, 4) == 0.2553
    assert round(r.high, 4) == 0.3662
    low, high = wilson_closed_form(81, 263, Z95)
    assert r.low == pytest.approx(low, abs=1e-9)
    assert r.high == pytest.approx(high, abs=1e-9)


@pytest.mark.unit
def test_wilson_15_of_148_hand_computed() -> None:
    """15/148 at 95% (Newcombe 1998 Table I case): closed form gives 0.0624 to 0.1605."""
    r = wilson_interval(15, 148, confidence=0.95)
    assert round(r.low, 4) == 0.0624
    assert round(r.high, 4) == 0.1605
    low, high = wilson_closed_form(15, 148, Z95)
    assert r.low == pytest.approx(low, abs=1e-9)
    assert r.high == pytest.approx(high, abs=1e-9)


@pytest.mark.unit
def test_wilson_zero_of_20_hand_computed() -> None:
    """0/20 at 95%: closed form gives 0 to 0.1611.
    Edge case: zero successes gives a lower bound of exactly 0."""
    r = wilson_interval(0, 20, confidence=0.95)
    assert r.estimate == 0.0
    assert r.low == pytest.approx(0.0, abs=1e-12)
    assert round(r.high, 4) == 0.1611
    assert r.high == pytest.approx(wilson_closed_form(0, 20, Z95)[1], abs=1e-9)


@pytest.mark.unit
def test_all_successes_mirrors_zero_successes() -> None:
    """Wilson symmetry: the interval for n/n is 1 minus the interval for 0/n
    (follows from the closed form in Wilson 1927)."""
    a = wilson_interval(20, 20, confidence=0.95)
    z = wilson_interval(0, 20, confidence=0.95)
    assert a.estimate == 1.0
    assert a.high == pytest.approx(1.0, abs=1e-12)
    assert a.low == pytest.approx(1 - z.high, abs=1e-12)


@pytest.mark.unit
def test_other_confidence_level_matches_closed_form() -> None:
    """99% level: z = 2.5758293035489004 (standard normal 0.995 quantile);
    compared with the closed-form Wilson formula."""
    r = wilson_interval(7, 50, confidence=0.99)
    low, high = wilson_closed_form(7, 50, 2.5758293035489004)
    assert r.low == pytest.approx(low, abs=1e-9)
    assert r.high == pytest.approx(high, abs=1e-9)


@pytest.mark.unit
def test_result_types_are_plain_floats() -> None:
    r = wilson_interval(3, 10, confidence=0.9)
    assert type(r.estimate) is float
    assert type(r.low) is float
    assert type(r.high) is float


@pytest.mark.unit
@pytest.mark.parametrize(
    ("successes", "trials", "confidence"),
    [
        (0, 0, 0.95),
        (1, -1, 0.95),
        (-1, 10, 0.95),
        (11, 10, 0.95),
        (5, 10, 0.0),
        (5, 10, 1.0),
        (5, 10, 1.5),
    ],
)
def test_invalid_inputs_raise(successes: int, trials: int, confidence: float) -> None:
    with pytest.raises(ValueError):
        wilson_interval(successes, trials, confidence=confidence)
