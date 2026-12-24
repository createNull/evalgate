"""The logic of a study, without files or subprocesses: which runs there are, how long they
take, what is gated against what, and which tags changed."""

from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from evalgate.aggregate import VariantSummary
from evalgate.contract import ResultRecord
from evalgate.gate import GateResult, Policy, Verdict, evaluate_gate, judge_basis, refused_metrics
from evalgate.mutate.config import BASELINE, MutantsConfig

LATENCY_METRIC = "latency_ms"
Tags = Mapping[str, frozenset[str]]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Run(_Frozen):
    """One results file: the baseline, an A/A run or a mutant."""

    name: str
    summary: VariantSummary
    tags: dict[str, frozenset[str]]
    git_shas: list[str]


class MutantResult(_Frozen):
    variant: str
    description: str
    verdict: Verdict
    killed: bool
    failing_metrics: list[str]
    changed_tags: list[str]


class AAResult(_Frozen):
    baseline: str
    candidate: str
    verdict: Verdict
    false_alarm: bool
    # Every failing metric is a hard one: a real event in the candidate, outside `alpha`.
    hard_only: bool
    failing_metrics: list[str]


class TagChange(_Frozen):
    variant: str
    tags: list[str]


class RunInfo(_Frozen):
    variant: str
    run_ids: list[str]
    git_shas: list[str]


class StudyResult(_Frozen):
    suite: str
    baseline_variant: str
    baseline_cases: int
    baseline_records: int
    on_inconclusive: Literal["warn", "fail"]
    n_mutants: int
    n_killed: int
    mutants: list[MutantResult]
    aa_runs: int
    n_comparisons: int
    n_false_alarms: int
    comparisons: list[AAResult]
    tags_recorded: bool
    mutants_tagged_like_unchanged: list[str]
    aa_runs_with_changed_tags: list[TagChange]
    # Filled only if the study's own runs (all but the baseline) have more than one.
    mixed_git_shas: list[str]
    runs: list[RunInfo]
    # Judge metrics that the gate didn't use, with the reason. Left out of the JSON when
    # empty, so reports of policies without a judge don't change.
    unused_metrics: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)
    judge: str | None = Field(default=None, exclude_if=lambda v: v is None)


def aa_names(aa_runs: int) -> list[str]:
    return [f"aa-{number}" for number in range(1, aa_runs + 1)]


def run_order(config: MutantsConfig) -> list[str]:
    """Half of the A/A runs (rounded up) before the mutants and the rest after, so that drift
    during a long study shows up in the A/A comparison."""
    aa = aa_names(config.aa_runs)
    before = (len(aa) + 1) // 2
    return [*aa[:before], *(v.name for v in config.variants), *aa[before:]]


def aa_pairs(aa_runs: int) -> list[tuple[str, str]]:
    """Every pair among the baseline and the A/A runs once, the earlier one first."""
    return list(combinations([BASELINE, *aa_names(aa_runs)], 2))


def tag_values(records: Sequence[ResultRecord]) -> dict[str, frozenset[str]]:
    values: dict[str, set[str]] = {}
    for record in records:
        for name, value in (record.tags or {}).items():
            values.setdefault(name, set()).add(value)
    return {name: frozenset(found) for name, found in values.items()}


def changed_tags(baseline: Tags, other: Tags) -> list[str]:
    """The tags whose set of values differs, one that only one run has included."""
    return sorted(
        name for name in baseline.keys() | other.keys() if baseline.get(name) != other.get(name)
    )


def mean_latency_ms(summary: VariantSummary) -> float | None:
    """The mean `latency_ms` of a run without nulls; None if there is none."""
    return next((m.mean for m in summary.metrics if m.metric == LATENCY_METRIC), None)


def estimate_minutes(
    *, commands: int, cases: int, trials: int, latency_ms: float, extra_ms: float
) -> float:
    return commands * cases * trials * (latency_ms + extra_ms) / 60_000


def estimate_refusal(minutes: float | None, max_minutes: float | None) -> str | None:
    """Why the study needs `--yes`, or None if it can start without."""
    if max_minutes is None:
        return "max_minutes is null: check the estimate, then pass --yes"
    if minutes is None:
        return f"the baseline has no {LATENCY_METRIC}, so there is no estimate: pass --yes"
    if minutes > max_minutes:
        return (
            f"the estimate of {minutes:.1f} minutes is above max_minutes ({max_minutes:g}): "
            "raise max_minutes or pass --yes"
        )
    return None


def child_environment(
    environ: Mapping[str, str], config: MutantsConfig, name: str
) -> dict[str, str]:
    """`environ` without any variable that a variant sets, plus this variant's own."""
    switched = {key for variant in config.variants for key in variant.env}
    env = {key: value for key, value in environ.items() if key not in switched}
    for variant in config.variants:
        if variant.name == name:
            env.update(variant.env)
    return env


def run_definition(config: MutantsConfig, name: str) -> tuple[str, str, int, dict[str, str]]:
    """What decides the results of a run, so that a finished file is reused only for the same."""
    return config.suite, config.command, config.trials, child_environment({}, config, name)


def tagged_like_unchanged(name: str, aa_runs: int, runs: Mapping[str, Run]) -> bool:
    """Whether a mutant's tags are the same as the baseline's or as an A/A run's."""
    unchanged = [BASELINE, *aa_names(aa_runs)]
    return any(not changed_tags(runs[other].tags, runs[name].tags) for other in unchanged)


def _failing(result: GateResult) -> list[str]:
    return [m.metric for m in result.metrics if m.verdict == "FAIL"]


def _mutant_results(
    config: MutantsConfig, policy: Policy, runs: Mapping[str, Run]
) -> list[MutantResult]:
    baseline = runs[BASELINE]
    results = []
    for variant in config.variants:
        run = runs[variant.name]
        gate = evaluate_gate(policy, baseline.summary, run.summary)
        results.append(
            MutantResult(
                variant=variant.name,
                description=variant.description,
                verdict=gate.verdict,
                # INCONCLUSIVE never kills, even if it blocks: nothing was detected.
                killed=gate.verdict == "FAIL",
                failing_metrics=_failing(gate),
                changed_tags=changed_tags(baseline.tags, run.tags),
            )
        )
    return results


def _aa_results(aa_runs: int, policy: Policy, runs: Mapping[str, Run]) -> list[AAResult]:
    results = []
    for first, second in aa_pairs(aa_runs):
        gate = evaluate_gate(policy, runs[first].summary, runs[second].summary)
        failing = _failing(gate)
        results.append(
            AAResult(
                baseline=first,
                candidate=second,
                verdict=gate.verdict,
                false_alarm=gate.verdict == "FAIL",
                hard_only=bool(failing) and all(policy.metrics[m].kind == "hard" for m in failing),
                failing_metrics=failing,
            )
        )
    return results


def build_study(config: MutantsConfig, policy: Policy, runs: Mapping[str, Run]) -> StudyResult:
    """Gate every mutant and every A/A pair. `runs` holds the baseline and all planned runs."""
    mutants = _mutant_results(config, policy, runs)
    comparisons = _aa_results(config.aa_runs, policy, runs)
    tagged = any(run.tags for run in runs.values())
    aa_changes = [
        TagChange(variant=name, tags=changed)
        for name in aa_names(config.aa_runs)
        if (changed := changed_tags(runs[BASELINE].tags, runs[name].tags))
    ]
    baseline = runs[BASELINE].summary
    shas = sorted({sha for name in run_order(config) for sha in runs[name].git_shas})
    return StudyResult(
        suite=config.suite,
        baseline_variant=baseline.variant,
        baseline_cases=baseline.n_cases,
        baseline_records=baseline.n_records,
        on_inconclusive=policy.on_inconclusive,
        n_mutants=len(mutants),
        n_killed=sum(m.killed for m in mutants),
        mutants=mutants,
        aa_runs=config.aa_runs,
        n_comparisons=len(comparisons),
        n_false_alarms=sum(c.false_alarm for c in comparisons),
        comparisons=comparisons,
        tags_recorded=tagged,
        mutants_tagged_like_unchanged=[
            m.variant
            for m in mutants
            if tagged and tagged_like_unchanged(m.variant, config.aa_runs, runs)
        ],
        aa_runs_with_changed_tags=aa_changes,
        mixed_git_shas=shas if len(shas) > 1 else [],
        runs=[
            RunInfo(variant=name, run_ids=runs[name].summary.run_ids, git_shas=runs[name].git_shas)
            for name in [BASELINE, *aa_names(config.aa_runs), *(v.name for v in config.variants)]
        ],
        unused_metrics=refused_metrics(policy),
        judge=judge_basis(policy),
    )
