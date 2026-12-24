"""The pure logic of a study: order, pairs, tags, estimate and environment."""

from typing import Any

import pytest

from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.mutate import MutantsConfig
from evalgate.mutate.study import (
    aa_pairs,
    changed_tags,
    child_environment,
    estimate_minutes,
    estimate_refusal,
    run_order,
    tag_values,
)

pytestmark = pytest.mark.unit


def config(aa_runs: int) -> MutantsConfig:
    return MutantsConfig.model_validate(
        {
            "schema": "evalgate.mutants/v1",
            "suite": "s",
            "command": "x {trials} {variant} {out}",
            "trials": 1,
            "max_minutes": None,
            "aa_runs": aa_runs,
            "variants": [
                {"name": "m1", "env": {"ONE": "1", "SHARED": "a"}, "description": "d"},
                {"name": "m2", "env": {"TWO": "2", "SHARED": "b"}, "description": "d"},
            ],
        }
    )


@pytest.mark.parametrize(
    ("aa_runs", "order"),
    [
        (0, ["m1", "m2"]),
        (1, ["aa-1", "m1", "m2"]),
        (2, ["aa-1", "m1", "m2", "aa-2"]),
        (3, ["aa-1", "aa-2", "m1", "m2", "aa-3"]),
    ],
)
def test_run_order(aa_runs: int, order: list[str]) -> None:
    assert run_order(config(aa_runs)) == order


@pytest.mark.parametrize(
    ("aa_runs", "pairs"),
    [
        (0, []),
        (1, [("baseline", "aa-1")]),
        (2, [("baseline", "aa-1"), ("baseline", "aa-2"), ("aa-1", "aa-2")]),
        (
            3,
            [
                ("baseline", "aa-1"),
                ("baseline", "aa-2"),
                ("baseline", "aa-3"),
                ("aa-1", "aa-2"),
                ("aa-1", "aa-3"),
                ("aa-2", "aa-3"),
            ],
        ),
    ],
)
def test_aa_pairs(aa_runs: int, pairs: list[tuple[str, str]]) -> None:
    assert aa_pairs(aa_runs) == pairs


def record(case: str, tags: dict[str, str] | None) -> ResultRecord:
    fields: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "run_id": "r",
        "suite": "s",
        "variant": "v",
        "case_id": case,
        "trial": 0,
        "metrics": {"acc": True},
    }
    if tags is not None:
        fields["tags"] = tags
    return ResultRecord.model_validate(fields)


def test_tag_values_are_sets_per_tag() -> None:
    records = [record("a", {"split": "dev"}), record("b", {"split": "out"}), record("c", None)]
    assert tag_values(records) == {"split": frozenset({"dev", "out"})}


def test_changed_tags() -> None:
    baseline = {"same": frozenset("ab"), "value": frozenset("a"), "gone": frozenset("a")}
    other = {"same": frozenset("ba"), "value": frozenset("ab"), "new": frozenset("a")}
    assert changed_tags(baseline, other) == ["gone", "new", "value"]
    assert changed_tags(baseline, baseline) == []


def test_estimate_by_hand() -> None:
    # 7 commands x 40 cases x 3 trials = 840 results x (4000 + 6400) ms = 8736 s = 145.6 min.
    minutes = estimate_minutes(commands=7, cases=40, trials=3, latency_ms=4000, extra_ms=6400)
    assert minutes == pytest.approx(145.6)


@pytest.mark.parametrize(
    ("minutes", "max_minutes", "refused"),
    [
        (10.0, 10.0, False),
        (10.001, 10.0, True),
        (0.0, 10.0, False),
        (1.0, None, True),
        (None, 10.0, True),
        (None, None, True),
    ],
)
def test_estimate_refusal(minutes: float | None, max_minutes: float | None, refused: bool) -> None:
    refusal = estimate_refusal(minutes, max_minutes)
    assert (refusal is not None) is refused
    assert refusal is None or "--yes" in refusal


@pytest.mark.parametrize(
    ("name", "added"),
    [
        ("m1", {"ONE": "1", "SHARED": "a"}),
        ("m2", {"TWO": "2", "SHARED": "b"}),
        ("aa-1", {}),
    ],
)
def test_child_environment(name: str, added: dict[str, str]) -> None:
    environ = {"PATH": "/bin", "ONE": "left over", "TWO": "left over", "SHARED": "left over"}
    assert child_environment(environ, config(1), name) == {"PATH": "/bin", **added}
    assert environ["ONE"] == "left over"
