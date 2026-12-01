"""Read and validate results JSONL files, reporting every problem with file and line."""

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from pydantic import ValidationError

from evalgate.contract.model import ResultRecord

MAX_MESSAGE_CHARS = 300
MAX_ISSUES_SHOWN = 100
_BOM = b"\xef\xbb\xbf"
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


class _NotUtf8FileError(Exception):
    """The whole file is in another encoding; reported once at file level."""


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
        shown = [str(issue) for issue in issues[:MAX_ISSUES_SHOWN]]
        if len(issues) > MAX_ISSUES_SHOWN:
            shown.append(f"… and {len(issues) - MAX_ISSUES_SHOWN} more issues")
        super().__init__("\n".join(shown))


def _issue(path: Path, line: int | None, message: str) -> ValidationIssue:
    """The only way the loader creates an issue: one line per issue, length capped."""
    # A newline inside a message (e.g. from a metric key) would print fake "path:line:" lines.
    message = message.replace("\r", "\\r").replace("\n", "\\n")
    if len(message) > MAX_MESSAGE_CHARS:
        dropped = len(message) - MAX_MESSAGE_CHARS
        message = f"{message[:MAX_MESSAGE_CHARS]}… ({dropped} more characters)"
    return ValidationIssue(path, line, message)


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
        return _issue(path, None, "path does not exist")
    if path.is_dir():
        # Hidden files (e.g. macOS "._x.jsonl" metadata files) are skipped.
        files = sorted(
            p
            for p in path.iterdir()
            if p.is_file() and p.suffix == ".jsonl" and not p.name.startswith(".")
        )
        if not files:
            return _issue(path, None, "directory contains no .jsonl files")
        return files
    if path.suffix != ".jsonl":
        return _issue(path, None, "not a .jsonl file")
    return [path]


def _iter_lines(path: Path) -> Iterator[tuple[int, str | UnicodeDecodeError]]:
    # Stream the file in binary mode: iteration splits on b"\n" only, so a lone "\r" (which
    # Path.read_text() would treat as a line break) and U+2028 (which str.splitlines()
    # would split on) stay inside the line; both are legal inside JSON strings. Each line
    # is decoded on its own as strict UTF-8, so a bad line is reported at its number and
    # the next lines are still read. A leading byte-order mark is dropped from line 1 only.
    # The trailing "\n" is dropped before parsing: json would count columns after it.
    with path.open("rb") as handle:
        for number, raw in enumerate(handle, start=1):
            if number == 1:
                if raw.startswith(_UTF16_BOMS):
                    raise _NotUtf8FileError("file is UTF-16 encoded; results must be UTF-8")
                if raw.startswith(_BOM):
                    raw = raw[len(_BOM) :]
            if raw.endswith(b"\n"):
                raw = raw[:-1]
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                yield number, exc
                continue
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
            for number, text in _iter_lines(file):
                if isinstance(text, UnicodeDecodeError):
                    issues.append(_issue(file, number, f"not valid UTF-8 (byte {text.start + 1})"))
                    continue
                try:
                    record = _parse_line(text)
                except ValueError as exc:
                    issues.append(_issue(file, number, str(exc)))
                    continue
                key = (record.variant, record.case_id, record.trial)
                if key in seen:
                    first_path, first_line = seen[key]
                    issues.append(
                        _issue(
                            file,
                            number,
                            # Location first, so truncation can't cut it off.
                            f"duplicate of {first_path}:{first_line} (variant={key[0]!r}, "
                            f"case_id={key[1]!r}, trial={key[2]})",
                        )
                    )
                    continue
                seen[key] = (file, number)
                records.append(record)
        except OSError as exc:
            issues.append(_issue(file, None, f"cannot read file: {exc}"))
        except _NotUtf8FileError as exc:
            issues.append(_issue(file, None, str(exc)))

    if not issues and not records:
        issues.append(_issue(path, None, "no results found"))
    if issues:
        raise ResultsValidationError(issues)
    return records
