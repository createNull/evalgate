"""Exact McNemar test for paired binary outcomes."""

from collections.abc import Sequence
from dataclasses import dataclass

from scipy.stats import binomtest


@dataclass(frozen=True)
class McNemarResult:
    """Discordant-pair counts and the two-sided exact p-value."""

    baseline_only: int
    candidate_only: int
    p_value: float


def mcnemar_exact(baseline: Sequence[bool], candidate: Sequence[bool]) -> McNemarResult:
    """Two-sided exact McNemar test (binomial test on discordant pairs, p = 0.5)."""
    if len(baseline) == 0 or len(candidate) == 0:
        raise ValueError("baseline and candidate must not be empty")
    if len(baseline) != len(candidate):
        raise ValueError(
            f"baseline and candidate must have equal length, got {len(baseline)} and "
            f"{len(candidate)}"
        )
    b_only = sum(1 for b, c in zip(baseline, candidate, strict=True) if b and not c)
    c_only = sum(1 for b, c in zip(baseline, candidate, strict=True) if c and not b)
    n = b_only + c_only
    if n == 0:
        return McNemarResult(0, 0, 1.0)
    p = binomtest(b_only, n=n, p=0.5, alternative="two-sided").pvalue
    return McNemarResult(b_only, c_only, float(p))
