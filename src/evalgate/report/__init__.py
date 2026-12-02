"""Markdown and JSON renderers for an Aggregation and for a GateResult."""

from evalgate.report.gate_report import GATE_REPORT_SCHEMA, render_gate_json, render_gate_markdown
from evalgate.report.json_report import REPORT_SCHEMA, render_json
from evalgate.report.markdown import render_markdown

__all__ = [
    "GATE_REPORT_SCHEMA",
    "REPORT_SCHEMA",
    "render_gate_json",
    "render_gate_markdown",
    "render_json",
    "render_markdown",
]
