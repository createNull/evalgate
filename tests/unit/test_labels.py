"""Labels files and the blind sample: formats, errors, sampling rules."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from evalgate.contract import ResultRecord
from evalgate.contract.model import SCHEMA_ID
from evalgate.judge import (
    Label,
    LabelsError,
    check_labels_match,
    load_labels,
    sample_records,
    save_labels,
)

pytestmark = pytest.mark.unit

SHOW = ["ticket", "reply_draft"]
TIME = datetime(2027, 1, 12, 9, 30, tzinfo=UTC)


def make_label(case: str = "T-031", trial: int = 0, run: str = "run-1") -> Label:
    return Label(
        case_id=case,
        run_id=run,
        trial=trial,
        human_label="good",
        labeled_at=TIME,
    )


def record(
    case: str,
    trial: int = 0,
    *,
    run: str = "run-1",
    variant: str = "weak",
    artifacts: dict[str, Any] | None = None,
) -> ResultRecord:
    if artifacts is None:
        artifacts = {"ticket": f"ticket {case}", "reply_draft": f"reply {case}"}
    return ResultRecord.model_validate(
        {
            "schema": SCHEMA_ID,
            "run_id": run,
            "suite": "ticket-triage/smoke",
            "variant": variant,
            "case_id": case,
            "trial": trial,
            "metrics": {"ok": True},
            "artifacts": artifacts,
        }
    )


def ids(records: list[ResultRecord]) -> list[tuple[str, int]]:
    return [(r.case_id, r.trial) for r in records]


def test_one_label_line_has_the_appendix_d_bytes(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    save_labels(path, [make_label()], replacing=[])
    assert path.read_bytes() == (
        b'{"case_id":"T-031","run_id":"run-1","trial":0,"human_label":"good",'
        b'"labeled_at":"2027-01-12T09:30:00Z"}\n'
    )


def test_label_fields_are_in_the_order_of_the_format() -> None:
    assert list(Label.model_fields) == [
        "case_id",
        "run_id",
        "trial",
        "human_label",
        "labeled_at",
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"trial": "0"},
        {"trial": True},
        {"trial": -1},
        {"human_label": "Good"},
        {"human_label": "judge_label"},
        {"labeled_at": "2027-01-12T09:30:00"},
        {"case_id": ""},
        {"extra": 1},
    ],
)
def test_label_rejects_invalid_fields(change: dict[str, Any]) -> None:
    data = {
        "case_id": "T-031",
        "run_id": "run-1",
        "trial": 0,
        "human_label": "good",
        "labeled_at": TIME,
        **change,
    }
    with pytest.raises(ValidationError):
        Label.model_validate(data)


def test_load_empty_file_gives_no_labels(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    path.write_bytes(b"")
    assert load_labels(path) == []


def test_save_then_load_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    labels = [make_label("T-1"), make_label("T-2", trial=1)]
    save_labels(path, labels, replacing=[])
    assert load_labels(path) == labels


@pytest.mark.parametrize(
    "content, line",
    [
        (b'{"case_id": "T-1"\n', 1),
        (b"\n" + json.dumps({"case_id": "T-1"}).encode() + b"\n", 2),
        (b"\xff\xfe bad\n", 1),
    ],
)
def test_load_errors_name_the_file_and_line(tmp_path: Path, content: bytes, line: int) -> None:
    path = tmp_path / "labels.jsonl"
    path.write_bytes(content)
    with pytest.raises(LabelsError) as caught:
        load_labels(path)
    assert str(caught.value).startswith(f"{path}:{line}: ")


def test_load_refuses_a_second_label_for_the_same_trial(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    save_labels(path, [make_label(), make_label()], replacing=[])
    with pytest.raises(LabelsError, match=rf"{path}:2: .*first is on line 1"):
        load_labels(path)


def test_save_failure_keeps_the_old_file_and_leaves_no_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "labels.jsonl"
    save_labels(path, [make_label("T-1")], replacing=[])
    before = path.read_bytes()

    def fail(_fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        save_labels(path, [make_label("T-1"), make_label("T-2")], replacing=[make_label("T-1")])
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["labels.jsonl"]


@pytest.mark.parametrize("replacing", [[], [make_label("T-1"), make_label("T-2")]])
def test_save_refuses_a_file_that_another_session_changed(
    tmp_path: Path, replacing: list[Label]
) -> None:
    path = tmp_path / "labels.jsonl"
    save_labels(path, [make_label("T-1")], replacing=[])
    before = path.read_bytes()
    with pytest.raises(LabelsError, match="changed by another session"):
        save_labels(path, [make_label("T-3")], replacing=replacing)
    assert path.read_bytes() == before


def test_save_refuses_when_the_earlier_labels_are_gone(tmp_path: Path) -> None:
    with pytest.raises(LabelsError, match="is gone: it held 1 labels"):
        save_labels(tmp_path / "labels.jsonl", [], replacing=[make_label()])


def test_save_into_a_missing_folder_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "none" / "labels.jsonl"
    with pytest.raises(LabelsError, match="labels.jsonl: the folder does not exist"):
        save_labels(path, [], replacing=[])


def test_save_keeps_a_read_only_file(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    save_labels(path, [make_label("T-1")], replacing=[])
    path.chmod(0o400)
    with pytest.raises(PermissionError):
        save_labels(path, [], replacing=[make_label("T-1")])
    assert load_labels(path) == [make_label("T-1")]


def test_save_through_a_symlink_writes_its_target(tmp_path: Path) -> None:
    target, link = tmp_path / "real.jsonl", tmp_path / "link.jsonl"
    target.write_bytes(b"")
    link.symlink_to(target)
    save_labels(link, [make_label()], replacing=[])
    assert link.is_symlink()
    assert load_labels(target) == [make_label()]


def test_check_labels_match_accepts_a_prefix_and_refuses_others() -> None:
    sample = [record("A"), record("B"), record("C")]
    check_labels_match(sample, [])
    check_labels_match(sample, [make_label("A")])
    with pytest.raises(LabelsError, match="another sample"):
        check_labels_match(sample, [make_label("B")])
    for other in [make_label("A", trial=1), make_label("A", run="run-2")]:
        with pytest.raises(LabelsError, match="another sample"):
            check_labels_match(sample, [other])
    with pytest.raises(LabelsError, match="2 labels already, more than --sample"):
        check_labels_match(sample[:1], [make_label("A"), make_label("B")])


def test_sample_is_the_same_for_shuffled_input() -> None:
    records = [record(f"c{i:02d}", trial=t) for i in range(12) for t in range(2)]
    forward = sample_records(records, SHOW, 5, seed=1)
    backward = sample_records(list(reversed(records)), SHOW, 5, seed=1)
    assert ids(forward) == ids(backward)


def test_smaller_sample_is_a_prefix_of_a_bigger_one() -> None:
    records = [record(f"c{i:02d}", trial=t) for i in range(12) for t in range(3)]
    everything = ids(sample_records(records, SHOW, 12, seed=7))
    for n in range(1, 12):
        assert ids(sample_records(records, SHOW, n, seed=7)) == everything[:n]


def test_the_sample_mixes_cases_and_trials_and_depends_on_the_seed() -> None:
    records = [record(f"c{i:02d}", trial=t) for i in range(12) for t in range(3)]
    one, two = (ids(sample_records(records, SHOW, 12, seed=seed)) for seed in (1, 2))
    assert one != two
    assert {trial for _, trial in one} == {0, 1, 2}
    assert [case for case, _ in one] != sorted(case for case, _ in one)


def test_the_sample_does_not_depend_on_the_judge() -> None:
    def judged(good: Any) -> list[ResultRecord]:
        records = []
        for i in range(12):
            plain = json.loads(record(f"c{i:02d}").to_json_line())
            plain["metrics"]["judge_good"] = good(i)
            plain["artifacts"]["judge_label"] = "good" if good(i) else "bad"
            records.append(ResultRecord.model_validate(plain))
        return records

    samples = [
        ids(sample_records(judged(good), SHOW, 6, seed=1))
        for good in (lambda i: i % 2 == 0, lambda i: i < 6, lambda i: None)
    ]
    assert (
        samples[0]
        == samples[1]
        == samples[2]
        == ids(sample_records([record(f"c{i:02d}") for i in range(12)], SHOW, 6, seed=1))
    )


def test_at_most_one_record_per_case() -> None:
    records = [record("A", trial=t) for t in range(3)] + [record("B", trial=0)]
    picked = sample_records(records, SHOW, 2, seed=1)
    assert sorted(r.case_id for r in picked) == ["A", "B"]


def test_a_case_with_one_labelable_trial_uses_that_trial() -> None:
    blank = {"ticket": "t", "reply_draft": "  "}
    records = [record("A", trial=0, artifacts=blank), record("A", trial=1)]
    assert ids(sample_records(records, SHOW, 1, seed=1)) == [("A", 1)]


@pytest.mark.parametrize(
    "artifacts",
    [
        {"ticket": "t"},
        {"ticket": "t", "reply_draft": ""},
        {"ticket": "t", "reply_draft": "   \n"},
        {"ticket": "t", "reply_draft": 3},
        {"ticket": "t", "reply_draft": None},
    ],
)
def test_records_without_text_in_every_shown_field_are_skipped(
    artifacts: dict[str, Any],
) -> None:
    records = [record("A", artifacts=artifacts), record("B")]
    with pytest.raises(LabelsError, match="only 1 cases can be labeled, need 2"):
        sample_records(records, SHOW, 2, seed=1)


@pytest.mark.parametrize("name", ["judge_label", "Judge_Reason", "JUDGE_PROBLEM", "judge"])
def test_judge_fields_cannot_be_shown(name: str) -> None:
    with pytest.raises(LabelsError, match="judge fields are hidden"):
        sample_records([record("A")], ["ticket", name], 1, seed=1)


def test_records_of_two_variants_are_refused() -> None:
    records = [record("A", variant="weak"), record("B", variant="strong")]
    with pytest.raises(LabelsError, match="2 variants"):
        sample_records(records, SHOW, 1, seed=1)


def test_too_few_cases_says_how_many_there_are() -> None:
    with pytest.raises(LabelsError, match="only 2 cases can be labeled, need 3"):
        sample_records([record("A"), record("B")], SHOW, 3, seed=1)


def test_missing_field_is_named_when_no_record_has_it() -> None:
    records = [record("A", artifacts={"ticket": "t"})]
    with pytest.raises(LabelsError, match="no record has a field 'reply_draft'"):
        sample_records(records, SHOW, 1, seed=1)
