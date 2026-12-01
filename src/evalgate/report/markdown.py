"""Markdown report of an Aggregation: one block per variant, single-run view."""

import re
from collections.abc import Sequence

from evalgate.aggregate import Aggregation, CaseMetricSummary, MetricSummary, VariantSummary

_DASH = "—"

_PASS_FAIL_HEADER = (
    "| Metric | Pass rate | Case pass rate | Passed | Values | Cases | Stable pass "
    "| Stable fail | Flaky | Unclassified | Null | Missing |"
)
_PASS_FAIL_ALIGN = "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
_NUMERIC_HEADER = "| Metric | Mean | Median | Case mean | Values | Cases | Null | Missing |"
_NUMERIC_ALIGN = "|---|---:|---:|---:|---:|---:|---:|---:|"
_EMPTY_HEADER = "| Metric | Null | Missing |"
_EMPTY_ALIGN = "|---|---:|---:|"
_FLAKY_HEADER = "| Case | Metric | Passed | Values |"
_FLAKY_ALIGN = "|---|---|---:|---:|"


def _code(text: str, *, in_table: bool) -> str:
    """Show free text (ids from results files) literally, as inline code.

    GitHub turns plain or backslash-escaped `@user`, `#123` and URLs into mentions and
    links (checked with its Markdown API), but leaves inline code alone. The fence is
    one backtick longer than any run inside; the padding spaces are stripped on render.
    """
    flat = text.replace("\r", " ").replace("\n", " ")
    if in_table:
        # GFM splits table cells on unescaped pipes, even inside inline code.
        flat = flat.replace("|", "\\|")
    longest = max((len(run) for run in re.findall(r"`+", flat)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {flat} {fence}"


def _rate(value: float | None) -> str:
    if value is None:
        return _DASH
    text = f"{value * 100:.1f}%"
    # Don't round a rate that isn't exactly 0 or 1 to "0.0%" or "100.0%".
    if text == "100.0%" and value < 1:
        return ">99.9%"
    if text == "0.0%" and value > 0:
        return "<0.1%"
    return text


def _num(value: float | None) -> str:
    return _DASH if value is None else f"{value:.6g}"


def _count(value: int | None) -> str:
    return _DASH if value is None else str(value)


def _pass_fail_table(metrics: Sequence[MetricSummary]) -> str:
    lines = [_PASS_FAIL_HEADER, _PASS_FAIL_ALIGN]
    for m in metrics:
        lines.append(
            f"| `{m.metric}` | {_rate(m.pass_rate)} | {_rate(m.case_pass_rate)} "
            f"| {_count(m.pass_count)} | {m.n_values} | {m.n_cases} "
            f"| {_count(m.n_stable_pass)} | {_count(m.n_stable_fail)} | {_count(m.n_flaky)} "
            f"| {_count(m.n_unclassified)} | {m.n_null} | {m.n_missing} |"
        )
    return "\n".join(lines)


def _numeric_table(metrics: Sequence[MetricSummary]) -> str:
    lines = [_NUMERIC_HEADER, _NUMERIC_ALIGN]
    for m in metrics:
        lines.append(
            f"| `{m.metric}` | {_num(m.mean)} | {_num(m.median)} | {_num(m.case_mean)} "
            f"| {m.n_values} | {m.n_cases} | {m.n_null} | {m.n_missing} |"
        )
    return "\n".join(lines)


def _empty_table(metrics: Sequence[MetricSummary]) -> str:
    lines = [_EMPTY_HEADER, _EMPTY_ALIGN]
    for m in metrics:
        lines.append(f"| `{m.metric}` | {m.n_null} | {m.n_missing} |")
    return "\n".join(lines)


def _flaky_table(cases: Sequence[CaseMetricSummary]) -> str:
    if not cases:
        return "None."
    lines = [_FLAKY_HEADER, _FLAKY_ALIGN]
    for c in cases:
        lines.append(
            f"| {_code(c.case_id, in_table=True)} | `{c.metric}` "
            f"| {_count(c.pass_count)} | {c.n_values} |"
        )
    return "\n".join(lines)


def _variant_block(variant: VariantSummary) -> str:
    runs = ", ".join(_code(run_id, in_table=False) for run_id in variant.run_ids)
    header = "\n".join(
        [
            f"- Suite: {_code(variant.suite, in_table=False)}",
            f"- Runs: {runs or _DASH}",
            f"- Cases: {variant.n_cases}",
            f"- Records: {variant.n_records}",
        ]
    )
    sections = [f"## Variant: {_code(variant.variant, in_table=False)}", header]

    pass_fail = [m for m in variant.metrics if m.kind == "boolean"]
    numeric = [m for m in variant.metrics if m.kind == "numeric"]
    empty = [m for m in variant.metrics if m.kind == "empty"]
    if pass_fail:
        sections.append("### Pass/fail metrics\n\n" + _pass_fail_table(pass_fail))
    if numeric:
        sections.append("### Numeric metrics\n\n" + _numeric_table(numeric))
    if empty:
        sections.append("### Metrics with no values\n\n" + _empty_table(empty))

    flaky = [c for c in variant.cases if c.stability == "flaky"]
    sections.append("### Flaky cases\n\n" + _flaky_table(flaky))
    return "\n\n".join(sections)


def render_markdown(aggregation: Aggregation) -> str:
    """Render the aggregation as Markdown; the same input always gives the same text."""
    blocks = ["# evalgate report"] + [_variant_block(v) for v in aggregation.variants]
    return "\n\n".join(blocks) + "\n"
