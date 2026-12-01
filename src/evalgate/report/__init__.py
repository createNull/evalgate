"""Markdown and JSON renderers for an Aggregation."""

from evalgate.report.json_report import REPORT_SCHEMA, render_json
from evalgate.report.markdown import render_markdown

__all__ = ["REPORT_SCHEMA", "render_json", "render_markdown"]
