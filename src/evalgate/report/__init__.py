"""Markdown and JSON renderers for an Aggregation, a GateResult, a mutation StudyResult and a
judge Agreement."""

from evalgate.report.agreement_report import render_agreement_json, render_agreement_markdown
from evalgate.report.gate_report import GATE_REPORT_SCHEMA, render_gate_json, render_gate_markdown
from evalgate.report.json_report import REPORT_SCHEMA, render_json
from evalgate.report.markdown import render_markdown
from evalgate.report.mutation_report import (
    MUTATION_REPORT_SCHEMA,
    render_mutation_json,
    render_mutation_markdown,
)

__all__ = [
    "GATE_REPORT_SCHEMA",
    "MUTATION_REPORT_SCHEMA",
    "REPORT_SCHEMA",
    "render_agreement_json",
    "render_agreement_markdown",
    "render_gate_json",
    "render_gate_markdown",
    "render_json",
    "render_markdown",
    "render_mutation_json",
    "render_mutation_markdown",
]
