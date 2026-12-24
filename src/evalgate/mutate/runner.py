"""Run the study's command once per planned run that has no results yet."""

import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from evalgate.gate import Policy
from evalgate.mutate.config import MutantsConfig, command_arguments
from evalgate.mutate.runs import MutationError, definition_path, load_run, results_path
from evalgate.mutate.study import (
    Run,
    child_environment,
    estimate_minutes,
    estimate_refusal,
    mean_latency_ms,
    run_definition,
    run_order,
)

Log = Callable[[str], None]
RESUME_HINT = "Finished files stay: fix the cause and run again with --resume."


def _recorded_config(directory: Path) -> MutantsConfig:
    path = definition_path(directory)
    try:
        return MutantsConfig.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MutationError(
            f"cannot read {path}, which says how the finished files were made. Use "
            "`evalgate mutate collect` to report them, or choose another --out-dir."
        ) from exc


def _missing_runs(
    directory: Path, config: MutantsConfig, policy: Policy, baseline: Run, *, resume: bool
) -> list[str]:
    """The runs still to do, in order. Existing files are never overwritten."""
    order = run_order(config)
    existing = [name for name in order if os.path.lexists(results_path(directory, name))]
    if existing and not resume:
        files = ", ".join(str(results_path(directory, name)) for name in existing)
        raise MutationError(
            f"these results files already exist: {files}. Pass --resume to keep them, "
            "or choose another --out-dir."
        )
    recorded = _recorded_config(directory) if existing else config
    for name in existing:
        if run_definition(recorded, name) != run_definition(config, name):
            raise MutationError(
                f"variant {name!r} was run with another suite, command, trials or env than the "
                f"mutants file has now: move {results_path(directory, name)} away to run it again."
            )
        try:
            load_run(directory, name, config, policy, baseline)
        except MutationError as exc:
            raise MutationError(
                f"{exc}\nThe file is never overwritten: move it away to run it again."
            ) from exc
    return [name for name in order if name not in existing]


def _check_estimate(
    commands: int, config: MutantsConfig, baseline: Run, *, yes: bool, log: Log
) -> None:
    latency = mean_latency_ms(baseline.summary)
    minutes = None
    if latency is None:
        log("estimate: unknown, the baseline has no latency_ms")
    else:
        minutes = estimate_minutes(
            commands=commands,
            cases=baseline.summary.n_cases,
            trials=config.trials,
            latency_ms=latency,
            extra_ms=config.extra_ms_per_result,
        )
        log(
            f"estimate: {commands} commands x {baseline.summary.n_cases} cases x "
            f"{config.trials} trials x ({latency:.0f} ms mean latency_ms + "
            f"{config.extra_ms_per_result:.0f} ms extra) = {minutes:.1f} minutes"
        )
    refusal = estimate_refusal(minutes, config.max_minutes)
    if refusal is not None and not yes:
        raise MutationError(refusal)


def _check_writable(directory: Path, outputs: Sequence[Path]) -> None:
    """Fail now, not after hours of runs, if a result or a report can't be written."""
    directory.mkdir(parents=True, exist_ok=True)
    for output in outputs:
        if output.is_dir():
            raise MutationError(f"{output} is a folder, not a file")
        if output.exists():
            with output.open("ab"):
                pass
    for folder in [directory, *(output.parent for output in outputs)]:
        with tempfile.TemporaryFile(dir=folder):
            pass


def _execute(
    directory: Path, name: str, config: MutantsConfig, policy: Policy, baseline: Run
) -> None:
    """Run the command for one run and check what it wrote."""
    out = results_path(directory, name).absolute()
    arguments = command_arguments(config.command, trials=config.trials, variant=name, out=out)
    env = child_environment(os.environ, config, name)
    try:
        # No shell. The child's stdout goes to our stderr (fd 2): stdout is for the report.
        done = subprocess.run(arguments, env=env, stdout=2, check=False)
    except (OSError, ValueError) as exc:
        raise MutationError(f"variant {name!r}: cannot start the command: {exc}") from exc
    if done.returncode != 0:
        if out.exists():
            # Whatever a failed command wrote must not pass for a finished run.
            out.replace(out.with_name(f"{out.name}.failed"))
        raise MutationError(
            f"variant {name!r}: the command failed with exit code {done.returncode}"
        )
    load_run(directory, name, config, policy, baseline)


def run_study(
    directory: Path,
    config: MutantsConfig,
    policy: Policy,
    baseline: Run,
    *,
    yes: bool,
    resume: bool,
    outputs: Sequence[Path],
    log: Log,
) -> None:
    """Create the results files of the study in `directory`.

    Everything that can be checked is checked before the first command. `outputs` are the
    report files that will be written afterwards.
    """
    if directory.exists() and not directory.is_dir():
        raise MutationError(f"{directory} is not a folder")
    missing = _missing_runs(directory, config, policy, baseline, resume=resume)
    if missing:
        _check_estimate(len(missing), config, baseline, yes=yes, log=log)
    _check_writable(directory, outputs)
    if missing:
        definition = config.model_dump_json(by_alias=True, indent=2)
        definition_path(directory).write_text(definition + "\n", encoding="utf-8")
    for number, name in enumerate(missing, start=1):
        log(f"{name}: starting ({number} of {len(missing)})")
        started = time.monotonic()
        try:
            _execute(directory, name, config, policy, baseline)
        except MutationError as exc:
            raise MutationError(f"{exc}\n{RESUME_HINT}") from exc
        except KeyboardInterrupt as exc:
            # Left alone, Typer would exit 1, which means "blocking" for evalgate.
            raise MutationError(f"interrupted during {name!r}. {RESUME_HINT}") from exc
        log(f"{name}: finished in {(time.monotonic() - started) / 60:.1f} minutes")
