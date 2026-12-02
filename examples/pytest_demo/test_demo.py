"""Demo tests for the evalgate pytest plugin.

Run with `--evalgate-out`, e.g. `--evalgate-trials 5`: every test then runs once per trial.
The flaky tests draw from a generator seeded with the case id and the trial index, so the
outcomes are the same on every run.
"""

import random
from collections.abc import Callable

import pytest


def _flaky(case_id: str, trial: int, p_pass: float) -> bool:
    """Deterministic coin flip: str seeds are hashed stably, unlike hash()."""
    return random.Random(f"{case_id}:{trial}").random() < p_pass


@pytest.mark.evalgate_case(case_id="demo/always-pass")
def test_always_pass(evalgate_record: Callable[[str, float | None], None]) -> None:
    evalgate_record("score", 0.9)
    assert True


@pytest.mark.evalgate_case(case_id="demo/always-pass-plain")
def test_always_pass_plain() -> None:
    assert 1 + 1 == 2


@pytest.mark.evalgate_case(case_id="demo/always-fail")
def test_always_fail() -> None:
    assert 1 + 1 == 3


@pytest.mark.evalgate_case(case_id="demo/flaky-coin")
def test_flaky_coin(evalgate_trial: int) -> None:
    assert _flaky("demo/flaky-coin", evalgate_trial, 0.6)


def test_flaky_80_unmarked(evalgate_trial: int) -> None:
    """No marker: the case id is this test's node id."""
    assert _flaky("flaky-80", evalgate_trial, 0.8)
