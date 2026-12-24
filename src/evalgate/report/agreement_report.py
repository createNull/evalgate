"""Markdown and JSON reports of a judge's agreement with a labels file."""

import json

from evalgate.judge import CATEGORIES, Agreement, AgreementView
from evalgate.report.markdown import _DASH, _code, _rate

_VIEW_HEADER = "| View | Agreement | Kappa | {confidence} interval of kappa |"
_VIEW_ALIGN = "|---|---:|---:|---:|"
_DISAGREEMENT_HEADER = "| Case | Trial | Labels file | Judge |"
_DISAGREEMENT_ALIGN = "|---|---:|---|---|"
_GATE_VIEW = "Good or not good (the gate uses this)"


def _kappa(value: float | None) -> str:
    return _DASH if value is None else f"{value:.4f}"


def _view_row(name: str, view: AgreementView, n: int) -> str:
    interval = (
        _DASH
        if view.kappa_low is None
        else f"{_kappa(view.kappa_low)} to {_kappa(view.kappa_high)}"
    )
    agreed = f"{round(view.agreement_share * n)} of {n} ({_rate(view.agreement_share)})"
    return f"| {name} | {agreed} | {_kappa(view.kappa)} | {interval} |"


def _views(agreement: Agreement) -> str:
    views = [
        (_GATE_VIEW, agreement.gate_good_or_not_good),
        ("Three labels", agreement.three_labels),
    ]
    confidence = f"{agreement.confidence * 100:g}%"
    table = "\n".join(
        [
            _VIEW_HEADER.format(confidence=confidence),
            _VIEW_ALIGN,
            *(_view_row(name, view, agreement.n_compared) for name, view in views),
        ]
    )
    notes = [
        f"The interval is a percentile bootstrap over the compared replies "
        f"({agreement.n_resamples} resamples, seed {agreement.seed}). With few replies it is "
        "wide. If every resample gives the same kappa, for example because the two sides agree "
        "on every reply, it has no width, but that doesn't make kappa certain."
    ]
    notes += [
        f"Kappa is undefined for “{name}”: the labels file and the judge both put every "
        "compared reply in one and the same category, so agreement by chance is already 100%."
        for name, view in views
        if view.kappa is None
    ]
    return "\n\n".join([table, *notes])


def _confusion(agreement: Agreement) -> str:
    lines = [
        "| Labels file \\ judge | " + " | ".join(CATEGORIES) + " |",
        "|---|" + "---:|" * len(CATEGORIES),
    ]
    for name, row in zip(CATEGORIES, agreement.confusion_matrix, strict=True):
        lines.append(f"| {name} | " + " | ".join(str(n) for n in row) + " |")
    return "\n".join(lines)


def _disagreements(agreement: Agreement) -> str:
    if not agreement.disagreements:
        return "None."
    rows = [
        f"| {_code(d.case_id, in_table=True)} | {d.trial} | {d.label} | {d.judge_label} |"
        for d in agreement.disagreements
    ]
    return "\n".join([_DISAGREEMENT_HEADER, _DISAGREEMENT_ALIGN, *rows])


def render_agreement_markdown(agreement: Agreement) -> str:
    """Render the agreement as Markdown; the same input always gives the same text."""
    runs = ", ".join(_code(run_id, in_table=False) for run_id in agreement.run_ids)
    header = "\n".join(
        [
            f"- Suite: {_code(agreement.suite, in_table=False)}",
            f"- Variant: {_code(agreement.variant, in_table=False)}",
            f"- Runs: {runs}",
            f"- Judge field: {_code(agreement.judge_field, in_table=False)}",
            f"- Labels: {agreement.n_labels}; compared: {agreement.n_compared}; without a "
            f"usable judge label: {agreement.n_without_judge_label}",
        ]
    )
    blocks = [
        "# evalgate judge agreement",
        header,
        _views(agreement),
        "## Confusion matrix\n\n" + _confusion(agreement),
        "## Disagreements\n\n" + _disagreements(agreement),
    ]
    return "\n\n".join(blocks) + "\n"


def render_agreement_json(agreement: Agreement) -> str:
    """Render the agreement as indented JSON with a trailing newline."""
    payload = agreement.model_dump(mode="json", by_alias=True)
    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
