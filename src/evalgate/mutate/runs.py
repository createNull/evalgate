"""Load the results files of a study and check that each is the run it should be."""

from collections.abc import Sequence
from pathlib import Path

from evalgate.aggregate import AggregationError, aggregate_results
from evalgate.contract import ResultsValidationError, load_results
from evalgate.gate import GateInputError, Policy, evaluate_gate
from evalgate.mutate.config import BASELINE, MutantsConfig
from evalgate.mutate.study import Run, aa_names, run_order, tag_values


class MutationError(ValueError):
    """The study can't start or can't go on."""


def results_path(directory: Path, name: str) -> Path:
    return directory / f"{name}.jsonl"


def definition_path(directory: Path) -> Path:
    """Where `run` records the config its results files were made with."""
    return directory / "study.json"


def check_outputs(
    outputs: Sequence[Path], inputs: Sequence[Path], directory: Path, config: MutantsConfig
) -> None:
    """A report must not overwrite an input, a results file or the other report."""
    taken = {
        path.resolve()
        for path in [
            *inputs,
            definition_path(directory),
            *(results_path(directory, name) for name in run_order(config)),
        ]
    }
    for output in outputs:
        if output.resolve() in taken:
            raise MutationError(f"{output} is another file of the study: choose another name")
        taken.add(output.resolve())


def _read(path: Path, name: str) -> Run:
    records = load_results(path)
    variants = aggregate_results(records).variants
    if len(variants) != 1:
        found = ", ".join(repr(v.variant) for v in variants)
        raise MutationError(f"{path}: expected exactly one variant, found {found}")
    return Run(
        name=name,
        summary=variants[0],
        tags=tag_values(records),
        git_shas=sorted({r.git_sha for r in records if r.git_sha is not None}),
    )


def load_baseline(path: Path, config: MutantsConfig, policy: Policy) -> Run:
    """The baseline, checked against the config and the policy before anything runs."""
    if config.trials < policy.min_trials:
        raise MutationError(
            f"trials is {config.trials} in the mutants file, below the policy's "
            f"min_trials ({policy.min_trials})"
        )
    run = _read(path, BASELINE)
    if run.summary.suite != config.suite:
        raise MutationError(
            f"{path}: the baseline's suite is {run.summary.suite!r}, "
            f"the mutants file's is {config.suite!r}"
        )
    if run.summary.variant in run_order(config):
        raise MutationError(f"{path}: holds variant {run.summary.variant!r}, not the baseline")
    # Gating it against itself finds missing metrics, wrong kinds and too few trials. It can
    # only FAIL on a hard metric, and every mutant with the same violation would look killed.
    gate = evaluate_gate(policy, run.summary, run.summary)
    violated = [m.metric for m in gate.metrics if m.verdict == "FAIL"]
    if violated:
        raise MutationError(f"{path}: the baseline itself violates {', '.join(violated)}")
    return run


def load_run(
    directory: Path, name: str, config: MutantsConfig, policy: Policy, baseline: Run
) -> Run:
    """The results of one planned run; MutationError names the variant if they aren't valid."""
    path = results_path(directory, name)
    if not path.is_file():
        raise MutationError(f"variant {name!r}: no results file at {path}")
    try:
        run = _read(path, name)
        if run.summary.variant != name:
            raise MutationError(f"{path}: holds variant {run.summary.variant!r}")
        cases = run.summary.cases
        wrong = sorted({c.case_id for c in cases if c.n_trials != config.trials})
        if wrong:
            raise MutationError(
                f"{path}: {len(wrong)} case(s) don't have {config.trials} trials: "
                f"{', '.join(wrong[:10])}"
            )
        # Also checks that the suite and the cases are the baseline's.
        evaluate_gate(policy, baseline.summary, run.summary)
    except (ResultsValidationError, AggregationError, GateInputError, MutationError) as exc:
        raise MutationError(f"variant {name!r}: {exc}") from exc
    return run


def collect_runs(
    directory: Path, config: MutantsConfig, policy: Policy, baseline: Run
) -> dict[str, Run]:
    """The baseline and every run of the study, read from `directory`."""
    names = [*aa_names(config.aa_runs), *(v.name for v in config.variants)]
    runs = {name: load_run(directory, name, config, policy, baseline) for name in names}
    return {BASELINE: baseline, **runs}
