"""CLI tests for `evalgate gate`: every exit code, error message and output file."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner, Result

from evalgate.aggregate import aggregate_results
from evalgate.cli import app
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.gate import evaluate_gate, load_policy
from evalgate.report import render_gate_json, render_gate_markdown

pytestmark = pytest.mark.unit

runner = CliRunner()

CASES = [f"c{i:02d}" for i in range(10)]


def make_records(variant: str, acc: list[bool], *, suite: str = "demo/smoke") -> list[ResultRecord]:
    return [
        ResultRecord(
            schema=SCHEMA_ID,
            run_id=f"{variant}-run",
            suite=suite,
            variant=variant,
            case_id=case,
            trial=0,
            metrics={"acc": value, "lat": 100.0},
        )
        for case, value in zip(CASES, acc, strict=True)
    ]


ALL_TRUE = [True] * 10
HALF_FAILING = [True] * 5 + [False] * 5


def write_results(path: Path, records: list[ResultRecord]) -> Path:
    path.write_text("\n".join(r.to_json_line() for r in records) + "\n", encoding="utf-8")
    return path


def write_policy(path: Path, *, on_inconclusive: str = "warn", min_cases: int = 2) -> Path:
    data = {
        "schema": "evalgate.policy/v1",
        "alpha": 0.05,
        "bootstrap_resamples": 200,
        "seed": 1,
        "min_trials": 1,
        "min_cases": min_cases,
        "on_inconclusive": on_inconclusive,
        "primary_metric": "acc",
        "metrics": {
            "acc": {"kind": "proportion", "direction": "higher", "min_effect": 0.05},
            "lat": {"kind": "continuous", "direction": "lower", "max_regression_pct": 25},
        },
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def gate_args(baseline: Path, candidate: Path, policy: Path, *extra: str) -> list[str]:
    return [
        "gate",
        "--baseline",
        str(baseline),
        "--candidate",
        str(candidate),
        "--policy",
        str(policy),
        *extra,
    ]


def setup_files(
    tmp_path: Path,
    *,
    candidate_acc: list[bool],
    on_inconclusive: str = "warn",
    min_cases: int = 2,
) -> tuple[Path, Path, Path]:
    baseline = write_results(tmp_path / "base.jsonl", make_records("base", ALL_TRUE))
    candidate = write_results(tmp_path / "cand.jsonl", make_records("cand", candidate_acc))
    policy = write_policy(
        tmp_path / "policy.yaml", on_inconclusive=on_inconclusive, min_cases=min_cases
    )
    return baseline, candidate, policy


def assert_error(result: Result) -> None:
    assert result.exit_code == 2
    assert result.stderr.startswith("evalgate: error: ")
    assert result.stdout == ""


@pytest.mark.parametrize(
    ("candidate_acc", "on_inconclusive", "min_cases", "exit_code", "verdict"),
    [
        (ALL_TRUE, "warn", 2, 0, "PASS"),
        (ALL_TRUE, "warn", 20, 0, "INCONCLUSIVE"),
        (HALF_FAILING, "warn", 2, 1, "FAIL"),
        (ALL_TRUE, "fail", 20, 1, "INCONCLUSIVE"),
    ],
)
def test_exit_codes_for_verdicts(
    tmp_path: Path,
    candidate_acc: list[bool],
    on_inconclusive: str,
    min_cases: int,
    exit_code: int,
    verdict: str,
) -> None:
    baseline, candidate, policy = setup_files(
        tmp_path,
        candidate_acc=candidate_acc,
        on_inconclusive=on_inconclusive,
        min_cases=min_cases,
    )
    result = runner.invoke(app, gate_args(baseline, candidate, policy))
    assert result.exit_code == exit_code, result.output
    assert result.stdout.startswith(f"# evalgate gate: {verdict}\n")
    assert result.stderr == ""


def test_invalid_policy_file_exits_2(tmp_path: Path) -> None:
    baseline, candidate, _ = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    bad_policy = tmp_path / "bad.yaml"
    bad_policy.write_text("schema: [unclosed\n", encoding="utf-8")
    assert_error(runner.invoke(app, gate_args(baseline, candidate, bad_policy)))


def test_missing_policy_file_exits_2(tmp_path: Path) -> None:
    baseline, candidate, _ = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    missing = tmp_path / "missing.yaml"
    assert_error(runner.invoke(app, gate_args(baseline, candidate, missing)))


def test_invalid_results_line_exits_2(tmp_path: Path) -> None:
    baseline, _, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    bad = tmp_path / "bad.jsonl"
    bad.write_text("this is not json\n", encoding="utf-8")
    assert_error(runner.invoke(app, gate_args(baseline, bad, policy)))


def test_missing_results_path_exits_2(tmp_path: Path) -> None:
    baseline, _, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    missing = tmp_path / "missing.jsonl"
    assert_error(runner.invoke(app, gate_args(baseline, missing, policy)))


def test_results_file_with_two_variants_exits_2(tmp_path: Path) -> None:
    _, candidate, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    two_variants = write_results(
        tmp_path / "two.jsonl",
        make_records("base", ALL_TRUE) + make_records("cand", ALL_TRUE),
    )
    result = runner.invoke(app, gate_args(two_variants, candidate, policy))
    assert_error(result)
    # Names are quoted (repr), so a name with a newline can't break the error line.
    assert "must contain exactly one variant, found 2: 'base', 'cand'" in result.stderr


def test_suite_mismatch_exits_2(tmp_path: Path) -> None:
    baseline, _, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    other_suite = write_results(
        tmp_path / "other.jsonl", make_records("cand", ALL_TRUE, suite="other/suite")
    )
    assert_error(runner.invoke(app, gate_args(baseline, other_suite, policy)))


def test_unwritable_report_path_exits_2(tmp_path: Path) -> None:
    baseline, candidate, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    directory = tmp_path / "is_a_directory"
    directory.mkdir()
    result = runner.invoke(app, gate_args(baseline, candidate, policy, "--report", str(directory)))
    assert_error(result)


def test_missing_required_option_exits_2(tmp_path: Path) -> None:
    baseline, candidate, _ = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    result = runner.invoke(
        app, ["gate", "--baseline", str(baseline), "--candidate", str(candidate)]
    )
    assert result.exit_code == 2
    assert "Missing option" in result.stderr


def test_report_and_json_files_match_renderers(tmp_path: Path) -> None:
    baseline, candidate, policy = setup_files(tmp_path, candidate_acc=HALF_FAILING)
    report = tmp_path / "out.md"
    json_out = tmp_path / "out.json"
    result = runner.invoke(
        app,
        gate_args(baseline, candidate, policy, "--report", str(report), "--json", str(json_out)),
    )
    assert result.exit_code == 1, result.output

    aggregation = aggregate_results(
        make_records("base", ALL_TRUE) + make_records("cand", HALF_FAILING)
    )
    variants = {v.variant: v for v in aggregation.variants}
    expected = evaluate_gate(load_policy(policy), variants["base"], variants["cand"])
    assert report.read_text(encoding="utf-8") == render_gate_markdown(expected)
    assert json_out.read_text(encoding="utf-8") == render_gate_json(expected)
    assert result.stdout == render_gate_markdown(expected)


def test_seed_option_overrides_policy_seed_in_json(tmp_path: Path) -> None:
    baseline, candidate, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)
    json_out = tmp_path / "out.json"
    result = runner.invoke(
        app, gate_args(baseline, candidate, policy, "--json", str(json_out), "--seed", "99")
    )
    assert result.exit_code == 0, result.output
    assert '"seed": 99' in json_out.read_text(encoding="utf-8")


def test_unexpected_error_exits_2_never_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Exit 1 means "the gate blocks this change"; a crash must not look like that.
    baseline, candidate, policy = setup_files(tmp_path, candidate_acc=ALL_TRUE)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("evalgate.cli.evaluate_gate", boom)
    result = runner.invoke(app, gate_args(baseline, candidate, policy))
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "Traceback" in result.stderr
    assert result.stderr.rstrip().endswith("evalgate: error: internal error: RuntimeError: boom")


def test_non_ascii_ids_on_a_cp1252_stdout(tmp_path: Path) -> None:
    # Windows CI pipes stdout as cp1252; printing 测试 there used to crash with exit 1.
    def recs(variant: str) -> list[ResultRecord]:
        return [
            ResultRecord(
                schema=SCHEMA_ID,
                run_id="r",
                suite="测试",
                variant=variant,
                case_id=f"用例{i}",
                trial=0,
                metrics={"acc": True, "lat": 100.0},
            )
            for i in range(3)
        ]

    baseline = write_results(tmp_path / "b.jsonl", recs("base"))
    candidate = write_results(tmp_path / "c.jsonl", recs("cand"))
    policy = write_policy(tmp_path / "p.yaml")
    code = f"from evalgate.cli import app; app({gate_args(baseline, candidate, policy)!r})"
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, check=False)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert "测试" in proc.stdout.decode("utf-8")


def test_seed_changes_only_the_bootstrap_and_repeats_exactly(tmp_path: Path) -> None:
    # Varying latency so the ratio bootstrap really runs (constant values take a shortcut).
    def lat_records(variant: str, scale: float) -> list[ResultRecord]:
        return [
            ResultRecord(
                schema=SCHEMA_ID,
                run_id="r",
                suite="demo/smoke",
                variant=variant,
                case_id=case,
                trial=0,
                metrics={"acc": True, "lat": (100.0 + 7 * i) * scale},
            )
            for i, case in enumerate(CASES)
        ]

    baseline = write_results(tmp_path / "b.jsonl", lat_records("base", 1.0))
    candidate = write_results(tmp_path / "c.jsonl", lat_records("cand", 1.1))
    policy = write_policy(tmp_path / "p.yaml")
    outs: list[str] = []
    for seed in ("5", "5", "6"):
        out = tmp_path / f"out-{len(outs)}.json"
        args = gate_args(baseline, candidate, policy, "--json", str(out), "--seed", seed)
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        outs.append(out.read_text(encoding="utf-8"))
    assert outs[0] == outs[1]
    assert outs[0] != outs[2]
    assert '"seed": 5' in outs[0] and '"seed": 6' in outs[2]
