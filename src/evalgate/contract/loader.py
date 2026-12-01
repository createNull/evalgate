"""Read and validate results JSONL files, reporting every problem with file and line."""

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from pydantic import ValidationError

from evalgate.contract.model import ResultRecord


@dataclass(frozen=True)
class ValidationIssue:
    """One problem found while loading results. `line` is None for file-level problems."""

    path: Path
    line: int | None
    message: str

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line is not None else f"{self.path}"
        return f"{where}: {self.message}"


class ResultsValidationError(ValueError):
    """Raised once, after all files were read, carrying every issue found."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        super().__init__("\n".join(str(issue) for issue in issues))


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")


def _parse_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"number {text} is out of range")
    return value


def _format_pydantic_error(error: ValidationError) -> str:
    parts = []
    for item in error.errors(include_url=False):
        loc = ".".join(str(part) for part in item["loc"])
        parts.append(f"{loc}: {item['msg']}" if loc else item["msg"])
    return "; ".join(parts)


def _parse_line(text: str) -> ResultRecord:
    """Parse one JSONL line. Raises ValueError (message is the issue text)."""
    try:
        data = json.loads(text, parse_constant=_reject_constant, parse_float=_parse_float)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg} (column {exc.colno})") from exc
    except ValueError as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    except RecursionError as exc:
        raise ValueError("invalid JSON: nested too deeply") from exc
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    try:
        return ResultRecord.model_validate(data)
    except ValidationError as exc:
        raise ValueError(_format_pydantic_error(exc)) from exc


def _discover_files(path: Path) -> list[Path] | ValidationIssue:
    if not path.exists():
        return ValidationIssue(path, None, "path does not exist")
    if path.is_dir():
        # Hidden files (e.g. macOS "._x.jsonl" metadata files) are skipped.
        files = sorted(
            p
            for p in path.iterdir()
            if p.is_file() and p.suffix == ".jsonl" and not p.name.startswith(".")
        )
        if not files:
            return ValidationIssue(path, None, "directory contains no .jsonl files")
        return files
    if path.suffix != ".jsonl":
        return ValidationIssue(path, None, "not a .jsonl file")
    return [path]


def _iter_lines(path: Path) -> Iterator[tuple[int, str]]:
    # Decode the bytes directly: Path.read_text() would turn a lone "\r" into a line
    # break. Split on "\n" only: str.splitlines() would also split on U+2028 and similar,
    # which are legal inside JSON strings. "utf-8-sig" drops a leading byte-order mark.
    content = path.read_bytes().decode("utf-8-sig")
    for number, text in enumerate(content.split("\n"), start=1):
        if text.strip():
            yield number, text


def load_results(path: Path) -> list[ResultRecord]:
    """Load a `.jsonl` file, or every `*.jsonl` directly inside a directory (sorted by name,
    hidden files skipped).

    Raises ResultsValidationError listing every problem found; never stops at the first.
    """
    found = _discover_files(path)
    if isinstance(found, ValidationIssue):
        raise ResultsValidationError([found])

    records: list[ResultRecord] = []
    issues: list[ValidationIssue] = []
    seen: dict[tuple[str, str, int], tuple[Path, int]] = {}
    for file in found:
        try:
            lines = list(_iter_lines(file))
        except (OSError, UnicodeDecodeError) as exc:
            issues.append(ValidationIssue(file, None, f"cannot read file as UTF-8: {exc}"))
            continue
        for number, text in lines:
            try:
                record = _parse_line(text)
            except ValueError as exc:
                issues.append(ValidationIssue(file, number, str(exc)))
                continue
            key = (record.variant, record.case_id, record.trial)
            if key in seen:
                first_path, first_line = seen[key]
                issues.append(
                    ValidationIssue(
                        file,
                        number,
                        f"duplicate (variant={key[0]!r}, case_id={key[1]!r}, trial={key[2]}); "
                        f"first seen at {first_path}:{first_line}",
                    )
                )
                continue
            seen[key] = (file, number)
            records.append(record)

    if not issues and not records:
        issues.append(ValidationIssue(path, None, "no results found"))
    if issues:
        raise ResultsValidationError(issues)
    return records
