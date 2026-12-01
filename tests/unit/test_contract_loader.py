"""Loader behaviour: files, directories, line numbers, duplicates and error formatting."""

import json
import re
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
from evalgate.contract.loader import MAX_ISSUES_SHOWN, MAX_MESSAGE_CHARS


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
    assert issue.message.startswith(f"duplicate of {file}:1 ")


@pytest.mark.unit
def test_duplicate_across_files_names_both_locations(tmp_path: Path) -> None:
    first = write(tmp_path / "a.jsonl", rec(case_id="z"), rec())
    second = write(tmp_path / "b.jsonl", rec())
    (issue,) = issues_of(tmp_path)
    assert (issue.path, issue.line) == (second, 1)
    assert issue.message.startswith(f"duplicate of {first}:2 ")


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
def test_invalid_utf8_is_a_line_level_issue_and_loading_continues(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    file.write_bytes(rec().encode() + b"\n" + b'{"x": "\xff"}\n' + b"{bad\n")
    first, second = issues_of(file)
    assert (first.line, second.line) == (2, 3)
    assert "UTF-8" in first.message
    assert "invalid JSON" in second.message


@pytest.mark.unit
def test_message_is_truncated_with_suffix(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec(metrics={"K" * 10_000: 1}))
    (issue,) = issues_of(file)
    assert issue.message.endswith("more characters)")
    match = re.search(r"… \((\d+) more characters\)$", issue.message)
    assert match is not None
    dropped = int(match.group(1))
    assert len(issue.message) == MAX_MESSAGE_CHARS + len(f"… ({dropped} more characters)")
    assert dropped > 0


@pytest.mark.unit
def test_duplicate_message_is_truncated(tmp_path: Path) -> None:
    long = "v" * 10_000
    file = write(tmp_path / "a.jsonl", rec(variant=long), rec(variant=long))
    (issue,) = issues_of(file)
    assert issue.line == 2
    # The first location survives truncation because it comes first.
    assert issue.message.startswith(f"duplicate of {file}:1 (variant=")
    assert issue.message.endswith("more characters)")


@pytest.mark.unit
def test_short_message_is_unchanged(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", "[1]")
    (issue,) = issues_of(file)
    assert issue.message == "expected a JSON object"


@pytest.mark.unit
def test_exception_text_lists_at_most_max_issues(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", *["[1]"] * 150)
    with pytest.raises(ResultsValidationError) as info:
        load_results(file)
    error = info.value
    assert len(error.issues) == 150
    lines = str(error).split("\n")
    assert len(lines) == MAX_ISSUES_SHOWN + 1
    assert lines[:MAX_ISSUES_SHOWN] == [str(i) for i in error.issues[:MAX_ISSUES_SHOWN]]
    assert lines[-1] == "… and 50 more issues"


@pytest.mark.unit
def test_exception_text_has_no_extra_line_at_exactly_max_issues(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", *["[1]"] * MAX_ISSUES_SHOWN)
    with pytest.raises(ResultsValidationError) as info:
        load_results(file)
    lines = str(info.value).split("\n")
    assert len(lines) == MAX_ISSUES_SHOWN
    assert all("more issues" not in line for line in lines)


@pytest.mark.unit
def test_file_is_not_read_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = write(tmp_path / "a.jsonl", rec(case_id="x"), rec(case_id="y"), rec(case_id="z"))

    def forbidden(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("whole-file read")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(Path, "read_text", forbidden)
    assert len(load_results(file)) == 3


@pytest.mark.unit
def test_byte_order_mark_only_stripped_at_file_start(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    file.write_bytes(b"\xef\xbb\xbf" + rec().encode() + b"\n\xef\xbb\xbf" + rec().encode() + b"\n")
    (issue,) = issues_of(file)
    assert issue.line == 2
    assert "invalid JSON" in issue.message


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


@pytest.mark.unit
def test_json_error_column_is_right_on_a_line_that_is_not_the_last(tmp_path: Path) -> None:
    # The line ends in "\n" (another line follows); the column must still be 8, not 1.
    file = write(tmp_path / "a.jsonl", '{"a": 1', rec())
    (issue,) = issues_of(file)
    assert issue.line == 1
    assert issue.message == "invalid JSON: Expecting ',' delimiter (column 8)"


@pytest.mark.unit
def test_utf16_file_is_one_file_level_issue(tmp_path: Path) -> None:
    file = tmp_path / "a.jsonl"
    file.write_bytes((rec() + "\n" + rec(case_id="c2") + "\n").encode("utf-16"))
    (issue,) = issues_of(file)
    assert (issue.line, issue.message) == (None, "file is UTF-16 encoded; results must be UTF-8")


@pytest.mark.unit
def test_unreadable_file_is_a_file_level_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = write(tmp_path / "a.jsonl", rec())

    def denied(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "open", denied)
    (issue,) = issues_of(file)
    assert (issue.line, issue.message) == (None, "cannot read file: denied")


@pytest.mark.unit
def test_newline_in_a_message_cannot_fake_extra_issue_lines(tmp_path: Path) -> None:
    file = write(tmp_path / "a.jsonl", rec(metrics={"a\n/x/evil.jsonl:1: fake": 1}))
    with pytest.raises(ResultsValidationError) as info:
        load_results(file)
    (issue,) = info.value.issues
    assert "\n" not in issue.message
    assert len(str(info.value).split("\n")) == 1
