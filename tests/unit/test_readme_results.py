"""Tests for scripts/readme_results.py, which fills the results block of README.md."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "readme_results.py"
START = "<!-- results:start: written by `make readme`, don't edit by hand -->"
END = "<!-- results:end -->"

POWER_TEXT = """# Power and false-alarm study

- Repetitions per cell (R): 500

## Table 1: false alarms (delta = 0)

| cases | trials | gate FAIL (95% Wilson) | alpha |
|---|---|---|---|
| 20 | 1 | 0.4% [0.1%, 1.2%] | 5.0% |
| 40 | 3 | 2.0% [1.4%, 2.8%] | 5.0% |

## Table 2: candidate worse by delta = 0.05

| cases | trials | gate FAIL (95% Wilson) |
|---|---|---|
| 80 | 3 | 11.1% [9.0%, 13.6%] |

## Table 2: candidate worse by delta = 0.1

| cases | trials | gate FAIL (95% Wilson) |
|---|---|---|
| 20 | 3 | 31.2% [28.0%, 34.6%] |
| 80 | 3 | 80.0% [77.1%, 82.6%] |

## Table 2: candidate worse by delta = 0.2

| cases | trials | gate FAIL (95% Wilson) |
|---|---|---|
| 20 | 3 | 70.5% [67.3%, 73.5%] |
| 80 | 3 | 99.9% [99.5%, 100.0%] |
"""

MUTATION = {
    "baseline_cases": 2,
    "baseline_records": 6,
    "mutants": [
        {
            "variant": "prompt-weak",
            "description": "rules removed | a",
            "verdict": "FAIL",
            "failing_metrics": ["judge_good"],
        },
        {
            "variant": "temperature-high",
            "description": "sampling raised",
            "verdict": "INCONCLUSIVE",
            "failing_metrics": [],
        },
    ],
    "comparisons": [
        {"verdict": "PASS", "failing_metrics": []},
        {"verdict": "FAIL", "failing_metrics": ["correct"]},
        {"verdict": "FAIL", "failing_metrics": ["cost_usd"]},
    ],
}

JUDGE = {
    # 18 agree on good or not good, but only 16 on the exact label.
    "confusion_matrix": [[10, 1, 0], [0, 0, 2], [1, 0, 6]],
    "n_compared": 20,
    "confidence": 0.95,
    "gate_good_or_not_good": {
        "agreement_share": 0.9,
        "kappa": 0.75,
        "kappa_low": 0.5,
        "kappa_high": 0.9,
    },
}

EXPECTED_BLOCK = """**A real LLM component** ([mutation study](docs/mutation-study/README.md), \
2 cases × 3 trials):

| Change | Verdict | Fails on |
|---|---|---|
| `prompt-weak`: rules removed \\| a | FAIL | `judge_good` |
| `temperature-high`: sampling raised | INCONCLUSIVE | – |
| nothing (3 comparisons of unchanged runs) | 2 FAIL, 1 PASS | `correct`, `cost_usd` |

**Simulated data** ([power study](docs/power.md), 500 repetitions per row):

| Change | Cases × trials | Gate says FAIL | 95% interval |
|---|---:|---:|---:|
| nothing | 2 sizes, 20 × 1 to 40 × 3 | 0.4% to 2.0% (limit 5.0%) | up to 2.8% |
| pass rate 5 points lower | 80 × 3 | 11.1% | 9.0% to 13.6% |
| pass rate 10 points lower | 20 × 3 | 31.2% | 28.0% to 34.6% |
| pass rate 10 points lower | 80 × 3 | 80.0% | 77.1% to 82.6% |
| pass rate 20 points lower | 20 × 3 | 70.5% | 67.3% to 73.5% |
| pass rate 20 points lower | 80 × 3 | 99.9% | 99.5% to 100.0% |

**The LLM judge** ([report](examples/ticket_triage/eval/judge_agreement.md)): it agrees \
with the labels file on 18 of 20 replies, kappa 0.75 (95% interval 0.50 to 0.90).
"""


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False
    )


def _write_inputs(directory: Path, readme: str) -> list[str]:
    """Write the small fixture reports and a README; return the arguments that point at them."""
    power = directory / "power.md"
    power.write_text(POWER_TEXT, encoding="utf-8")
    mutation = directory / "report.json"
    mutation.write_text(json.dumps(MUTATION), encoding="utf-8")
    agreement = directory / "judge.json"
    agreement.write_text(json.dumps(JUDGE), encoding="utf-8")
    readme_path = directory / "README.md"
    readme_path.write_text(readme, encoding="utf-8")
    return [
        "--readme",
        str(readme_path),
        "--mutation",
        str(mutation),
        "--power",
        str(power),
        "--agreement",
        str(agreement),
    ]


def _readme_with_markers(before: str = "Intro\n\n", after: str = "\nOutro\n") -> str:
    return f"{before}{START}\n{END}{after}"


def test_committed_readme_is_current() -> None:
    result = _run("--check")
    assert result.returncode == 0, result.stderr


def test_fills_block_and_keeps_text_around_markers(tmp_path: Path) -> None:
    before = "# Title\n\nSome text before.\n\n"
    after = "\nSome text after.\n"
    args = _write_inputs(tmp_path, _readme_with_markers(before, after))
    result = _run(*args)
    assert result.returncode == 0, result.stderr
    expected = f"{before}{START}\n\n{EXPECTED_BLOCK}\n{END}{after}"
    assert Path(args[1]).read_text(encoding="utf-8") == expected


def test_running_twice_gives_same_bytes(tmp_path: Path) -> None:
    args = _write_inputs(tmp_path, _readme_with_markers())
    assert _run(*args).returncode == 0
    first = Path(args[1]).read_bytes()
    assert _run(*args).returncode == 0
    assert Path(args[1]).read_bytes() == first


def test_check_on_stale_readme_fails_and_writes_nothing(tmp_path: Path) -> None:
    args = _write_inputs(tmp_path, _readme_with_markers())
    before = Path(args[1]).read_bytes()
    result = _run("--check", *args)
    assert result.returncode == 1
    assert result.stderr == "README.md is out of date: run make readme\n"
    assert Path(args[1]).read_bytes() == before


@pytest.mark.parametrize(
    ("readme", "problem"),
    [
        ("No markers here\n", "exactly once"),
        (f"{START}\n{END}\n{START}\n{END}\n", "exactly once"),
        (f"{END}\n{START}\n", "end marker comes before start marker"),
    ],
    ids=["no-markers", "markers-twice", "end-before-start"],
)
def test_marker_errors_exit_2(tmp_path: Path, readme: str, problem: str) -> None:
    args = _write_inputs(tmp_path, readme)
    result = _run(*args)
    assert result.returncode == 2
    assert result.stderr.count("\n") == 1
    assert result.stderr.startswith("readme_results: error: ")
    assert problem in result.stderr


def test_missing_power_size_exits_2(tmp_path: Path) -> None:
    args = _write_inputs(tmp_path, _readme_with_markers())
    power = Path(args[5])
    power.write_text(
        POWER_TEXT.replace("| 80 | 3 | 80.0% [77.1%, 82.6%] |\n", ""), encoding="utf-8"
    )
    result = _run(*args)
    assert result.returncode == 2
    assert result.stderr == f"readme_results: error: {power}: no row for 80 cases × 3 trials\n"


@pytest.mark.parametrize(
    ("report", "old", "new", "problem"),
    [
        (3, '"verdict": "INCONCLUSIVE"', '"verdict": "MAYBE"', "unknown verdict 'MAYBE'"),
        (3, '"verdict": "PASS"', '"verdict": "MAYBE"', "unknown verdict 'MAYBE'"),
        (3, '"baseline_records": 6', '"baseline_records": 5', "whole number of trials"),
        (3, '"baseline_cases": 2, ', "", "has no key 'baseline_cases'"),
        (5, "0.4% [0.1%, 1.2%]", "0.4%", "cannot read '0.4%'"),
        (5, "| cases | trials | gate FAIL (95% Wilson) | alpha |", "| a | b | c | d |", "column"),
        (5, "| 40 | 3 | 2.0% [1.4%, 2.8%] | 5.0% |", "| 40 | 3 |", "wrong number of cells"),
        (7, '"agreement_share": 0.9', '"agreement_share": 0.8', "does not match agreement_share"),
        (7, '"kappa": 0.75', '"kappa": null', "kappa is undefined"),
    ],
    ids=[
        "mutant-verdict",
        "comparison-verdict",
        "part-of-a-trial",
        "missing-key",
        "no-interval",
        "missing-column",
        "short-row",
        "agreement-mismatch",
        "undefined-kappa",
    ],
)
def test_report_errors_exit_2(
    tmp_path: Path, report: int, old: str, new: str, problem: str
) -> None:
    args = _write_inputs(tmp_path, _readme_with_markers())
    path = Path(args[report])
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")
    result = _run(*args)
    assert result.returncode == 2, result.stderr
    assert result.stderr.count("\n") == 1
    assert result.stderr.startswith("readme_results: error: ")
    assert problem in result.stderr


def test_missing_report_file_exits_2(tmp_path: Path) -> None:
    args = _write_inputs(tmp_path, _readme_with_markers())
    Path(args[3]).unlink()
    result = _run(*args)
    assert result.returncode == 2
    assert result.stderr.count("\n") == 1
    assert result.stderr.startswith("readme_results: error: cannot read ")


def test_invalid_json_exits_2(tmp_path: Path) -> None:
    args = _write_inputs(tmp_path, _readme_with_markers())
    Path(args[3]).write_text("{", encoding="utf-8")
    result = _run(*args)
    assert result.returncode == 2
    assert result.stderr.count("\n") == 1
    assert result.stderr.startswith("readme_results: error: ")
    assert "is not valid JSON" in result.stderr
