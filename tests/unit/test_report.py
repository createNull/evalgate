"""Report renderer tests: golden files, determinism, JSON round-trip and escaping."""

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from evalgate.aggregate import Aggregation, aggregate_results
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.report import REPORT_SCHEMA, render_json, render_markdown
from evalgate.report.markdown import _code, _rate

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "report"

Metrics = Mapping[str, bool | int | float | None]


def rec(
    case: str,
    trial: int,
    metrics: Metrics,
    variant: str = "base",
    suite: str = "demo/smoke",
    run_id: str = "r1",
) -> ResultRecord:
    return ResultRecord(
        schema=SCHEMA_ID,
        run_id=run_id,
        suite=suite,
        variant=variant,
        case_id=case,
        trial=trial,
        metrics=dict(metrics),
    )


GOLDEN_RECORDS: list[ResultRecord] = [
    rec("c1", 0, {"passed": True, "latency_ms": 100}),
    rec("c1", 1, {"passed": True, "latency_ms": 120}),
    rec("c1", 2, {"passed": True, "latency_ms": 110}),
    rec("c2", 0, {"passed": True, "latency_ms": 200}),
    rec("c2", 1, {"passed": False, "latency_ms": 210}),
    rec("c2", 2, {"passed": True, "latency_ms": None}),
    rec("c3|x_y", 0, {"passed": False}),
    rec("c3|x_y", 1, {"passed": False}),
    rec("c4", 0, {"passed": True, "latency_ms": 90, "skipped": None}),
    rec("c1", 0, {"passed": True, "latency_ms": 95.5}, variant="cand", run_id="r2"),
    rec("c1", 1, {"passed": False, "latency_ms": 101.25}, variant="cand", run_id="r2"),
]


def golden() -> Aggregation:
    return aggregate_results(GOLDEN_RECORDS)


def test_markdown_matches_golden_file() -> None:
    expected = (FIXTURES / "aggregate.md").read_text(encoding="utf-8")
    assert render_markdown(golden()) == expected


def test_json_matches_golden_file() -> None:
    expected = (FIXTURES / "aggregate.json").read_text(encoding="utf-8")
    assert render_json(golden()) == expected


def test_rendering_is_deterministic() -> None:
    agg = golden()
    assert render_markdown(agg) == render_markdown(agg)
    assert render_json(agg) == render_json(agg)


def test_input_order_does_not_change_output() -> None:
    reversed_agg = aggregate_results(list(reversed(GOLDEN_RECORDS)))
    assert render_markdown(reversed_agg) == render_markdown(golden())
    assert render_json(reversed_agg) == render_json(golden())


def test_json_round_trips() -> None:
    agg = golden()
    data = json.loads(render_json(agg))
    assert data.pop("schema") == REPORT_SCHEMA
    assert Aggregation.model_validate(data) == agg


def test_variant_without_flaky_cases_renders_none() -> None:
    agg = aggregate_results(
        [
            rec("a", 0, {"ok": True}, variant="stable"),
            rec("a", 1, {"ok": True}, variant="stable"),
        ]
    )
    text = render_markdown(agg)
    assert "## Variant: ` stable `" in text
    assert text.endswith("### Flaky cases\n\nNone.\n")


def test_code_helper() -> None:
    # Inline code; pipes escaped only in table cells; fence longer than any backtick run.
    assert _code("c1", in_table=True) == "` c1 `"
    assert _code("a|b @u #1", in_table=True) == "` a\\|b @u #1 `"
    assert _code("a|b", in_table=False) == "` a|b `"
    assert _code("x``y`", in_table=False) == "``` x``y` ```"
    assert _code("x\r\ny", in_table=False) == "` x  y `"


def test_free_text_is_rendered_as_inline_code_everywhere() -> None:
    # Variant, suite, run id and a flaky case id with GitHub-active text: each must appear
    # only inside inline code, so a PR comment can't mention people or link issues.
    records = [
        rec("c|1 @u #2", 0, {"ok": True}, variant="v @u #1", suite="s|x", run_id="r`1"),
        rec("c|1 @u #2", 1, {"ok": False}, variant="v @u #1", suite="s|x", run_id="r`1"),
    ]
    text = render_markdown(aggregate_results(records))
    assert "## Variant: ` v @u #1 `\n" in text
    assert "- Suite: ` s|x `\n" in text
    assert "- Runs: `` r`1 ``\n" in text
    assert "| ` c\\|1 @u #2 ` | `ok` | 1 | 2 |\n" in text


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (None, "—"),
        (0.0, "0.0%"),
        (1.0, "100.0%"),
        (2 / 3, "66.7%"),
        (0.9995, ">99.9%"),
        (0.0004, "<0.1%"),
    ],
)
def test_rate_never_rounds_to_a_bound_it_did_not_reach(value: float | None, shown: str) -> None:
    assert _rate(value) == shown
