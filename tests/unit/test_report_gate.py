"""Gate report renderer tests: golden files, determinism, JSON round-trip and escaping."""

import json
import re
from collections.abc import Mapping
from pathlib import Path

import pytest

from evalgate.aggregate import aggregate_results
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.gate import GateResult, Policy, evaluate_gate
from evalgate.report import GATE_REPORT_SCHEMA, render_gate_json, render_gate_markdown

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "report"

Metrics = Mapping[str, bool | int | float | None]
CASES = [f"c{i:02d}" for i in range(10)]


def make_policy(*, with_hard: bool = True) -> Policy:
    metrics: dict[str, object] = {
        "acc": {"kind": "proportion", "direction": "higher", "min_effect": 0.05},
        "lat": {"kind": "continuous", "direction": "lower", "max_regression_pct": 25},
        "note": {"kind": "info"},
    }
    if with_hard:
        metrics["inj"] = {"kind": "hard", "fail_if": True}
    return Policy.model_validate(
        {
            "schema": "evalgate.policy/v1",
            "alpha": 0.05,
            "bootstrap_resamples": 2000,
            "seed": 7,
            "min_trials": 1,
            "min_cases": 2,
            "on_inconclusive": "warn",
            "primary_metric": "acc",
            "metrics": metrics,
        }
    )


def rec(case: str, variant: str, metrics: Metrics) -> ResultRecord:
    return ResultRecord(
        schema=SCHEMA_ID,
        run_id="r1" if variant == "base" else "r2",
        suite="demo/smoke",
        variant=variant,
        case_id=case,
        trial=0,
        metrics=dict(metrics),
    )


def make_records(
    *, with_hard: bool = True, hard_cases: tuple[str, ...] = ("c03",)
) -> list[ResultRecord]:
    records: list[ResultRecord] = []
    for case in CASES:
        index = int(case[1:])
        base: dict[str, bool | int | float | None] = {"acc": True, "lat": 100.0, "note": 1.0}
        cand: dict[str, bool | int | float | None] = {
            "acc": index < 5,
            "lat": 100.0,
            "note": 2.0,
        }
        if with_hard:
            base["inj"] = False
            cand["inj"] = case in hard_cases
        records.append(rec(case, "base", base))
        records.append(rec(case, "cand", cand))
    return records


def build_result(*, with_hard: bool = True, hard_cases: tuple[str, ...] = ("c03",)) -> GateResult:
    aggregation = aggregate_results(make_records(with_hard=with_hard, hard_cases=hard_cases))
    variants = {v.variant: v for v in aggregation.variants}
    return evaluate_gate(make_policy(with_hard=with_hard), variants["base"], variants["cand"])


def test_markdown_matches_golden_file() -> None:
    expected = (FIXTURES / "gate.md").read_text(encoding="utf-8")
    assert render_gate_markdown(build_result()) == expected


def test_json_matches_golden_file() -> None:
    expected = (FIXTURES / "gate.json").read_text(encoding="utf-8")
    assert render_gate_json(build_result()) == expected


def test_rendering_is_deterministic() -> None:
    result = build_result()
    assert render_gate_markdown(result) == render_gate_markdown(result)
    assert render_gate_json(result) == render_gate_json(result)


def test_json_round_trips() -> None:
    result = build_result()
    data = json.loads(render_gate_json(result))
    assert data.pop("schema") == GATE_REPORT_SCHEMA
    assert GateResult.model_validate(data) == result


def test_result_without_hard_metric_has_no_violation_section() -> None:
    text = render_gate_markdown(build_result(with_hard=False))
    assert "## Hard metric violations" not in text


def test_hard_metric_without_violations_shows_none() -> None:
    result = build_result(hard_cases=())
    text = render_gate_markdown(result)
    assert "## Hard metric violations\n\n### `inj`\n\nNone.\n" in text
    assert text.endswith("None.\n")


def test_reason_pipe_and_newline_are_escaped_in_table() -> None:
    result = build_result()
    metrics = [
        m.model_copy(update={"reason": "a|b\nc"}) if m.metric == "acc" else m
        for m in result.metrics
    ]
    text = render_gate_markdown(result.model_copy(update={"metrics": metrics}))
    assert "| a\\|b c |\n" in text


def test_free_text_in_the_report_is_only_ever_inside_inline_code() -> None:
    # GitHub turns @user, #123 and URLs into mentions and links outside inline code.
    names = {"base": "b @bob", "cand": "c #2"}
    records = [
        ResultRecord(
            schema=SCHEMA_ID,
            run_id=variant,
            suite="s @alice #1 | x",
            variant=names[variant],
            case_id=f"k @carol #3 {i}",
            trial=0,
            metrics={"inj": variant == "cand" and i == 0},
        )
        for variant in ("base", "cand")
        for i in range(3)
    ]
    variants = {v.variant: v for v in aggregate_results(records).variants}
    hard_only = make_policy().model_copy(
        update={"metrics": {"inj": make_policy().metrics["inj"]}, "primary_metric": "inj"}
    )
    md = render_gate_markdown(evaluate_gate(hard_only, variants["b @bob"], variants["c #2"]))
    outside_code = re.sub(r"(`+) .*? \1", "", md)
    assert "@" not in outside_code
    assert "#1" not in outside_code and "#2" not in outside_code and "#3" not in outside_code
    assert "` k @carol #3 0 `" in md


def test_long_violation_lists_are_capped() -> None:
    result = build_result()
    long = result.model_copy(
        update={
            "metrics": [
                m.model_copy(update={"violating_cases": [f"x{i:03d}" for i in range(60)]})
                if m.metric == "inj"
                else m
                for m in result.metrics
            ]
        }
    )
    text = render_gate_markdown(long)
    assert "` x049 `" in text and "` x050 `" not in text
    assert "… and 10 more (all listed in the JSON report)" in text
