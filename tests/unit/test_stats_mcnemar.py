"""Tests for the exact McNemar test."""

import math

import pytest

from evalgate.stats import McNemarResult, mcnemar_exact


def pairs(b: int, c: int, both: int = 3, neither: int = 2) -> tuple[list[bool], list[bool]]:
    """Build aligned outcomes with b baseline-only and c candidate-only successes."""
    base = [True] * b + [False] * c + [True] * both + [False] * neither
    cand = [False] * b + [True] * c + [True] * both + [False] * neither
    return base, cand


def exact_two_sided(b: int, c: int) -> float:
    """Exact two-sided McNemar p: 2 * P(Binomial(b + c, 0.5) <= min(b, c)), capped at 1."""
    n = b + c
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2**n
    return float(min(1.0, 2 * tail))


@pytest.mark.unit
def test_hand_computed_zero_vs_five() -> None:
    """b=0, c=5: p = 2 * 0.5**5 = 0.0625 (hand computation)."""
    base, cand = pairs(0, 5)
    r = mcnemar_exact(base, cand)
    assert (r.baseline_only, r.candidate_only) == (0, 5)
    assert r.p_value == pytest.approx(0.0625)


@pytest.mark.unit
def test_equal_discordant_counts_give_p_one() -> None:
    """b = c: the observed split is the most central, so the two-sided p is 1."""
    base, cand = pairs(4, 4)
    assert mcnemar_exact(base, cand).p_value == pytest.approx(1.0)


@pytest.mark.unit
def test_no_discordant_pairs_gives_p_one() -> None:
    r = mcnemar_exact([True, False, True], [True, False, True])
    assert r == McNemarResult(0, 0, 1.0)


@pytest.mark.unit
def test_fagerland_2013_table_1_published_example() -> None:
    """Fagerland MW, Lydersen S, Laake P (2013), "The McNemar test for binary
    matched-pairs data: mid-p and asymptotic are better than exact conditional",
    BMC Medical Research Methodology 13:91, Table 1 (AHR before/after stem cell
    transplantation, 21 children): both 1, before only 1, after only 7, neither 12.
    The Background prints "the exact test gives p=0.070"; the results table prints
    "McNemar exact 0.0703". Checked 2026-12-02 against the Europe PMC full text
    (PMC3716987). By hand: 2 * (C(8,0) + C(8,1)) / 2**8 = 2 * 9 / 256 = 0.0703125."""
    base, cand = pairs(1, 7, both=1, neither=12)
    assert len(base) == 21
    r = mcnemar_exact(base, cand)
    assert (r.baseline_only, r.candidate_only) == (1, 7)
    assert round(r.p_value, 3) == 0.070
    assert round(r.p_value, 4) == 0.0703
    assert r.p_value == pytest.approx(18 / 256)


@pytest.mark.unit
def test_large_counts_match_independent_binomial_tail() -> None:
    """Hand check at larger counts (150 vs 86 discordant pairs): the exact p equals an
    independent binomial-tail sum, 2 * P(Bin(236, 0.5) <= 86)."""
    base, cand = pairs(150, 86, both=794, neither=570)
    r = mcnemar_exact(base, cand)
    assert (r.baseline_only, r.candidate_only) == (150, 86)
    assert r.p_value == pytest.approx(exact_two_sided(150, 86), rel=1e-9)
    assert r.p_value < 1e-4


@pytest.mark.unit
def test_counts_direction() -> None:
    r = mcnemar_exact([True, True, False], [False, False, True])
    assert (r.baseline_only, r.candidate_only) == (2, 1)
    assert r.p_value == pytest.approx(exact_two_sided(2, 1))


@pytest.mark.unit
def test_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        mcnemar_exact([], [])
    with pytest.raises(ValueError):
        mcnemar_exact([True], [True, False])
