"""Loader behaviour: files, directories, line numbers, duplicates and error formatting."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from evalgate.contract import (
    SCHEMA_ID,
    ResultRecord,
    ResultsValidationError,
    ValidationIssue,
    load_results,
)


def rec(variant: str = "base", case_id: str = "c1", trial: int = 0, **extra: Any) -> str:
    data: dict[str, Any] = {
        "schema": "evalgate.results/v1",
        "run_id": "r",
        "suite": "s",
        "variant": variant,
        "case_id": case_id,
        "trial": trial,
        "metrics": {"passed": True},
        **extra,
    }
    return json.dumps(data)


def write(path: Path, *lines: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def issues_of(path: Path) -> list[ValidationIssue]:
    with pytest.raises(ResultsValidationError) as info:
        load_results(path)
    return info.value.issues


@pytest.mark.unit
def test_loads_single_file_in_line_order(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec(case_id="x"), rec(case_id="y"))
    assert [r.case_id for r in load_results(file)] == ["x", "y"]


@pytest.mark.unit
def test_directory_loads_sorted_and_not_recursive(tmp_path: Path) -> None:
    write(tmp_path / "b.jsonl", rec(case_id="from_b"))
    write(tmp_path / "a.jsonl", rec(case_id="from_a"))
    write(tmp_path / "notes.txt", "not json")
    write(tmp_path / "nested" / "c.jsonl", rec(case_id="nested"))
    assert [r.case_id for r in load_results(tmp_path)] == ["from_a", "from_b"]


@pytest.mark.unit
def test_blank_lines_skipped_but_counted(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec(), "", "   \t", "{bad")
    (issue,) = issues_of(file)
    assert (issue.path, issue.line) == (file, 4)
    assert "invalid JSON" in issue.message


@pytest.mark.unit
@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_standard_json_constants_rejected(tmp_path: Path, constant: str) -> None:
    line = rec().replace('"passed": true', f'"passed": {constant}')
    file = write(tmp_path / "a.jsonl", line)
    (issue,) = issues_of(file)
    assert issue.line == 1
    assert constant in issue.message


@pytest.mark.unit
def test_overflowing_number_rejected(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec().replace('"passed": true', '"passed": 1e999'))
    (issue,) = issues_of(file)
    assert issue.line == 1


@pytest.mark.unit
def test_non_object_line_rejected(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", "[1, 2]")
    (issue,) = issues_of(file)
    assert (issue.line, issue.message) == (1, "expected a JSON object")


@pytest.mark.unit
def test_model_errors_name_the_field(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec().replace('"passed": true', '"passed": "yes"'))
    (issue,) = issues_of(file)
    assert issue.message.startswith("metrics.passed: ")


@pytest.mark.unit
def test_duplicate_within_a_file_names_both_locations(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec(), "", rec())
    (issue,) = issues_of(file)
    assert issue.line == 3
    assert f"first seen at {file}:1" in issue.message


@pytest.mark.unit
def test_duplicate_across_files_names_both_locations(tmp_path: Path) -> None:
    first = write(tmp_path / "a.jsonl", rec(case_id="z"), rec())
    second = write(tmp_path / "b.jsonl", rec())
    (issue,) = issues_of(tmp_path)
    assert (issue.path, issue.line) == (second, 1)
    assert f"first seen at {first}:2" in issue.message


@pytest.mark.unit
def test_same_case_with_other_trial_or_variant_is_not_duplicate(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec(), rec(trial=1), rec(variant="cand"))
    assert len(load_results(file)) == 3


@pytest.mark.unit
def test_all_issues_across_files_are_reported(tmp_path: Path) -> None:
    a = write(tmp_path / "a.jsonl", "{bad", rec())
    b = write(tmp_path / "b.jsonl", rec(), "[]")
    got = [(i.path, i.line) for i in issues_of(tmp_path)]
    assert got == [(a, 1), (b, 1), (b, 2)]


@pytest.mark.unit
def test_invalid_utf8_is_a_file_level_issue(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    file.write_bytes(b"\xff\xfe\n")
    (issue,) = issues_of(file)
    assert issue.line is None
    assert "UTF-8" in issue.message


@pytest.mark.unit
def test_file_level_errors(tmp_path: Path) -> None:
    missing = tmp_path / "nope.jsonl"
    assert issues_of(missing)[0].message == "path does not exist"

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert issues_of(empty_dir)[0].message == "directory contains no .jsonl files"

    text_file = write(tmp_path / "a.txt", rec())
    assert issues_of(text_file)[0].message == "not a .jsonl file"

    blank = write(tmp_path / "blank.jsonl", "", "  ")
    (issue,) = issues_of(blank)
    assert (issue.path, issue.line, issue.message) == (blank, None, "no results found")


@pytest.mark.unit
def test_error_string_format(tmp_path: Path) -> None:
    a = write(tmp_path / "a.jsonl", "[1]")
    missing = tmp_path / "nope.jsonl"
    with pytest.raises(ResultsValidationError) as info:
        load_results(a)
    assert str(info.value) == f"{a}:1: expected a JSON object"
    assert isinstance(info.value, ValueError)
    with pytest.raises(ResultsValidationError) as info:
        load_results(missing)
    assert str(info.value) == f"{missing}: path does not exist"


@pytest.mark.unit
def test_record_written_with_to_json_line_loads_back(tmp_path: Path) -> None:
    # Asserts: the writer path round-trips, keeping a null metric, int/float types and a
    # datetime, with unset optional fields left out.
    record = ResultRecord(
        schema=SCHEMA_ID,
        run_id="r",
        suite="s",
        variant="base",
        case_id="c1",
        trial=0,
        started_at=datetime(2026, 3, 4, 5, 6, 7, 123456, tzinfo=UTC),
        metrics={"passed": True, "score": 0.5, "n": 3, "skipped": None},
    )
    line = record.to_json_line()
    assert '"schema":' in line
    assert "git_sha" not in line
    file = write(tmp_path / "a.jsonl", line)
    assert load_results(file) == [record]


@pytest.mark.unit
def test_byte_order_mark_is_accepted(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    file.write_bytes(b"\xef\xbb\xbf" + rec().encode() + b"\n")
    assert len(load_results(file)) == 1


@pytest.mark.unit
def test_lone_carriage_return_does_not_split_a_line(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    file.write_bytes(rec().replace(", ", ",\r", 1).encode() + b"\n")
    assert len(load_results(file)) == 1


@pytest.mark.unit
def test_deeply_nested_json_is_reported_with_its_line(tmp_path: Path) -> None:
    deep = '{"a": ' * 100_000 + "1" + "}" * 100_000
    file = write(tmp_path / "a.jsonl", rec(), deep)
    (issue,) = issues_of(file)
    assert (issue.line, issue.message) == (2, "invalid JSON: nested too deeply")


@pytest.mark.unit
def test_hidden_files_in_a_directory_are_skipped(tmp_path: Path) -> None:
    write(tmp_path / "a.jsonl", rec())
    (tmp_path / "._a.jsonl").write_bytes(b"\x00\x05\x16\x07")
    assert len(load_results(tmp_path)) == 1
