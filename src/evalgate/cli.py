"""Command-line entry point for evalgate."""

import os
import sys
import traceback
from pathlib import Path
from typing import Annotated

import typer

from evalgate.aggregate import AggregationError, VariantSummary, aggregate_results
from evalgate.contract import ResultsValidationError, load_results
from evalgate.gate import GateInputError, Policy, PolicyError, evaluate_gate, load_policy
from evalgate.report import render_gate_json, render_gate_markdown, render_markdown

app = typer.Typer()


@app.callback()
def main() -> None:
    """Statistical CI gate for LLM evals."""


def _echo(text: str, *, err: bool = False) -> None:
    # Write UTF-8 bytes: a non-UTF-8 stream (e.g. cp1252 on Windows CI) would otherwise
    # raise UnicodeEncodeError on non-ASCII ids, and an uncaught error exits 1 ("blocking").
    try:
        typer.echo(text.encode("utf-8"), nl=False, err=err)
    except BrokenPipeError:
        # The reader closed the pipe (`| head`, `2>&1 | true`). That is not an evalgate error,
        # so return and let the command exit with its own code. Raised, it became exit 2 via
        # the command's `except OSError`, or exit 1 via Typer when `_error` was writing it.
        # The unwritten bytes stay buffered and Python flushes them again at shutdown, which
        # would fail and exit 120, so point the stream at devnull, as the Python docs' note
        # on SIGPIPE recommends.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, (sys.stderr if err else sys.stdout).fileno())
        os.close(devnull)


def _error(message: str) -> typer.Exit:
    _echo(f"evalgate: error: {message}\n", err=True)
    return typer.Exit(code=2)


def _single_variant(path: Path) -> VariantSummary:
    aggregation = aggregate_results(load_results(path))
    if len(aggregation.variants) != 1:
        names = ", ".join(repr(v.variant) for v in aggregation.variants)
        raise AggregationError(
            f"{path} must contain exactly one variant, found {len(aggregation.variants)}: {names}"
        )
    return aggregation.variants[0]


@app.command()
def gate(
    baseline_path: Annotated[
        Path, typer.Option("--baseline", help="Results file of the baseline run.")
    ],
    candidate_path: Annotated[
        Path, typer.Option("--candidate", help="Results file of the candidate run.")
    ],
    policy_path: Annotated[Path, typer.Option("--policy", help="Policy YAML file.")],
    report: Annotated[
        Path | None, typer.Option("--report", help="Write the Markdown report to this file.")
    ] = None,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Write the JSON report to this file.")
    ] = None,
) -> None:
    """Compare a candidate run to a baseline. Exit 0 if not blocking, 1 if blocking, 2 on error."""
    try:
        policy: Policy = load_policy(policy_path)
        baseline_variant = _single_variant(baseline_path)
        candidate_variant = _single_variant(candidate_path)
        result = evaluate_gate(policy, baseline_variant, candidate_variant)
        # Render both before writing either, so a rendering error leaves no partial output.
        md = render_gate_markdown(result)
        js = render_gate_json(result)
        if report is not None:
            report.write_text(md, encoding="utf-8")
        if json_out is not None:
            json_out.write_text(js, encoding="utf-8")
        _echo(md)
    except (
        PolicyError,
        ResultsValidationError,
        AggregationError,
        GateInputError,
        OSError,
    ) as exc:
        raise _error(str(exc)) from exc
    except Exception as exc:
        # Exit 1 means "the gate blocks this change"; a crash must never look like that.
        _echo(traceback.format_exc(), err=True)
        raise _error(f"internal error: {type(exc).__name__}: {exc}") from exc
    raise typer.Exit(code=1 if result.blocking else 0)


@app.command()
def report(
    results_path: Annotated[
        Path,
        typer.Option("--results", help="Results file or directory; every variant is reported."),
    ],
    out: Annotated[
        Path | None, typer.Option("--out", help="Write the Markdown report to this file.")
    ] = None,
) -> None:
    """Summarise one run: per-metric aggregates and per-case stability.
    Exit 0 on success, 2 on error.
    """
    try:
        md = render_markdown(aggregate_results(load_results(results_path)))
        if out is not None:
            out.write_text(md, encoding="utf-8")
        _echo(md)
    except (ResultsValidationError, AggregationError, OSError) as exc:
        raise _error(str(exc)) from exc
    except Exception as exc:
        _echo(traceback.format_exc(), err=True)
        raise _error(f"internal error: {type(exc).__name__}: {exc}") from exc
