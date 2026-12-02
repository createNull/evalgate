"""`python -m simulated.power`: measure the gate's false-alarm rate and power on simulated runs.

Every repetition simulates a baseline and a candidate, runs the real gate on them, and
records the verdicts. The result is written as `docs/power.md`; every number in it comes
from this script.
"""

import argparse
import importlib.metadata
import itertools
import platform
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from evalgate.aggregate import VariantSummary, aggregate_results
from evalgate.gate import (
    ContinuousMetric,
    GateResult,
    Policy,
    PolicyError,
    ProportionMetric,
    evaluate_gate,
    load_policy,
)
from evalgate.stats import wilson_interval
from simulated import core
from simulated.core import SimConfig, simulate
from simulated.records import to_records

DEFAULT_POLICY = Path("examples/simulated/policy.yaml")
DEFAULT_OUT = Path("docs/power.md")
DEFAULT_REPETITIONS = 1000
DEFAULT_SEED = 20261202

MAIN_CASES = (20, 30, 80, 150)
MAIN_TRIALS = (1, 3, 5)
MAIN_DELTAS = (0.0, 0.05, 0.10)
LATENCY_CASES = (20, 30, 80, 150)
LATENCY_TRIALS = (1, 3)
LATENCY_SIGMAS = (0.2, 1.0)
LATENCY_FACTORS = (1.0, 1.25, 1.5)

VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")
WILSON_CONFIDENCE = 0.95
_WILSON = f"{100 * WILSON_CONFIDENCE:g}% Wilson"
_STATISTICAL_KINDS = ("proportion", "continuous")


@dataclass(frozen=True)
class CellKey:
    """One cell of a grid: the simulator settings that vary."""

    cases: int
    trials: int
    delta: float = 0.0
    latency_factor: float = 1.0
    latency_trial_sigma: float = core.LATENCY_TRIAL_SIGMA


@dataclass(frozen=True)
class CellResult:
    key: CellKey
    repetitions: int
    gate: Mapping[str, int]  # overall verdict -> count
    metrics: Mapping[str, Mapping[str, int]]  # metric -> verdict -> count
    mean_true_drop: float
    n_statistical_metrics: int
    bound_confidence: float | None
    interval_confidence: float | None


@dataclass(frozen=True)
class Study:
    main: Sequence[CellResult]
    latency: Sequence[CellResult]


def main_grid(
    cases: Sequence[int] = MAIN_CASES,
    trials: Sequence[int] = MAIN_TRIALS,
    deltas: Sequence[float] = MAIN_DELTAS,
) -> list[CellKey]:
    return [CellKey(c, t, d) for d, c, t in itertools.product(deltas, cases, trials)]


def latency_grid(
    cases: Sequence[int] = LATENCY_CASES,
    trials: Sequence[int] = LATENCY_TRIALS,
    sigmas: Sequence[float] = LATENCY_SIGMAS,
    factors: Sequence[float] = LATENCY_FACTORS,
) -> list[CellKey]:
    return [
        CellKey(c, t, 0.0, f, s) for f, s, c, t in itertools.product(factors, sigmas, cases, trials)
    ]


def derive_sim_seed(master: int, cases: int, trials: int, rep: int) -> int:
    """Simulator seed for (cases, trials, rep): independent of delta, latency factor and sigma,
    so every variant of a cell shares the same random numbers (common random numbers)."""
    ss = np.random.SeedSequence([rep, trials, cases, master])
    return int(ss.generate_state(1)[0])


def _variant(summaries: Sequence[VariantSummary], name: str) -> VariantSummary:
    return next(v for v in summaries if v.variant == name)


def run_repetition(policy: Policy, key: CellKey, master: int, rep: int) -> tuple[GateResult, float]:
    """Simulate, aggregate in memory and gate one repetition; also return the true mean drop."""
    seed = derive_sim_seed(master, key.cases, key.trials, rep)
    sim = simulate(
        SimConfig(
            cases=key.cases,
            trials=key.trials,
            seed=seed,
            delta=key.delta,
            latency_factor=key.latency_factor,
            latency_trial_sigma=key.latency_trial_sigma,
        )
    )
    records = [
        *to_records(sim.baseline, "baseline", seed),
        *to_records(sim.candidate, "candidate", seed),
    ]
    summaries = aggregate_results(records).variants
    result = evaluate_gate(
        policy, _variant(summaries, "baseline"), _variant(summaries, "candidate")
    )
    return result, sim.true_mean_drop


def run_cell(policy: Policy, key: CellKey, repetitions: int, master: int) -> CellResult:
    gate = dict.fromkeys(VERDICTS, 0)
    metrics = {
        name: dict.fromkeys(VERDICTS, 0)
        for name, rule in policy.metrics.items()
        if rule.kind in _STATISTICAL_KINDS
    }
    drop_sum = 0.0
    last: GateResult | None = None
    for rep in range(repetitions):
        last, drop = run_repetition(policy, key, master, rep)
        gate[last.verdict] += 1
        drop_sum += drop
        for mv in last.metrics:
            if mv.metric in metrics and mv.verdict is not None:
                metrics[mv.metric][mv.verdict] += 1
    assert last is not None  # repetitions >= 1
    return CellResult(
        key=key,
        repetitions=repetitions,
        gate=gate,
        metrics=metrics,
        mean_true_drop=drop_sum / repetitions,
        n_statistical_metrics=last.n_statistical_metrics,
        bound_confidence=last.bound_confidence,
        interval_confidence=last.interval_confidence,
    )


def compute_study(
    policy: Policy,
    main_keys: Sequence[CellKey],
    latency_keys: Sequence[CellKey],
    repetitions: int,
    master: int,
    on_cell: Callable[[CellKey, float], None] | None = None,
) -> Study:
    def run(keys: Sequence[CellKey]) -> list[CellResult]:
        out: list[CellResult] = []
        for key in keys:
            start = time.perf_counter()
            out.append(run_cell(policy, key, repetitions, master))
            if on_cell is not None:
                on_cell(key, time.perf_counter() - start)
        return out

    return Study(main=run(main_keys), latency=run(latency_keys))


# ----------------------------------------------------------------------------- rendering


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _rate(count: int, n: int) -> str:
    return _pct(count / n)


def _rate_ci(count: int, n: int) -> str:
    ci = wilson_interval(count, n, confidence=WILSON_CONFIDENCE)
    return f"{_pct(ci.estimate)} [{_pct(ci.low)}, {_pct(ci.high)}]"


def _num(x: float) -> str:
    return f"{x:g}"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _stat_metrics(policy: Policy) -> list[str]:
    return [n for n, r in policy.metrics.items() if r.kind in _STATISTICAL_KINDS]


def _table_false_alarms(policy: Policy, cells: Sequence[CellResult]) -> list[str]:
    names = _stat_metrics(policy)
    header = [
        "cases",
        "trials",
        f"gate FAIL ({_WILSON})",
        "alpha",
        *[f"{n} FAIL / INCONCLUSIVE / PASS" for n in names],
        "gate INCONCLUSIVE",
        "gate PASS",
    ]
    rows = []
    for c in cells:
        n = c.repetitions
        rows.append(
            [
                str(c.key.cases),
                str(c.key.trials),
                _rate_ci(c.gate["FAIL"], n),
                _pct(policy.alpha),
                # All three verdicts, so a reader can see which metric keeps the gate undecided.
                *[
                    " / ".join(_rate(c.metrics[m][v], n) for v in ("FAIL", "INCONCLUSIVE", "PASS"))
                    for m in names
                ],
                _rate(c.gate["INCONCLUSIVE"], n),
                _rate(c.gate["PASS"], n),
            ]
        )
    return _table(header, rows)


def _table_detection(policy: Policy, cells: Sequence[CellResult], alpha_k: str) -> list[str]:
    header = [
        "cases",
        "trials",
        "mean true drop",
        f"gate FAIL ({_WILSON})",
        "gate INCONCLUSIVE",
        "gate PASS",
        f"{policy.primary_metric} PASS ({_WILSON})",
        "alpha/k",
    ]
    rows = []
    for c in cells:
        n = c.repetitions
        rows.append(
            [
                str(c.key.cases),
                str(c.key.trials),
                f"{c.mean_true_drop:.4f}",
                _rate_ci(c.gate["FAIL"], n),
                _rate(c.gate["INCONCLUSIVE"], n),
                _rate(c.gate["PASS"], n),
                _rate_ci(c.metrics[policy.primary_metric]["PASS"], n),
                alpha_k,
            ]
        )
    return _table(header, rows)


def _table_latency(cells: Sequence[CellResult], alpha_k: str) -> list[str]:
    header = ["latency_trial_sigma", "cases", "trials"]
    header += [f"latency_ms FAIL ({_WILSON})", "latency_ms INCONCLUSIVE"]
    header += [f"latency_ms PASS ({_WILSON})", "alpha/k"]
    rows = []
    for c in cells:
        n = c.repetitions
        m = c.metrics["latency_ms"]
        row = [
            _num(c.key.latency_trial_sigma),
            str(c.key.cases),
            str(c.key.trials),
            _rate_ci(m["FAIL"], n),
            _rate(m["INCONCLUSIVE"], n),
            _rate_ci(m["PASS"], n),
            alpha_k,
        ]
        rows.append(row)
    return _table(header, rows)


def _simulator_settings() -> list[str]:
    d = SimConfig(cases=1, trials=1, seed=0)
    return [
        f"- Baseline pass probability per case: Beta(a={_num(d.beta_a)}, b={_num(d.beta_b)}).",
        f"- Candidate: fraction {_num(d.fraction)} of cases degraded by delta (probability"
        " clipped at 0); delta is set per row.",
        f"- Per-case base latency: lognormal, median {_num(core.LATENCY_MEDIAN_MS)} ms,"
        f" sigma {_num(core.LATENCY_CASE_SIGMA)}; trial noise sigma {_num(d.latency_trial_sigma)}"
        " unless the row says otherwise.",
        f"- Per-case base cost: lognormal, median {_num(core.COST_MEDIAN_USD)} USD,"
        f" sigma {_num(core.COST_CASE_SIGMA)}; trial noise sigma {_num(core.COST_TRIAL_SIGMA)}.",
        f"- Candidate latency factor: {_num(d.latency_factor)} unless the row says otherwise.",
    ]


def render_markdown(
    study: Study,
    policy: Policy,
    policy_text: str,
    *,
    command: str,
    master_seed: int,
    repetitions: int,
    versions: Mapping[str, str],
    runtime_seconds: float,
) -> str:
    first = study.main[0] if study.main else study.latency[0]
    k = first.n_statistical_metrics
    alpha_k = _pct(policy.alpha / k)
    latency_rule = policy.metrics["latency_ms"]
    assert isinstance(latency_rule, ContinuousMetric)
    margin = 1 + latency_rule.max_regression_pct / 100
    zero = [c for c in study.main if c.key.delta == 0.0]
    out = [
        "# Power and false-alarm study",
        "",
        "This file is generated by `make power`. Don't edit it by hand.",
        "",
        "## Setup",
        "",
        f"- Command: `{command}`",
        f"- Master seed: {master_seed}",
        f"- Repetitions per cell (R): {repetitions}",
        f"- Statistical metrics (k): {k}",
        f"- alpha: {_pct(policy.alpha)}; alpha/k: {alpha_k}",
        f"- Per-bound confidence (one-sided, 1 - alpha/k): {_conf(first.bound_confidence)}",
        f"- Two-sided interval confidence (1 - 2 alpha/k): {_conf(first.interval_confidence)}",
        f"- Versions: {', '.join(f'{n} {v}' for n, v in versions.items())}",
        f"- Runtime: {runtime_seconds:.1f} s",
        "",
        "Policy, as read by the study:",
        "",
        "```yaml",
        policy_text.rstrip("\n"),
        "```",
        "",
        "Simulator settings:",
        "",
        *_simulator_settings(),
        "",
        "## Method",
        "",
        "A repetition simulates one baseline run and one candidate run of the same cases,"
        " converts them to result records, aggregates them in memory and runs the real gate"
        " (`evaluate_gate`) with the policy above. Each cell of a table repeats this R times and"
        " counts the verdicts.",
        "",
        "The simulator seed of each repetition is derived from the master seed, the number of"
        " cases, the number of trials and the repetition index with NumPy's `SeedSequence`. It"
        " does not depend on delta, the latency factor or the latency noise sigma. These"
        " settings therefore share the same random numbers (common random numbers): within a"
        " repetition, the baseline's pass/fail outcomes and costs are identical across them (its"
        " latency changes only with sigma), and raising delta can only turn candidate passes into"
        " failures. The policy's own bootstrap seed is used unchanged in every gate call.",
        "",
        "The true drop is the mean over cases of baseline pass probability minus candidate pass"
        " probability, averaged over the repetitions of a cell. It can be smaller than delta,"
        " because the candidate probability is clipped at 0.",
        "",
        "All rates are shares of the R repetitions in a cell. The bracketed intervals are"
        f" {_WILSON} score intervals for the rate, computed with `evalgate.stats.wilson_interval`.",
        "",
        "## Table 1: false alarms (delta = 0)",
        "",
        "The candidate is the same system as the baseline. ADR-0001 bounds the gate's false FAIL"
        " rate on an unchanged system by alpha. Each metric's verdict rates are shown for"
        " reference.",
        "",
        *_table_false_alarms(policy, zero),
        "",
    ]
    for delta in sorted({c.key.delta for c in study.main if c.key.delta > 0.0}):
        cells = [c for c in study.main if c.key.delta == delta]
        out += [
            f"## Table 2: candidate worse by delta = {_num(delta)}",
            "",
            f"The candidate loses delta = {_num(delta)} pass probability on every case."
            f" The `{policy.primary_metric}` min_effect is {_num(_min_effect(policy))}."
            " The gate FAIL rate is the detection rate. A FAIL also needs the point estimate to"
            " be worse than min_effect, so when the true drop equals min_effect the FAIL rate"
            " stays near or below one half by construction of the rule, whatever the sample size."
            f" When delta is at least min_effect, a `{policy.primary_metric}` PASS is a false"
            " PASS, which ADR-0001 bounds by alpha/k per metric.",
            "",
            *_table_detection(policy, cells, alpha_k),
            "",
        ]
    factors = sorted({c.key.latency_factor for c in study.latency})
    heaviest_sigma = max(c.key.latency_trial_sigma for c in study.latency)
    out += [
        "## Table 3: latency ratio (delta = 0)",
        "",
        "The candidate's latency is the baseline's times the latency factor, so the factor is"
        " the true ratio of mean latencies. The policy margin is a factor of"
        f" {_num(margin)} (1 + max_regression_pct / 100). At a factor of 1 a `latency_ms` FAIL"
        " is a false FAIL; at a factor at or above the margin a `latency_ms` PASS is a false"
        " PASS. ADR-0001 bounds each by alpha/k per metric. As in Table 2, a FAIL also needs"
        " the estimate beyond the margin, so at a factor equal to the margin the FAIL rate stays"
        " near or below one half by construction of the rule. The ratio interval comes from the"
        " percentile bootstrap, whose limitation with heavy-tailed latency ADR-0001 records; the"
        f" rows with latency_trial_sigma {_num(heaviest_sigma)} are the heaviest-tailed case.",
        "",
    ]
    for factor in factors:
        cells = [c for c in study.latency if c.key.latency_factor == factor]
        out += [
            f"### latency_factor = {_num(factor)}",
            "",
            *_table_latency(cells, alpha_k),
            "",
        ]
    return "\n".join(out)


def _conf(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.2f}%"


def _min_effect(policy: Policy) -> float:
    rule = policy.metrics[policy.primary_metric]
    assert isinstance(rule, ProportionMetric)
    return rule.min_effect


def package_versions() -> dict[str, str]:
    versions = {"Python": platform.python_version()}
    for label, dist in (("NumPy", "numpy"), ("SciPy", "scipy"), ("evalgate", "evalgate")):
        versions[label] = importlib.metadata.version(dist)
    return versions


# ----------------------------------------------------------------------------- CLI


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simulated.power", description=__doc__)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--repetitions", type=int, default=DEFAULT_REPETITIONS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="master seed")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser


SIMULATED_METRICS = ("correct", "latency_ms", "cost_usd")


def policy_problem(policy: Policy) -> str | None:
    """Why the study can't run with this policy, or None. The simulator writes only
    SIMULATED_METRICS, and the tables need a proportion primary metric and `latency_ms`."""
    unknown = sorted(set(policy.metrics) - set(SIMULATED_METRICS))
    if unknown:
        return f"metrics {unknown} are not written by the simulator {list(SIMULATED_METRICS)}"
    if not isinstance(policy.metrics[policy.primary_metric], ProportionMetric):
        return f"primary_metric {policy.primary_metric!r} must be a proportion metric"
    if not isinstance(policy.metrics.get("latency_ms"), ContinuousMetric):
        return "latency_ms must be a continuous metric"
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.repetitions < 1:
        parser.error(f"--repetitions must be >= 1, got {args.repetitions}")
    if args.seed < 0:
        parser.error(f"--seed must be >= 0, got {args.seed}")
    try:
        policy = load_policy(args.policy)
        policy_text = args.policy.read_text(encoding="utf-8")
    except (PolicyError, OSError) as exc:
        parser.error(str(exc))
    # Fail fast: the full study takes minutes, so check what it needs before computing.
    problem = policy_problem(policy)
    if problem is not None:
        parser.error(f"{args.policy}: {problem}")
    if args.out.is_dir():
        parser.error(f"--out {args.out} is a directory")
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        parser.error(str(exc))

    def progress(key: CellKey, seconds: float) -> None:
        print(
            f"cases={key.cases} trials={key.trials} delta={key.delta:g} "
            f"latency_factor={key.latency_factor:g} sigma={key.latency_trial_sigma:g}: "
            f"{seconds:.1f}s",
            file=sys.stderr,
        )

    start = time.perf_counter()
    study = compute_study(
        policy, main_grid(), latency_grid(), args.repetitions, args.seed, on_cell=progress
    )
    runtime = time.perf_counter() - start
    command = (
        f"uv run --all-packages python -m simulated.power --policy {args.policy}"
        f" --repetitions {args.repetitions} --seed {args.seed}"
    )
    text = render_markdown(
        study,
        policy,
        policy_text,
        command=command,
        master_seed=args.seed,
        repetitions=args.repetitions,
        versions=package_versions(),
        runtime_seconds=runtime,
    )
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    except OSError as exc:
        parser.error(str(exc))
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
