"""Markdown and JSON reports of a GateResult, tagged with their own schema name."""

import json
from collections.abc import Mapping
from typing import Final

from evalgate.gate import GateResult, MetricVerdict
from evalgate.report.markdown import _DASH, _code

GATE_REPORT_SCHEMA: Final = "evalgate.gate/v1"

_TABLE_HEADER = (
    "| Metric | Kind | Direction | Verdict | Estimate | Low | High | Threshold | Paired "
    "| Dropped | Unmatched | Reason |"
)
_TABLE_ALIGN = "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|"
MAX_LISTED_CASES = 50


def _number(value: float | None, kind: str) -> str:
    if value is None:
        return _DASH
    # Proportion effects are differences of pass rates: show the sign.
    if kind == "proportion":
        return f"{value:+.4f}"
    return f"{value:.4f}"


def _interval(result: GateResult) -> str:
    if result.interval_confidence is None or result.bound_confidence is None:
        return _DASH
    # .6g, not .1f: at a small alpha, 99.95% would otherwise round to "100.0%".
    return (
        f"{result.interval_confidence * 100:.6g}% two-sided "
        f"({result.bound_confidence * 100:.6g}% per bound)"
    )


def _reason(text: str) -> str:
    # A pipe would split the table cell; a line break would end the table row.
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _not_used(unused: Mapping[str, str]) -> str:
    """The header line about judge metrics that the gate didn't use."""
    listed = "; ".join(f"`{name}` ({_reason(reason)})" for name, reason in unused.items())
    return f"- **Judge metrics not used:** {listed}"


def _judge(basis: str) -> str:
    """The header line about the judge behind the judge metrics that were used."""
    return f"- Judge: {basis}"


def _row(m: MetricVerdict) -> str:
    # Hard metrics check every candidate trial; pairing counts don't apply to them.
    pairing = (
        [_DASH, _DASH, _DASH]
        if m.kind == "hard"
        else [str(m.n_paired), str(m.n_dropped), str(m.n_unmatched)]
    )
    cells = [
        f"`{m.metric}`",
        m.kind,
        m.direction or _DASH,
        # Only info metrics and refused judge metrics have no verdict.
        m.verdict or ("info" if m.kind == "info" else "not used"),
        _number(m.estimate, m.kind),
        _number(m.low, m.kind),
        _number(m.high, m.kind),
        _number(m.threshold, m.kind),
        *pairing,
        _reason(m.reason),
    ]
    return "| " + " | ".join(cells) + " |"


def _hard_section(hard: list[MetricVerdict]) -> str:
    blocks = ["## Hard metric violations"]
    for m in hard:
        shown = m.violating_cases[:MAX_LISTED_CASES]
        cases = ", ".join(_code(case_id, in_table=False) for case_id in shown)
        more = len(m.violating_cases) - len(shown)
        if more:
            # Keeps a PR comment within GitHub's size limit; the JSON report has them all.
            cases += f" … and {more} more (all listed in the JSON report)"
        blocks.append(f"### `{m.metric}`\n\n{cases or 'None.'}")
    return "\n\n".join(blocks)


def render_gate_markdown(result: GateResult) -> str:
    """Render the gate result as Markdown; the same input always gives the same text."""
    blocking = "yes" if result.blocking else "no"
    unused = {m.metric: m.reason for m in result.metrics if not m.verdict and m.kind != "info"}
    header = "\n".join(
        [
            f"- Suite: {_code(result.suite, in_table=False)}",
            f"- Baseline: {_code(result.baseline_variant, in_table=False)}",
            f"- Candidate: {_code(result.candidate_variant, in_table=False)}",
            f"- Blocking: {blocking} (on_inconclusive: {result.on_inconclusive})",
            f"- Statistical metrics: {result.n_statistical_metrics}; "
            f"alpha {result.alpha}; intervals {_interval(result)}",
            "- Estimates: proportion = difference of pass rates, signed so negative is worse; "
            "continuous = geometric mean of per-case candidate ÷ baseline",
            *([_not_used(unused)] if unused else []),
            *([_judge(result.judge)] if result.judge else []),
        ]
    )
    table = "\n".join([_TABLE_HEADER, _TABLE_ALIGN, *(_row(m) for m in result.metrics)])
    blocks = [f"# evalgate gate: {result.verdict}", header, table]
    hard = [m for m in result.metrics if m.kind == "hard"]
    if hard:
        blocks.append(_hard_section(hard))
    return "\n\n".join(blocks) + "\n"


def render_gate_json(result: GateResult) -> str:
    """Render the gate result as indented JSON with a trailing newline."""
    payload = {"schema": GATE_REPORT_SCHEMA, **result.model_dump(mode="json")}
    # allow_nan=False: NaN/Infinity aren't JSON; fail instead of writing them.
    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
