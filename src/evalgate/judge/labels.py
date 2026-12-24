"""Human labels of replies (`labels.jsonl`) and the blind sample they are taken from."""

import os
import random
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from evalgate.contract import ResultRecord

HumanLabel = Literal["good", "acceptable", "bad"]
NonEmptyStr = Annotated[str, StringConstraints(strict=True, min_length=1)]
_JUDGE_PREFIX: Final = "judge"


class LabelsError(ValueError):
    """The labels file, or the sample, can't be used."""


class Label(BaseModel):
    """One human label: one line of `labels.jsonl`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: NonEmptyStr
    run_id: NonEmptyStr
    trial: Annotated[int, Field(strict=True, ge=0)]
    human_label: HumanLabel
    labeled_at: AwareDatetime


def _key(label: Label) -> tuple[str, str, int]:
    return (label.run_id, label.case_id, label.trial)


def load_labels(path: Path) -> list[Label]:
    """Read a labels file; every error names the file and the line. An empty file has no labels."""
    labels: list[Label] = []
    line_of: dict[tuple[str, str, int], int] = {}
    with path.open("rb") as handle:
        for number, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise LabelsError(f"{path}:{number}: not valid UTF-8") from exc
            try:
                label = Label.model_validate_json(text)
            except ValidationError as exc:
                problems = "; ".join(
                    f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                    if item["loc"]
                    else item["msg"]
                    for item in exc.errors(include_url=False, include_input=False)
                )
                raise LabelsError(f"{path}:{number}: {problems}") from exc
            if _key(label) in line_of:
                raise LabelsError(
                    f"{path}:{number}: second label for the same run, case and trial; "
                    f"the first is on line {line_of[_key(label)]}"
                )
            line_of[_key(label)] = number
            labels.append(label)
    return labels


def save_labels(path: Path, labels: Sequence[Label], *, replacing: Sequence[Label]) -> None:
    """Replace the labels in `path`, in one step so that a crash never leaves half a file.

    `replacing` is what this session last read or wrote. LabelsError if the file holds
    anything else: a second session would otherwise wipe out the labels of the first.
    """
    path = path.resolve()  # replace the target of a symlink, not the link
    if not path.parent.is_dir():
        raise LabelsError(f"{path}: the folder does not exist")
    if path.exists():
        with path.open("ab"):  # a read-only file is an error, os.replace would ignore that
            pass
        if load_labels(path) != list(replacing):
            raise LabelsError(
                f"{path} was changed by another session, so the last answer was not saved. "
                "Run the same command to go on from what the file holds."
            )
    elif replacing:
        raise LabelsError(f"{path} is gone: it held {len(replacing)} labels")
    text = "".join(f"{label.model_dump_json()}\n" for label in labels)
    # Created with the usual 0666 mode (the umask applies), not mkstemp's private 0600.
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def check_labels_match(sample: Sequence[ResultRecord], labels: Sequence[Label]) -> None:
    """Labels from an earlier session must be the first records of this sample."""
    if len(labels) > len(sample):
        raise LabelsError(f"there are {len(labels)} labels already, more than --sample")
    expected = [(r.run_id, r.case_id, r.trial) for r in sample[: len(labels)]]
    if [_key(label) for label in labels] != expected:
        raise LabelsError(
            "the labels belong to another sample: use the same --results, --show and --seed, "
            "or another --out"
        )


def _has_text(record: ResultRecord, name: str) -> bool:
    value = (record.artifacts or {}).get(name)
    return isinstance(value, str) and value.strip() != ""


def sample_records(
    records: Sequence[ResultRecord], show: Sequence[str], n: int, seed: int
) -> list[ResultRecord]:
    """A seeded sample of n cases, one record each, from the records that can be labeled.

    The same seed and records give the same sample, whatever the order of the records, and a
    bigger n keeps the earlier choices as a prefix.
    """
    for name in show:
        if name.lower().startswith(_JUDGE_PREFIX):
            raise LabelsError(f"--show {name!r}: judge fields are hidden from the labeler")
    variants = sorted({r.variant for r in records})
    if len(variants) > 1:
        raise LabelsError(
            f"the results hold {len(variants)} variants ({', '.join(variants)}): "
            "label one variant at a time"
        )

    by_case: dict[str, list[ResultRecord]] = {}
    for record in sorted(records, key=lambda r: (r.case_id, r.trial)):
        if all(_has_text(record, name) for name in show):
            by_case.setdefault(record.case_id, []).append(record)
    cases = list(by_case)  # in the order of their ids
    if len(cases) < n:
        message = f"only {len(cases)} cases can be labeled, need {n}"
        absent = [name for name in show if not any(name in (r.artifacts or {}) for r in records)]
        if absent:
            message += f"; no record has a field {absent[0]!r}"
        raise LabelsError(message)

    rng = random.Random(seed)
    rng.shuffle(cases)
    return [rng.choice(by_case[case]) for case in cases[:n]]
