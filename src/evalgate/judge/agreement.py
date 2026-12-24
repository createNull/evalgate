"""How well an LLM judge agrees with a labels file: measured, written and read back as JSON."""

import math
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from evalgate.contract import ResultRecord
from evalgate.judge.labels import HumanLabel, Label
from evalgate.stats import cohen_kappa, cohen_kappa_interval

AGREEMENT_SCHEMA: Final = "evalgate.judge-agreement/v1"
# The order of the rows and columns of the confusion matrix.
CATEGORIES: Final[tuple[HumanLabel, ...]] = get_args(HumanLabel)
CONFIDENCE: Final = 0.95
N_RESAMPLES: Final = 10_000

Count = Annotated[int, Field(ge=0)]
Row = tuple[Count, Count, Count]
Matrix = tuple[Row, Row, Row]
Kappa = Annotated[float, Field(ge=-1, le=1)] | None


class AgreementError(ValueError):
    """The agreement can't be measured, or its report can't be used."""


class _Frozen(BaseModel):
    # Strict: a number in quotes in a report means that somebody edited it.
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


class AgreementView(_Frozen):
    """The agreement under one way of counting categories."""

    agreement_share: Annotated[float, Field(ge=0, le=1)]
    kappa: Kappa
    kappa_low: Kappa
    kappa_high: Kappa


class Disagreement(_Frozen):
    case_id: str
    trial: Count
    label: HumanLabel
    judge_label: HumanLabel


def _items(matrix: Matrix) -> tuple[list[int], list[int]]:
    """The category numbers of both sides, one pair per compared reply."""
    pairs = [(i, j) for i, row in enumerate(matrix) for j, n in enumerate(row) for _ in range(n)]
    return [i for i, _ in pairs], [j for _, j in pairs]


def _good_or_not(values: Sequence[int]) -> list[int]:
    """0 for good, 1 for acceptable or bad: what a `judge_good` metric counts."""
    return [min(value, 1) for value in values]


def _share(a: Sequence[int], b: Sequence[int]) -> float:
    return sum(x == y for x, y in zip(a, b, strict=True)) / len(a)


def _view(a: Sequence[int], b: Sequence[int], *, seed: int) -> AgreementView:
    kappa = cohen_kappa(a, b)
    # One reply has no interval: there is nothing to resample.
    interval = (
        cohen_kappa_interval(a, b, confidence=CONFIDENCE, n_resamples=N_RESAMPLES, seed=seed)
        if len(a) > 1
        else None
    )
    return AgreementView(
        agreement_share=_share(a, b),
        kappa=kappa,
        kappa_low=interval.low if interval else None,
        kappa_high=interval.high if interval else None,
    )


def _same(stored: float | None, computed: float | None) -> bool:
    if stored is None or computed is None:
        return stored is computed
    return math.isclose(stored, computed, rel_tol=0, abs_tol=1e-9)


class Agreement(_Frozen):
    """The report of `evalgate judge-agreement`, and what a policy's judge.agreement names."""

    schema_version: Literal["evalgate.judge-agreement/v1"] = Field(alias="schema")
    suite: str
    variant: str
    run_ids: list[str]
    judge_field: str
    n_labels: Count
    n_compared: Annotated[int, Field(ge=1)]
    n_without_judge_label: Count
    # Rows: the labels file; columns: the judge; both in the order good, acceptable, bad.
    confusion_matrix: Matrix
    three_labels: AgreementView
    # The gate uses this kappa: `judge_good` only tells good from the rest.
    gate_good_or_not_good: AgreementView
    confidence: Annotated[float, Field(gt=0, lt=1)]
    n_resamples: Annotated[int, Field(ge=1)]
    seed: Count
    disagreements: list[Disagreement]

    @model_validator(mode="after")
    def _numbers_fit(self) -> "Agreement":
        """Refuse a report whose counts, shares and kappas don't follow from each other (a hand
        edit). The interval ends and the settings aren't checked: the gate doesn't use them.
        """
        if self.n_compared + self.n_without_judge_label != self.n_labels:
            raise ValueError("n_compared and n_without_judge_label don't add up to n_labels")
        if sum(map(sum, self.confusion_matrix)) != self.n_compared:
            raise ValueError("confusion_matrix doesn't sum to n_compared")
        off_diagonal = {
            (row, column): n
            for row, counts in zip(CATEGORIES, self.confusion_matrix, strict=True)
            for column, n in zip(CATEGORIES, counts, strict=True)
            if row != column and n
        }
        if Counter((d.label, d.judge_label) for d in self.disagreements) != off_diagonal:
            raise ValueError("disagreements don't match confusion_matrix")
        a, b = _items(self.confusion_matrix)
        for name, view, first, second in (
            ("three_labels", self.three_labels, a, b),
            ("gate_good_or_not_good", self.gate_good_or_not_good, _good_or_not(a), _good_or_not(b)),
        ):
            if not _same(view.agreement_share, _share(first, second)):
                raise ValueError(f"{name}.agreement_share doesn't match confusion_matrix")
            kappa = cohen_kappa(first, second)
            if not _same(view.kappa, kappa):
                raise ValueError(f"{name}.kappa doesn't match confusion_matrix")
            has_interval = kappa is not None and self.n_compared > 1
            if (view.kappa_low is None) == has_interval or (
                view.kappa_high is None
            ) == has_interval:
                raise ValueError(f"{name}: kappa_low and kappa_high don't fit kappa")
        return self


def measure_agreement(
    records: Sequence[ResultRecord], labels: Sequence[Label], judge_field: str, *, seed: int
) -> Agreement:
    """Compare each label with the judge's label in `artifacts[judge_field]` of its record.

    Joined by (run_id, case_id, trial). A record without a judge label (the judge's answer
    was unusable) is left out of every number and counted.
    """
    if not labels:
        raise AgreementError("the labels file has no labels")
    for what, values in (
        ("variant", sorted({r.variant for r in records})),
        ("suite", sorted({r.suite for r in records})),
    ):
        if len(values) > 1:
            raise AgreementError(
                f"the results hold {len(values)} {what}s ({', '.join(values)}): "
                f"measure one {what} at a time"
            )
    by_key = {(r.run_id, r.case_id, r.trial): r for r in records}
    lost = [x for x in labels if (x.run_id, x.case_id, x.trial) not in by_key]
    if lost:
        first = lost[0]
        raise AgreementError(
            f"{len(lost)} label(s) have no record in the results, for example run "
            f"{first.run_id!r}, case {first.case_id!r}, trial {first.trial}"
        )

    matrix = [[0] * len(CATEGORIES) for _ in CATEGORIES]
    disagreements: list[Disagreement] = []
    for label in labels:
        record = by_key[label.run_id, label.case_id, label.trial]
        judged = (record.artifacts or {}).get(judge_field)
        if judged is None:
            continue
        if judged not in CATEGORIES:
            raise AgreementError(
                f"case {label.case_id!r}, trial {label.trial}: {judge_field} is {judged!r}, "
                f"not {', '.join(CATEGORIES)}"
            )
        matrix[CATEGORIES.index(label.human_label)][CATEGORIES.index(judged)] += 1
        if judged != label.human_label:
            disagreements.append(
                Disagreement(
                    case_id=label.case_id,
                    trial=label.trial,
                    label=label.human_label,
                    judge_label=judged,
                )
            )
    n_compared = sum(map(sum, matrix))
    if n_compared == 0:
        raise AgreementError(f"no labeled record has a value in the field {judge_field!r}")

    good, acceptable, bad = ((row[0], row[1], row[2]) for row in matrix)
    confusion: Matrix = (good, acceptable, bad)
    # From the matrix, so that the order of the labels file can't change the intervals.
    a, b = _items(confusion)
    return Agreement(
        schema=AGREEMENT_SCHEMA,
        suite=records[0].suite,
        variant=records[0].variant,
        run_ids=sorted({x.run_id for x in labels}),
        judge_field=judge_field,
        n_labels=len(labels),
        n_compared=n_compared,
        n_without_judge_label=len(labels) - n_compared,
        confusion_matrix=confusion,
        three_labels=_view(a, b, seed=seed),
        gate_good_or_not_good=_view(_good_or_not(a), _good_or_not(b), seed=seed),
        confidence=CONFIDENCE,
        n_resamples=N_RESAMPLES,
        seed=seed,
        disagreements=sorted(disagreements, key=lambda d: (d.case_id, d.trial, d.label)),
    )


def load_agreement(path: Path) -> Agreement:
    """Read a JSON agreement report; AgreementError names the file."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AgreementError(f"{path}: cannot read the agreement report: {exc}") from exc
    try:
        return Agreement.model_validate_json(text)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc']) or '(root)'}: {item['msg']}"
            for item in exc.errors(include_url=False, include_input=False)
        )
        raise AgreementError(f"{path}: invalid agreement report: {problems}") from exc
