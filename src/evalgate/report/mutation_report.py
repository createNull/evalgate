"""Markdown and JSON reports of a mutation study, tagged with their own schema name."""

import json
from collections.abc import Sequence
from typing import Final

from evalgate.mutate import AAResult, MutantResult, RunInfo, StudyResult
from evalgate.report.gate_report import _judge, _not_used
from evalgate.report.markdown import _DASH, _code

MUTATION_REPORT_SCHEMA: Final = "evalgate.mutation/v1"

_KILL_HEADER = "| Variant | Description | Verdict | Killed | Failing metrics | Changed tags |"
_KILL_ALIGN = "|---|---|---|---|---|---|"
_AA_HEADER = "| Baseline | Candidate | Verdict | Failing metrics |"
_AA_ALIGN = "|---|---|---|---|"
_RUNS_HEADER = "| Run | Run id | Git sha |"
_RUNS_ALIGN = "|---|---|---|"


def _metrics(names: Sequence[str]) -> str:
    return ", ".join(f"`{name}`" for name in names) or _DASH


def _codes(values: Sequence[str], *, in_table: bool = True) -> str:
    return ", ".join(_code(value, in_table=in_table) for value in values) or _DASH


def _kill_row(m: MutantResult) -> str:
    cells = [
        f"`{m.variant}`",
        _code(m.description, in_table=True),
        m.verdict,
        "yes" if m.killed else "no",
        _metrics(m.failing_metrics),
        _codes(m.changed_tags),
    ]
    return "| " + " | ".join(cells) + " |"


def _aa_row(c: AAResult) -> str:
    return f"| `{c.baseline}` | `{c.candidate}` | {c.verdict} | {_metrics(c.failing_metrics)} |"


def _aa_section(study: StudyResult) -> str:
    if not study.comparisons:
        return "## A/A runs\n\nFalse alarms weren't measured: the study has no A/A runs."
    table = "\n".join([_AA_HEADER, _AA_ALIGN, *(_aa_row(c) for c in study.comparisons)])
    text = (
        f"## A/A runs\n\n{table}\n\n"
        f"False alarms: {study.n_false_alarms} of {study.n_comparisons} comparisons. "
        "Pairs that share a run aren't independent."
    )
    if hard := sum(c.hard_only for c in study.comparisons):
        text += (
            f" Failed only on a hard metric: {hard}. That is a real violation in one run, "
            "which `alpha` doesn't cover."
        )
    return text


def _warnings(study: StudyResult) -> list[str]:
    lines = [
        f"- `{name}`: its tags are the same as an unchanged run's, so its switch may never "
        "have reached the system."
        for name in study.mutants_tagged_like_unchanged
    ]
    lines += [
        f"- `{change.variant}`: tags differ from the baseline's "
        f"({_codes(change.tags, in_table=False)}), so it may not be the same system."
        for change in study.aa_runs_with_changed_tags
    ]
    if study.mixed_git_shas:
        lines.append(
            f"- The study's runs come from different commits "
            f"({_codes(study.mixed_git_shas, in_table=False)}), so a verdict may show a code "
            "change instead of the mutation."
        )
    return lines


def _runs_row(run: RunInfo) -> str:
    return f"| `{run.variant}` | {_codes(run.run_ids)} | {_codes(run.git_shas)} |"


def _header(study: StudyResult) -> str:
    lines = [
        f"- Suite: {_code(study.suite, in_table=False)}",
        f"- Baseline: {_code(study.baseline_variant, in_table=False)}, "
        f"{study.baseline_records} results from {study.baseline_cases} cases",
    ]
    if study.on_inconclusive == "fail":
        lines.append(
            "- This policy also blocks on INCONCLUSIVE. That counts neither as killed nor as a "
            "false alarm here."
        )
    if study.unused_metrics:
        lines.append(_not_used(study.unused_metrics))
    if study.judge:
        lines.append(_judge(study.judge))
    return "\n".join(lines)


def render_mutation_markdown(study: StudyResult) -> str:
    """Render the study as Markdown; the same input always gives the same text."""
    kills = "\n".join([_KILL_HEADER, _KILL_ALIGN, *(_kill_row(m) for m in study.mutants)])
    blocks = [
        "# evalgate mutation study",
        _header(study),
        f"## Mutants\n\n{kills}\n\n"
        f"Mutation score: {study.n_killed} of {study.n_mutants} (killed means the verdict "
        "is FAIL).",
        _aa_section(study),
    ]
    if warnings := _warnings(study):
        blocks.append("## Warnings\n\n" + "\n".join(warnings))
    runs = "\n".join([_RUNS_HEADER, _RUNS_ALIGN, *(_runs_row(r) for r in study.runs)])
    blocks.append(f"## Runs\n\n{runs}")
    return "\n\n".join(blocks) + "\n"


def render_mutation_json(study: StudyResult) -> str:
    """Render the study as indented JSON with a trailing newline."""
    payload = {"schema": MUTATION_REPORT_SCHEMA, **study.model_dump(mode="json")}
    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
