"""Fill the results tables in README.md from the committed reports.

Run `make readme`. With --check nothing is written: the script exits 1 if the block is stale.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
START_MARKER = "<!-- results:start: written by `make readme`, don't edit by hand -->"
END_MARKER = "<!-- results:end -->"
VERDICTS = ("FAIL", "INCONCLUSIVE", "PASS")
# (points, delta, cases, trials): the power-study rows shown in the README.
POWER_ROWS = (
    ("5", "0.05", 80, 3),
    ("10", "0.1", 20, 3),
    ("10", "0.1", 80, 3),
    ("20", "0.2", 20, 3),
    ("20", "0.2", 80, 3),
)
TABLE1 = "## Table 1: false alarms (delta = 0)"
FALSE_ALARM_COLUMNS = ("cases", "trials", "gate FAIL (95% Wilson)", "alpha")
DELTA_COLUMNS = ("cases", "trials", "gate FAIL (95% Wilson)")
REPETITIONS = re.compile(r"^- Repetitions per cell \(R\): (\d+)$", re.MULTILINE)
PERCENT_INTERVAL = re.compile(r"^([\d.]+)% \[([\d.]+)%, ([\d.]+)%\]$")


class ReadmeError(Exception):
    """A bad input or README; reported as one line on stderr."""


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise ReadmeError(f"cannot read {path}: {err}") from err


def _load_json(path: Path) -> Any:
    try:
        return json.loads(_read(path))
    except json.JSONDecodeError as err:
        raise ReadmeError(f"{path} is not valid JSON: {err.msg}") from err


def _field(obj: Any, key: str, path: Path) -> Any:
    if not isinstance(obj, dict) or key not in obj:
        raise ReadmeError(f"{path} has no key '{key}'")
    return obj[key]


def _verdict(obj: Any, path: Path) -> str:
    verdict = _field(obj, "verdict", path)
    if verdict not in VERDICTS:
        raise ReadmeError(f"{path}: unknown verdict {verdict!r}")
    return str(verdict)


def _code_list(names: list[str]) -> str:
    return ", ".join(f"`{name}`" for name in names) if names else "–"


def _mutation_section(path: Path) -> str:
    report = _load_json(path)
    cases = int(_field(report, "baseline_cases", path))
    records = int(_field(report, "baseline_records", path))
    if cases <= 0 or records % cases != 0:
        raise ReadmeError(f"{path}: baseline_records is not a whole number of trials per case")
    trials = records // cases
    rows = ["| Change | Verdict | Fails on |", "|---|---|---|"]
    for mutant in _field(report, "mutants", path):
        change = f"`{_field(mutant, 'variant', path)}`: {_field(mutant, 'description', path)}"
        failing = [str(m) for m in _field(mutant, "failing_metrics", path)]
        verdict = _verdict(mutant, path)
        escaped = change.replace("|", "\\|")
        rows.append(f"| {escaped} | {verdict} | {_code_list(failing)} |")
    comparisons = _field(report, "comparisons", path)
    counts = Counter(_verdict(c, path) for c in comparisons)
    parts = [f"{counts[v]} {v}" for v in VERDICTS if counts[v]]
    failing_all = sorted({str(m) for c in comparisons for m in _field(c, "failing_metrics", path)})
    unchanged = f"nothing ({len(comparisons)} comparisons of unchanged runs)"
    rows.append(f"| {unchanged} | {', '.join(parts)} | {_code_list(failing_all)} |")
    intro = (
        f"**A real LLM component** ([mutation study](docs/mutation-study/README.md), "
        f"{cases} cases × {trials} trials):"
    )
    return "\n\n".join([intro, "\n".join(rows)])


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _power_table(
    path: Path, text: str, heading: str, columns: tuple[str, ...]
) -> list[dict[str, str]]:
    lines = text.split("\n")
    if heading not in lines:
        raise ReadmeError(f"{path} has no section '{heading}'")
    block: list[str] = []
    for line in lines[lines.index(heading) + 1 :]:
        if line.startswith("|"):
            block.append(line)
        elif block:
            break
    if len(block) < 3:
        raise ReadmeError(f"{path}: the table under '{heading}' has no rows")
    header = _cells(block[0])
    for column in columns:
        if column not in header:
            raise ReadmeError(f"{path}: '{heading}' has no column '{column}'")
    rows: list[dict[str, str]] = []
    for line in block[2:]:
        cells = _cells(line)
        if len(cells) != len(header):
            raise ReadmeError(f"{path}: a row under '{heading}' has the wrong number of cells")
        rows.append(dict(zip(header, cells, strict=True)))
    return rows


def _interval(cell: str, path: Path) -> tuple[str, str, str]:
    match = PERCENT_INTERVAL.match(cell)
    if match is None:
        raise ReadmeError(f"{path}: cannot read '{cell}' as 'rate% [low%, high%]'")
    return match.group(1), match.group(2), match.group(3)


def _size_row(rows: list[dict[str, str]], cases: int, trials: int, path: Path) -> dict[str, str]:
    for row in rows:
        if row["cases"] == str(cases) and row["trials"] == str(trials):
            return row
    raise ReadmeError(f"{path}: no row for {cases} cases × {trials} trials")


def _power_section(path: Path) -> str:
    text = _read(path)
    match = REPETITIONS.search(text)
    if match is None:
        raise ReadmeError(f"{path} has no 'Repetitions per cell (R)' line")
    table1 = _power_table(path, text, TABLE1, FALSE_ALARM_COLUMNS)
    intervals = [_interval(row["gate FAIL (95% Wilson)"], path) for row in table1]
    lowest = min(intervals, key=lambda t: float(t[0]))[0]
    highest = max(intervals, key=lambda t: float(t[0]))[0]
    upper = max(intervals, key=lambda t: float(t[2]))[2]
    first, last = table1[0], table1[-1]
    rows = [
        "| Change | Cases × trials | Gate says FAIL | 95% interval |",
        "|---|---:|---:|---:|",
        f"| nothing | {len(table1)} sizes, {first['cases']} × {first['trials']} to "
        f"{last['cases']} × {last['trials']} | {lowest}% to {highest}% (limit {first['alpha']}) "
        f"| up to {upper}% |",
    ]
    for points, delta, cases, trials in POWER_ROWS:
        heading = f"## Table 2: candidate worse by delta = {delta}"
        table = _power_table(path, text, heading, DELTA_COLUMNS)
        row = _size_row(table, cases, trials, path)
        rate, low, high = _interval(row["gate FAIL (95% Wilson)"], path)
        rows.append(
            f"| pass rate {points} points lower | {cases} × {trials} | {rate}% "
            f"| {low}% to {high}% |"
        )
    intro = (
        f"**Simulated data** ([power study](docs/power.md), {match.group(1)} repetitions per row):"
    )
    return "\n\n".join([intro, "\n".join(rows)])


def _judge_section(path: Path) -> str:
    report = _load_json(path)
    view = _field(report, "gate_good_or_not_good", path)
    matrix = _field(report, "confusion_matrix", path)
    if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
        raise ReadmeError(f"{path}: confusion_matrix is not 3 by 3")
    # Good (row 0, column 0) agrees; acceptable and bad (rows and columns 1 and 2) agree when both
    # sides say not good.
    agree = matrix[0][0] + sum(matrix[i][j] for i in (1, 2) for j in (1, 2))
    n = int(_field(report, "n_compared", path))
    if round(float(_field(view, "agreement_share", path)) * n) != agree:
        raise ReadmeError(f"{path}: confusion_matrix does not match agreement_share")
    if _field(view, "kappa", path) is None:
        raise ReadmeError(f"{path}: kappa is undefined")
    kappa = float(view["kappa"])
    low = float(_field(view, "kappa_low", path))
    high = float(_field(view, "kappa_high", path))
    confidence = float(_field(report, "confidence", path)) * 100
    return (
        f"**The LLM judge** ([report](examples/ticket_triage/eval/judge_agreement.md)): it agrees "
        f"with the labels file on {agree} of {n} replies, kappa {kappa:.2f} "
        f"({confidence:g}% interval {low:.2f} to {high:.2f})."
    )


def render_block(mutation: Path, power: Path, agreement: Path) -> str:
    """The text between the markers, without the blank lines next to them."""
    return "\n\n".join(
        [_mutation_section(mutation), _power_section(power), _judge_section(agreement)]
    )


def splice(text: str, block: str, path: Path) -> str:
    """Replace the lines between the two markers; the markers stay."""
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if line == START_MARKER]
    ends = [i for i, line in enumerate(lines) if line == END_MARKER]
    if len(starts) != 1 or len(ends) != 1:
        raise ReadmeError(f"{path} needs each results marker exactly once")
    start, end = starts[0], ends[0]
    if end < start:
        raise ReadmeError(f"{path}: end marker comes before start marker")
    return "\n".join([*lines[: start + 1], "", *block.split("\n"), "", *lines[end:]])


def main(argv: list[str] | None = None) -> int:
    """Run the script; returns the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the block is stale")
    parser.add_argument("--readme", type=Path, default=REPO_ROOT / "README.md")
    parser.add_argument(
        "--mutation", type=Path, default=REPO_ROOT / "docs/mutation-study/report.json"
    )
    parser.add_argument("--power", type=Path, default=REPO_ROOT / "docs/power.md")
    parser.add_argument(
        "--agreement",
        type=Path,
        default=REPO_ROOT / "examples/ticket_triage/eval/judge_agreement.json",
    )
    args = parser.parse_args(argv)
    try:
        block = render_block(args.mutation, args.power, args.agreement)
        text = _read(args.readme)
        updated = splice(text, block, args.readme)
        if args.check:
            if updated != text:
                print("README.md is out of date: run make readme", file=sys.stderr)
                return 1
            return 0
        args.readme.write_text(updated, encoding="utf-8", newline="\n")
        return 0
    except ReadmeError as err:
        print(f"readme_results: error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
