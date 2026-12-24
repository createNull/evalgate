"""Command-line entry point for evalgate."""

import os
import sys
import traceback
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from evalgate.aggregate import AggregationError, VariantSummary, aggregate_results
from evalgate.contract import ResultsValidationError, load_results
from evalgate.gate import GateInputError, Policy, PolicyError, evaluate_gate, load_policy
from evalgate.judge import (
    AgreementError,
    Label,
    LabelsError,
    check_labels_match,
    label_sample,
    load_labels,
    measure_agreement,
    sample_records,
    save_labels,
)
from evalgate.mutate import (
    MutantsConfig,
    MutantsError,
    MutationError,
    Run,
    build_study,
    check_outputs,
    collect_runs,
    load_baseline,
    load_mutants,
    run_study,
)
from evalgate.report import (
    render_agreement_json,
    render_agreement_markdown,
    render_gate_json,
    render_gate_markdown,
    render_markdown,
    render_mutation_json,
    render_mutation_markdown,
)

app = typer.Typer()
mutate_app = typer.Typer()
app.add_typer(mutate_app, name="mutate")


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


@mutate_app.callback()
def mutate() -> None:
    """Mutation studies: does the gate catch seeded regressions, and how often does it alarm
    on an unchanged system? Exit 0 when the study is complete, 2 on error.
    """


ConfigOption = Annotated[Path, typer.Option("--config", help="Mutants YAML file.")]
PolicyOption = Annotated[Path, typer.Option("--policy", help="Policy YAML file.")]
BaselineOption = Annotated[
    Path, typer.Option("--baseline", help="Results file of the baseline run.")
]
StudyReportOption = Annotated[
    Path | None, typer.Option("--report", help="Write the Markdown report to this file.")
]
StudyJsonOption = Annotated[
    Path | None, typer.Option("--json", help="Write the JSON report to this file.")
]


@contextmanager
def _errors_exit_2() -> Iterator[None]:
    """Every error is exit 2: exit 1 would read as "the gate blocks"."""
    try:
        yield
    except (
        MutantsError,
        MutationError,
        PolicyError,
        ResultsValidationError,
        AggregationError,
        GateInputError,
        LabelsError,
        AgreementError,
        OSError,
    ) as exc:
        raise _error(str(exc)) from exc
    except KeyboardInterrupt as exc:
        # Left alone, Typer would exit 1.
        raise _error("interrupted") from exc
    except Exception as exc:
        _echo(traceback.format_exc(), err=True)
        raise _error(f"internal error: {type(exc).__name__}: {exc}") from exc


def _study_inputs(
    config_path: Path,
    policy_path: Path,
    baseline_path: Path,
    results_dir: Path,
    outputs: Sequence[Path],
) -> tuple[MutantsConfig, Policy, Run]:
    config = load_mutants(config_path)
    policy = load_policy(policy_path)
    inputs = [config_path, policy_path, baseline_path]
    if policy.judge.agreement is not None:
        inputs.append(policy.judge.agreement.path)
    check_outputs(outputs, inputs, results_dir, config)
    return config, policy, load_baseline(baseline_path, config, policy)


def _report_study(
    config: MutantsConfig,
    policy: Policy,
    baseline: Run,
    results_dir: Path,
    report: Path | None,
    json_out: Path | None,
) -> None:
    study = build_study(config, policy, collect_runs(results_dir, config, policy, baseline))
    # Render both before writing either, so a rendering error leaves no partial output.
    md = render_mutation_markdown(study)
    js = render_mutation_json(study)
    if report is not None:
        report.write_text(md, encoding="utf-8")
    if json_out is not None:
        json_out.write_text(js, encoding="utf-8")
    _echo(md)


@mutate_app.command("run")
def mutate_run(
    config_path: ConfigOption,
    policy_path: PolicyOption,
    baseline_path: BaselineOption,
    out_dir: Annotated[
        Path, typer.Option("--out-dir", help="Folder for the results file of each run.")
    ],
    yes: Annotated[
        bool, typer.Option("--yes", help="Start whatever the runtime estimate says.")
    ] = False,
    resume: Annotated[
        bool, typer.Option("--resume", help="Keep valid results files and run the rest.")
    ] = False,
    report: StudyReportOption = None,
    json_out: StudyJsonOption = None,
) -> None:
    """Run the study's command once per variant and A/A run, then report the study."""
    with _errors_exit_2():
        outputs = [path for path in (report, json_out) if path is not None]
        config, policy, baseline = _study_inputs(
            config_path, policy_path, baseline_path, out_dir, outputs
        )
        run_study(
            out_dir,
            config,
            policy,
            baseline,
            yes=yes,
            resume=resume,
            outputs=outputs,
            log=lambda line: _echo(f"evalgate: {line}\n", err=True),
        )
        _report_study(config, policy, baseline, out_dir, report, json_out)


@mutate_app.command("collect")
def mutate_collect(
    config_path: ConfigOption,
    policy_path: PolicyOption,
    baseline_path: BaselineOption,
    results_dir: Annotated[
        Path, typer.Option("--results-dir", help="Folder with <name>.jsonl for every run.")
    ],
    report: StudyReportOption = None,
    json_out: StudyJsonOption = None,
) -> None:
    """Report a study from existing results files."""
    with _errors_exit_2():
        outputs = [path for path in (report, json_out) if path is not None]
        config, policy, baseline = _study_inputs(
            config_path, policy_path, baseline_path, results_dir, outputs
        )
        _report_study(config, policy, baseline, results_dir, report, json_out)


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@app.command()
def label(
    results_path: Annotated[
        Path, typer.Option("--results", help="Results file to draw the sample from.")
    ],
    out_path: Annotated[
        Path,
        typer.Option("--out", help="Labels file: created if missing, resumed if it exists."),
    ],
    sample_size: Annotated[int, typer.Option("--sample", min=1, help="Number of cases to label.")],
    seed: Annotated[int, typer.Option("--seed", help="Seed for the sample.")],
    shown: Annotated[
        list[str],
        typer.Option("--show", help="Field of the artifacts to show; repeat for each field."),
    ],
    guide_path: Annotated[
        Path | None, typer.Option("--guide", help="Labeling guide: shown at the start and on ?.")
    ] = None,
) -> None:
    """Label a sample of replies as good, acceptable or bad, blind to the judge.
    Quit with q and run the same command to go on. Exit 0 when done or quit, 2 on error.
    """
    if out_path.resolve() in {results_path.resolve(), guide_path and guide_path.resolve()}:
        raise _error("--out must not be the --results or --guide file")
    if out_path.resolve().parent == results_path.resolve():
        raise _error("--out must not be in the --results folder: it would be read as results")
    labels: list[Label] = []
    try:
        guide = guide_path.read_text(encoding="utf-8") if guide_path is not None else None
        sample = sample_records(load_results(results_path), shown, sample_size, seed)
        if out_path.exists():
            labels = load_labels(out_path)
        check_labels_match(sample, labels)
        # Writing the labels now shows an unwritable --out before the first question.
        save_labels(out_path, labels, replacing=labels)
        finished = label_sample(
            sample,
            labels,
            show=shown,
            guide=guide,
            ask=lambda prompt: typer.prompt(
                prompt, default="", show_default=False, prompt_suffix=""
            ),
            write=_echo,
            save=lambda new, old: save_labels(out_path, new, replacing=old),
            now=_utc_now,
        )
    except (typer.Abort, KeyboardInterrupt) as exc:
        _echo("\n", err=True)  # the cursor is still behind the prompt
        raise _error(
            f"stopped by Ctrl-C or end of input; {len(labels)} labels are saved in {out_path}"
        ) from exc
    except (
        ResultsValidationError,
        LabelsError,
        OSError,
        UnicodeDecodeError,
    ) as exc:
        raise _error(str(exc)) from exc
    except Exception as exc:
        _echo(traceback.format_exc(), err=True)
        raise _error(f"internal error: {type(exc).__name__}: {exc}") from exc
    if finished:
        _echo(f"All {len(sample)} labeled in {out_path}.\n")
    else:
        _echo(f"{len(labels)} of {len(sample)} done. Run the same command to go on.\n")


@app.command("judge-agreement")
def judge_agreement(
    labels_path: Annotated[Path, typer.Option("--labels", help="Labels file (labels.jsonl).")],
    results_path: Annotated[
        Path, typer.Option("--results", help="Results file that holds the labeled replies.")
    ],
    judge_field: Annotated[
        str, typer.Option("--judge-field", help="Field of the artifacts with the judge's label.")
    ],
    seed: Annotated[int, typer.Option("--seed", min=0, help="Seed for the intervals.")] = 0,
    report: StudyReportOption = None,
    json_out: StudyJsonOption = None,
) -> None:
    """Measure how well the judge agrees with a labels file. Exit 0 on success, 2 on error.
    The JSON report is what a policy's judge.agreement names.
    """
    with _errors_exit_2():
        taken = {labels_path.resolve(), results_path.resolve()}
        for output in (path for path in (report, json_out) if path is not None):
            resolved = output.resolve()
            # In a --results folder, an output could replace one of the results files.
            # samefile: LABELS.jsonl is labels.jsonl on a Mac, and labels are made by hand.
            if (
                resolved in taken
                or resolved.parent == results_path.resolve()
                or (output.exists() and output.samefile(labels_path))
            ):
                raise AgreementError(f"{output} is an input or the other output: choose another")
            taken.add(resolved)
        agreement = measure_agreement(
            load_results(results_path), load_labels(labels_path), judge_field, seed=seed
        )
        # Render both before writing either, so a rendering error leaves no partial output.
        md = render_agreement_markdown(agreement)
        js = render_agreement_json(agreement)
        if report is not None:
            report.write_text(md, encoding="utf-8")
        if json_out is not None:
            json_out.write_text(js, encoding="utf-8")
        _echo(md)
