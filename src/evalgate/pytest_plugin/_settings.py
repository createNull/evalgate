"""Command-line options of the plugin and their validation."""

from dataclasses import dataclass
from pathlib import Path

import pytest

GROUP = "evalgate"
OUT = "--evalgate-out"
TRIALS = "--evalgate-trials"
VARIANT = "--evalgate-variant"
SUITE = "--evalgate-suite"
RUN_ID = "--evalgate-run-id"


@dataclass(frozen=True)
class Settings:
    out: Path
    trials: int
    variant: str
    suite: str
    run_id: str


def add_options(parser: pytest.Parser) -> None:
    group = parser.getgroup(GROUP, "evalgate: write per-trial results as JSONL")
    group.addoption(
        OUT, metavar="PATH", default=None, help="results JSONL file to write; enables the plugin"
    )
    group.addoption(
        TRIALS, metavar="N", type=int, default=None, help="run every test N times (default 1)"
    )
    group.addoption(VARIANT, metavar="NAME", default=None, help="variant name (default baseline)")
    group.addoption(SUITE, metavar="NAME", default=None, help="suite name (default pytest)")
    group.addoption(RUN_ID, metavar="ID", default=None, help="run id (default pytest-<variant>)")


def settings_from_config(config: pytest.Config) -> Settings | None:
    """Return the settings, None when the plugin is not enabled, or raise UsageError."""
    out = config.getoption("evalgate_out")
    trials = config.getoption("evalgate_trials")
    variant = config.getoption("evalgate_variant")
    suite = config.getoption("evalgate_suite")
    run_id = config.getoption("evalgate_run_id")
    if out is None:
        given = [
            flag
            for flag, value in (
                (TRIALS, trials),
                (VARIANT, variant),
                (SUITE, suite),
                (RUN_ID, run_id),
            )
            if value is not None
        ]
        if given:
            raise pytest.UsageError(f"{', '.join(given)} requires {OUT}")
        return None
    if not str(out).strip():
        raise pytest.UsageError(f"{OUT} must not be empty")
    if trials is not None and trials < 1:
        raise pytest.UsageError(f"{TRIALS} must be at least 1, got {trials}")
    for flag, value in ((VARIANT, variant), (SUITE, suite), (RUN_ID, run_id)):
        if value is not None and not value.strip():
            raise pytest.UsageError(f"{flag} must not be empty")
    # Each xdist worker would write its own part of the file, and the controller none of it.
    if getattr(config.option, "numprocesses", None) or hasattr(config, "workerinput"):
        raise pytest.UsageError(f"{OUT} does not support pytest-xdist; run without -n")
    variant = variant if variant is not None else "baseline"
    return Settings(
        out=Path(out),
        trials=trials if trials is not None else 1,
        variant=variant,
        suite=suite if suite is not None else "pytest",
        run_id=run_id if run_id is not None else f"pytest-{variant}",
    )
