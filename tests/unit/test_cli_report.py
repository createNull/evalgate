"""CLI tests for `evalgate report`: exit codes, error messages, output file and determinism."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Literal

import pytest
from typer.testing import CliRunner, Result

from evalgate.aggregate import aggregate_results
from evalgate.cli import app
from evalgate.contract import SCHEMA_ID, ResultRecord, load_results
from evalgate.report import render_markdown

pytestmark = pytest.mark.unit

runner = CliRunner()

CASES = [f"c{i:02d}" for i in range(10)]


def make_records(
    variant: str, acc: list[bool], *, suite: str = "demo/smoke", trial: int = 0
) -> list[ResultRecord]:
    return [
        ResultRecord(
            schema=SCHEMA_ID,
            run_id=f"{variant}-run",
            suite=suite,
            variant=variant,
            case_id=case,
            trial=trial,
            metrics={"acc": value, "lat": 100.0 + 5 * i},
        )
        for i, (case, value) in enumerate(zip(CASES, acc, strict=True))
    ]


ALL_TRUE = [True] * 10


def write_results(path: Path, records: list[ResultRecord]) -> Path:
    path.write_text("\n".join(r.to_json_line() for r in records) + "\n", encoding="utf-8")
    return path


def assert_error(result: Result) -> None:
    assert result.exit_code == 2
    assert result.stderr.startswith("evalgate: error: ")
    assert result.stdout == ""


def test_success_writes_file_and_prints_same_markdown(tmp_path: Path) -> None:
    results = write_results(tmp_path / "run.jsonl", make_records("cand", ALL_TRUE))
    out = tmp_path / "report.md"
    result = runner.invoke(app, ["report", "--results", str(results), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert result.stderr == ""

    expected = render_markdown(aggregate_results(load_results(results)))
    assert out.read_text(encoding="utf-8") == expected
    assert result.stdout == expected


def test_without_out_prints_report_and_creates_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = write_results(tmp_path / "run.jsonl", make_records("cand", ALL_TRUE))
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    result = runner.invoke(app, ["report", "--results", str(results)])
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("# evalgate report\n")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cwd", "run.jsonl"]
    assert list(cwd.iterdir()) == []


def test_out_file_is_utf8(tmp_path: Path) -> None:
    records = [
        ResultRecord(
            schema=SCHEMA_ID,
            run_id="r",
            suite="suite-é",
            variant="cand",
            case_id=f"cas-é-{i}",
            trial=trial,
            metrics={"acc": trial == 0 or i > 0},
        )
        for i in range(3)
        for trial in range(2)
    ]
    results = write_results(tmp_path / "run.jsonl", records)
    out = tmp_path / "report.md"
    result = runner.invoke(app, ["report", "--results", str(results), "--out", str(out)])
    assert result.exit_code == 0, result.output
    expected = render_markdown(aggregate_results(load_results(results)))
    assert "cas-é-0" in expected  # the flaky case, so the id is in the report
    assert out.read_bytes() == expected.encode("utf-8")


def test_directory_input_renders_every_variant(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    write_results(folder / "a.jsonl", make_records("baseline", ALL_TRUE))
    write_results(folder / "b.jsonl", make_records("candidate", ALL_TRUE))
    result = runner.invoke(app, ["report", "--results", str(folder)])
    assert result.exit_code == 0, result.output
    assert "## Variant: ` baseline `" in result.stdout
    assert "## Variant: ` candidate `" in result.stdout


def test_flaky_case_appears_in_flaky_section(tmp_path: Path) -> None:
    # c00 passes on trial 0 and fails on trial 1: a flaky case.
    records = make_records("cand", ALL_TRUE)
    records += make_records("cand", [False] + [True] * 9, trial=1)
    results = write_results(tmp_path / "run.jsonl", records)
    result = runner.invoke(app, ["report", "--results", str(results)])
    assert result.exit_code == 0, result.output
    flaky_section = result.stdout.split("### Flaky cases", 1)[1]
    assert "c00" in flaky_section.split("\n## ", 1)[0]


def test_missing_results_path_exits_2(tmp_path: Path) -> None:
    assert_error(runner.invoke(app, ["report", "--results", str(tmp_path / "missing.jsonl")]))


def test_invalid_results_line_exits_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("this is not json\n", encoding="utf-8")
    assert_error(runner.invoke(app, ["report", "--results", str(bad)]))


def test_out_in_missing_directory_exits_2_without_traceback(tmp_path: Path) -> None:
    results = write_results(tmp_path / "run.jsonl", make_records("cand", ALL_TRUE))
    out = tmp_path / "no_such_dir" / "report.md"
    result = runner.invoke(app, ["report", "--results", str(results), "--out", str(out)])
    assert_error(result)
    assert "Traceback" not in result.stderr
    assert not out.parent.exists()


def test_missing_results_option_exits_2(tmp_path: Path) -> None:
    result = runner.invoke(app, ["report"])
    assert result.exit_code == 2
    assert "Missing option" in result.stderr


def test_unexpected_error_exits_2_never_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Exit 1 means "the gate blocks this change"; a crash must not look like that.
    results = write_results(tmp_path / "run.jsonl", make_records("cand", ALL_TRUE))
    out = tmp_path / "report.md"
    out.write_text("previous content", encoding="utf-8")

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("evalgate.cli.render_markdown", boom)
    result = runner.invoke(app, ["report", "--results", str(results), "--out", str(out)])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "Traceback" in result.stderr
    assert result.stderr.rstrip().endswith("evalgate: error: internal error: RuntimeError: boom")
    assert out.read_text(encoding="utf-8") == "previous content"


def test_non_ascii_ids_on_a_cp1252_stdout(tmp_path: Path) -> None:
    # Windows CI pipes stdout as cp1252; printing non-ASCII ids there must not crash.
    records = [
        ResultRecord(
            schema=SCHEMA_ID,
            run_id="r",
            suite="测试",
            variant="cand",
            case_id=f"用例{i}",
            trial=0,
            metrics={"acc": True, "lat": 100.0},
        )
        for i in range(3)
    ]
    results = write_results(tmp_path / "r.jsonl", records)
    code = f"from evalgate.cli import app; app({['report', '--results', str(results)]!r})"
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, check=False)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert "测试" in proc.stdout.decode("utf-8")


def test_same_inputs_give_byte_identical_outputs_across_hash_seeds(tmp_path: Path) -> None:
    records = make_records("cand", ALL_TRUE) + make_records("cand", [False] * 10, trial=1)
    results = write_results(tmp_path / "run.jsonl", records)
    outs: list[bytes] = []
    for seed in ("0", "1"):
        out = tmp_path / f"out-{seed}.md"
        argv = ["report", "--results", str(results), "--out", str(out)]
        code = f"from evalgate.cli import app; app({argv!r})"
        env = {**os.environ, "PYTHONHASHSEED": seed}
        proc = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, env=env, check=False
        )
        assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
        outs.append(out.read_bytes())
    assert outs[0] == outs[1]


def run_with_closed_pipe(
    argv: list[str], *, closed: Literal["stdout", "stderr"]
) -> subprocess.CompletedProcess[bytes]:
    """Run the CLI in a child whose stdout or stderr is a pipe with no reader.

    The read end is closed before the child starts, so every write to that stream fails
    with EPIPE: deterministic, unlike `| head`, which depends on timing.
    """
    read_end, write_end = os.pipe()
    os.close(read_end)
    streams = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, closed: write_end}
    code = f"from evalgate.cli import app; app({argv!r})"
    try:
        return subprocess.run(
            [sys.executable, "-c", code],
            stdout=streams["stdout"],
            stderr=streams["stderr"],
            check=False,
        )
    finally:
        os.close(write_end)


def test_closed_stdout_exits_0_and_writes_the_full_out_file(tmp_path: Path) -> None:
    # A reader that stops early (`| head`) is not an error.
    results = write_results(tmp_path / "run.jsonl", make_records("cand", ALL_TRUE))
    out = tmp_path / "report.md"
    argv = ["report", "--results", str(results), "--out", str(out)]
    proc = run_with_closed_pipe(argv, closed="stdout")
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert b"Exception ignored" not in proc.stderr
    assert proc.stderr == b""
    expected = render_markdown(aggregate_results(load_results(results)))
    assert out.read_text(encoding="utf-8") == expected


def test_error_with_closed_stderr_exits_2(tmp_path: Path) -> None:
    # `2>&1 | true`: failing to print the error message must not change exit 2.
    argv = ["report", "--results", str(tmp_path / "missing.jsonl")]
    proc = run_with_closed_pipe(argv, closed="stderr")
    assert proc.returncode == 2
    assert proc.stdout == b""
