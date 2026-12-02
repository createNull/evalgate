"""Hooks and fixtures of the evalgate pytest plugin. Re-exported by the package."""

import math
import re
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from typing import Final

import pytest

from evalgate.aggregate import AggregationError, aggregate_results
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.pytest_plugin._settings import Settings, add_options, settings_from_config

MARKER: Final = "evalgate_case"
TRIAL_ARG: Final = "evalgate_trial"
_METRIC_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

Metric = bool | int | float | None


@dataclass
class _State:
    settings: Settings
    records: dict[tuple[str, int], ResultRecord] = field(default_factory=dict)
    selected: int = 0  # trials left after deselection
    reruns: int = 0  # trials run again after their first run was recorded
    written: bool = False


@dataclass
class _Trial:
    case_id: str
    trial: int
    ran: bool = False  # the call phase ran, or setup failed or skipped
    recorded: bool = False
    failed: bool = False
    xfailed: bool = False
    skipped: bool = False


_STATE = pytest.StashKey[_State]()
_TRIAL = pytest.StashKey[_Trial]()
_METRICS = pytest.StashKey[dict[str, Metric]]()


def pytest_addoption(parser: pytest.Parser) -> None:
    add_options(parser)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", f'{MARKER}(case_id="..."): give the test an explicit evalgate case id'
    )
    settings = settings_from_config(config)
    if settings is not None:
        config.stash[_STATE] = _State(settings)


@pytest.hookimpl(trylast=True)
def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    state = metafunc.config.stash.get(_STATE, None)
    if state is None or TRIAL_ARG not in metafunc.fixturenames:
        return
    n = state.settings.trials
    metafunc.parametrize(TRIAL_ARG, range(n), ids=[f"trial{i}" for i in range(n)])


def _marker_case_id(item: pytest.Item) -> str | None:
    marker = item.get_closest_marker(MARKER)
    if marker is None:
        return None
    case_id = marker.kwargs.get("case_id")
    if marker.args or set(marker.kwargs) != {"case_id"} or not isinstance(case_id, str):
        raise pytest.UsageError(
            f'{item.nodeid}: @pytest.mark.{MARKER} takes one keyword argument, case_id="..."'
        )
    if not case_id.strip():
        raise pytest.UsageError(f"{item.nodeid}: {MARKER} case_id must not be empty")
    return case_id


def _trial_of(item: pytest.Item) -> int | None:
    if not isinstance(item, pytest.Function) or not hasattr(item, "callspec"):
        return None
    trial = item.callspec.params.get(TRIAL_ARG)
    return trial if isinstance(trial, int) else None


def _default_case_id(item: pytest.Item, trial: int) -> str:
    """The node id without the trial parameter."""
    assert isinstance(item, pytest.Function)
    suffix = f"trial{trial}"
    param_id = item.callspec.id
    if param_id == suffix:
        return item.nodeid.removesuffix(f"[{param_id}]")
    if param_id.endswith(f"-{suffix}"):
        rest = param_id.removesuffix(f"-{suffix}")
        return item.nodeid.removesuffix(f"[{param_id}]") + f"[{rest}]"
    raise pytest.UsageError(f"{item.nodeid}: cannot find the trial parameter in its node id")


# trylast: see the items left after -k/-m deselection, not the ones the user excluded.
@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(
    session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
) -> None:
    state = config.stash.get(_STATE, None)
    if state is None:
        return
    unrepeatable = [item.nodeid for item in items if _trial_of(item) is None]
    if unrepeatable:
        raise pytest.UsageError(
            "evalgate cannot repeat these items (only plain pytest test functions can): "
            + ", ".join(unrepeatable)
        )
    seen: dict[tuple[str, int], str] = {}
    for item in items:
        trial = _trial_of(item)
        assert trial is not None
        case_id = _marker_case_id(item) or _default_case_id(item, trial)
        other = seen.get((case_id, trial))
        if other is not None:
            raise pytest.UsageError(
                f"case id {case_id!r} is used by two tests: {other} and {item.nodeid}"
            )
        seen[(case_id, trial)] = item.nodeid
        item.stash[_TRIAL] = _Trial(case_id, trial)
    state.selected = len(items)


def _passed(trial: _Trial) -> bool | None:
    if trial.failed or trial.xfailed:
        return False
    return None if trial.skipped else True


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    trial = item.stash.get(_TRIAL, None)
    state = item.config.stash.get(_STATE, None)
    if trial is None or state is None:
        return report
    if trial.recorded:
        # Run again (a rerun plugin): only the first run counts, so reruns can't hide a failure.
        if report.when == "teardown":
            state.reruns += 1
        return report
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        trial.ran = True
    if report.outcome == "failed":
        trial.failed = True
    elif report.outcome == "skipped":
        if hasattr(report, "wasxfail"):
            trial.xfailed = True
        else:
            trial.skipped = True
    # No call phase (--setup-only, --setup-plan): the test didn't run, so there's no outcome.
    if report.when == "teardown" and trial.ran:
        trial.recorded = True
        metrics: dict[str, Metric] = {"passed": _passed(trial)}
        recorded = item.stash.get(_METRICS, None)
        if recorded is not None:
            metrics.update(recorded)
        s = state.settings
        state.records[(trial.case_id, trial.trial)] = ResultRecord.model_validate(
            {
                "schema": SCHEMA_ID,
                "run_id": s.run_id,
                "suite": s.suite,
                "variant": s.variant,
                "case_id": trial.case_id,
                "trial": trial.trial,
                "metrics": metrics,
            }
        )
    return report


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    # Fresh metrics for each run of an item, before evalgate_record is set up.
    if _TRIAL in item.stash:
        item.stash[_METRICS] = {}


def pytest_sessionfinish(session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
    state = session.config.stash.get(_STATE, None)
    # Keep an existing results file when no trial finished (--collect-only, --setup-only,
    # nothing selected, a usage or collection error, or a stop before the first trial).
    if state is None or not state.records:
        return
    out = state.settings.out
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = (state.records[key].to_json_line() + "\n" for key in sorted(state.records))
    out.write_text("".join(lines), encoding="utf-8")
    state.written = True


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter,
    exitstatus: int | pytest.ExitCode,
    config: pytest.Config,
) -> None:
    state = config.stash.get(_STATE, None)
    if state is None:
        return
    s = state.settings
    cases = {case_id for case_id, _ in state.records}
    terminalreporter.write_sep("-", "evalgate")
    if not state.written:
        terminalreporter.write_line(f"results not written to {s.out}: no trial finished")
        return
    n = len(state.records)
    terminalreporter.write_line(f"results: {s.out}")
    if n == state.selected:
        terminalreporter.write_line(f"{n} records ({len(cases)} cases x {s.trials} trials)")
    else:
        terminalreporter.write_line(
            f"WARNING: incomplete run, {n} of {state.selected} selected trials finished"
            f" ({len(cases)} cases)"
        )
    if state.reruns:
        terminalreporter.write_line(
            f"{state.reruns} trial run(s) repeated by a rerun; only first runs are recorded"
        )
    try:
        agg = aggregate_results(list(state.records.values()))
    except AggregationError as exc:
        terminalreporter.write_line(f"stability not computed: {exc}")
        return
    flaky = sorted(
        c.case_id
        for v in agg.variants
        for c in v.cases
        if c.metric == "passed" and c.stability == "flaky"
    )
    terminalreporter.write_line("flaky cases: " + (", ".join(flaky) if flaky else "none"))


def _check_metric(name: str, value: object) -> Metric:
    if not isinstance(name, str) or _METRIC_NAME.fullmatch(name) is None:
        raise ValueError(f"metric name {name!r} must match ^[a-z][a-z0-9_]*$")
    if name == "passed":
        raise ValueError("metric name 'passed' is reserved for the trial outcome")
    if value is not None and not isinstance(value, bool | int | float):
        raise ValueError(f"metric {name!r}: value must be bool, int, float or None")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"metric {name!r}: value must be finite")
    return value


@pytest.fixture
def evalgate_record(request: pytest.FixtureRequest) -> Callable[[str, Metric], None]:
    """Return record(name, value) to attach an extra metric to the current trial."""
    metrics = request.node.stash.setdefault(_METRICS, {})

    def record(name: str, value: Metric) -> None:
        checked = _check_metric(name, value)
        if name in metrics:
            raise ValueError(f"metric {name!r} was already recorded in this trial")
        metrics[name] = checked

    return record


@pytest.fixture(autouse=True)
def evalgate_trial() -> int:
    """The 0-based trial index of this item; 0 when evalgate is not enabled."""
    return 0
