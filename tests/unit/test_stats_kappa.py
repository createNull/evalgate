"""Cohen's kappa against published and hand-computed values, and its bootstrap interval."""

import warnings

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evalgate.stats import cohen_kappa, cohen_kappa_interval

pytestmark = pytest.mark.unit


def from_table(table: list[list[int]]) -> tuple[list[int], list[int]]:
    """Two raters' categories from a confusion table (rows: the first rater)."""
    pairs = [(i, j) for i, row in enumerate(table) for j, n in enumerate(row) for _ in range(n)]
    return [i for i, _ in pairs], [j for _, j in pairs]


GRANTS = [[20, 5], [10, 15]]
ratings = st.lists(st.tuples(st.integers(0, 2), st.integers(0, 2)), min_size=2, max_size=40)


def test_grant_proposals() -> None:
    """50 grant proposals, two readers: kappa 0.4.

    Source: https://en.wikipedia.org/wiki/Cohen%27s_kappa (a=20, b=5, c=10, d=15).
    """
    assert cohen_kappa(*from_table(GRANTS)) == pytest.approx(0.4)


def test_scikit_learn_example() -> None:
    """negative/positive/neutral = 0/1/2: kappa 0.6875.

    Source: https://scikit-learn.org/stable/modules/generated/sklearn.metrics.cohen_kappa_score.html
    """
    assert cohen_kappa([0, 1, 0, 2, 1], [0, 1, 0, 2, 0]) == pytest.approx(0.6875)


def test_three_categories_by_hand() -> None:
    """By hand: n=10, agreeing 4+2+2=8, so p_o=0.8. Both raters' totals are 5, 3, 2, so
    p_e = (25+9+4)/100 = 0.38. Kappa = (0.8-0.38)/(1-0.38) = 21/31.
    """
    a, b = from_table([[4, 1, 0], [1, 2, 0], [0, 0, 2]])
    assert cohen_kappa(a, b) == pytest.approx(21 / 31)


@pytest.mark.parametrize("category", [0, 2])
def test_undefined_when_both_use_one_and_the_same_category(category: int) -> None:
    values = [category] * 5
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert cohen_kappa(values, values) is None
        assert cohen_kappa_interval(values, values, confidence=0.95, n_resamples=50, seed=0) is None


def test_one_rater_with_one_category_is_exactly_zero() -> None:
    constant, mixed = [0] * 9, [0, 0, 0, 0, 1, 1, 2, 2, 2]
    assert cohen_kappa(constant, mixed) == 0.0
    assert cohen_kappa(mixed, constant) == 0.0


def test_zero_has_no_rounding_error_or_sign() -> None:
    # p_o = 1/3; rows 1, 1, 1 and columns 0, 1, 2 give p_e = (0 + 1 + 2)/9 = 1/3. scikit-learn
    # returns -2e-16 here.
    kappa = cohen_kappa(*from_table([[0, 1, 0], [0, 0, 1], [0, 0, 1]]))
    assert str(kappa) == "0.0"


def test_two_single_different_categories_are_zero() -> None:
    assert cohen_kappa([0, 0], [1, 1]) == 0.0


@pytest.mark.parametrize("a, b", [([], []), ([0, 1], [0]), ([], [0])])
def test_bad_input(a: list[int], b: list[int]) -> None:
    with pytest.raises(ValueError, match="empty|equal length"):
        cohen_kappa(a, b)
    with pytest.raises(ValueError):
        cohen_kappa_interval(a, b, confidence=0.95, n_resamples=10, seed=0)


@pytest.mark.parametrize(
    "confidence, n_resamples, values",
    [(1.0, 10, [0, 1]), (0.95, 0, [0, 1]), (0.95, 10, [0])],
)
def test_bad_interval_arguments(confidence: float, n_resamples: int, values: list[int]) -> None:
    with pytest.raises(ValueError):
        cohen_kappa_interval(values, values, confidence=confidence, n_resamples=n_resamples, seed=0)


def test_interval_contains_the_estimate_and_depends_only_on_the_seed() -> None:
    a, b = from_table(GRANTS)
    first = cohen_kappa_interval(a, b, confidence=0.95, n_resamples=300, seed=7)
    assert first is not None
    assert first == cohen_kappa_interval(a, b, confidence=0.95, n_resamples=300, seed=7)
    assert first != cohen_kappa_interval(a, b, confidence=0.95, n_resamples=300, seed=8)
    assert first.estimate == pytest.approx(0.4)
    assert -1 <= first.low < first.estimate < first.high <= 1
    narrower = cohen_kappa_interval(a, b, confidence=0.5, n_resamples=300, seed=7)
    assert narrower is not None
    assert first.low < narrower.low < narrower.high < first.high


def test_interval_is_paired() -> None:
    """With perfect agreement every resample of pairs agrees too: kappa 1, or 0 if it drew
    one category only. Resampling the raters separately would give values around 0.
    """
    values = [0] * 20 + [1] * 20
    interval = cohen_kappa_interval(values, values, confidence=0.95, n_resamples=200, seed=0)
    assert interval is not None
    assert (interval.low, interval.high) == (1.0, 1.0)


def test_undefined_resample_counts_as_zero() -> None:
    # A quarter of the resamples of these two items draw the first one twice (both say 0),
    # another quarter the second twice (both say 1): undefined, so 0. The rest give 1.
    interval = cohen_kappa_interval([0, 1], [0, 1], confidence=0.95, n_resamples=200, seed=0)
    assert interval is not None
    assert (interval.estimate, interval.low, interval.high) == (1.0, 0.0, 1.0)


@given(ratings)
def test_symmetric_and_at_most_one(pairs: list[tuple[int, int]]) -> None:
    a, b = [x for x, _ in pairs], [y for _, y in pairs]
    kappa, swapped = cohen_kappa(a, b), cohen_kappa(b, a)
    if kappa is None:
        assert swapped is None
    else:
        assert swapped == pytest.approx(kappa)
        assert -1 - 1e-12 <= kappa <= 1 + 1e-12


@given(st.lists(st.integers(0, 2), min_size=2, max_size=40).filter(lambda x: len(set(x)) > 1))
def test_perfect_agreement_is_one(values: list[int]) -> None:
    assert cohen_kappa(values, values) == pytest.approx(1.0)


@settings(max_examples=20, deadline=None)
@given(ratings, st.integers(0, 2**32 - 1))
def test_same_seed_gives_the_same_interval(pairs: list[tuple[int, int]], seed: int) -> None:
    a, b = [x for x, _ in pairs], [y for _, y in pairs]
    first = cohen_kappa_interval(a, b, confidence=0.9, n_resamples=30, seed=seed)
    assert first == cohen_kappa_interval(a, b, confidence=0.9, n_resamples=30, seed=seed)
