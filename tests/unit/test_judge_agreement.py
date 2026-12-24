"""Judge agreement: measuring it, its report, and `evalgate judge-agreement`. Made-up data."""

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from evalgate.cli import app
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.judge import (
    Agreement,
    AgreementError,
    Label,
    load_agreement,
    measure_agreement,
)
from evalgate.report import render_agreement_json, render_agreement_markdown
from evalgate.stats import cohen_kappa_interval

pytestmark = pytest.mark.unit

runner = CliRunner()


@pytest.fixture(autouse=True)
def few_resamples(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("evalgate.judge.agreement.N_RESAMPLES", 100)


def record(case: str, judged: object = "good", **changes: Any) -> ResultRecord:
    data: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "run_id": "run-1",
        "suite": "made/up",
        "variant": "baseline",
        "case_id": case,
        "trial": 0,
        "metrics": {"ok": True},
        "artifacts": {"judge_label": judged},
    }
    return ResultRecord.model_validate(data | changes)


def label(case: str, value: str = "good", **changes: Any) -> Label:
    data: dict[str, Any] = {
        "case_id": case,
        "run_id": "run-1",
        "trial": 0,
        "human_label": value,
        "labeled_at": "2027-01-01T00:00:00Z",
    }
    return Label.model_validate_json(json.dumps(data | changes))


# (labels file, judge). Three labels: 4 of 7 agree. Good or not: 5 of 7 agree.
PAIRS = [
    ("good", "good"),
    ("good", "good"),
    ("good", "bad"),
    ("acceptable", "bad"),
    ("acceptable", "good"),
    ("bad", "bad"),
    ("bad", "bad"),
]


def data(pairs: list[tuple[str, str]] = PAIRS) -> tuple[list[ResultRecord], list[Label]]:
    cases = [f"c{i}" for i in range(len(pairs))]
    return (
        [record(case, judged) for case, (_, judged) in zip(cases, pairs, strict=True)],
        [label(case, value) for case, (value, _) in zip(cases, pairs, strict=True)],
    )


def measure(pairs: list[tuple[str, str]] = PAIRS) -> Agreement:
    records, labels = data(pairs)
    return measure_agreement(records, labels, "judge_label", seed=0)


def test_numbers_by_hand() -> None:
    result = measure()
    assert result.confusion_matrix == ((2, 0, 1), (1, 0, 1), (0, 0, 2))
    assert (result.n_labels, result.n_compared, result.n_without_judge_label) == (7, 7, 0)
    assert result.run_ids == ["run-1"]
    assert (result.confidence, result.n_resamples, result.seed) == (0.95, 100, 0)
    # p_o = 4/7; rows 3, 2, 2 and columns 3, 0, 4 give p_e = (9 + 0 + 8)/49.
    assert result.three_labels.agreement_share == pytest.approx(4 / 7)
    assert result.three_labels.kappa == pytest.approx((28 - 17) / (49 - 17))
    # Good or not: table [[2, 1], [1, 3]], p_o = 5/7, p_e = (9 + 16)/49.
    assert result.gate_good_or_not_good.agreement_share == pytest.approx(5 / 7)
    assert result.gate_good_or_not_good.kappa == pytest.approx((35 - 25) / (49 - 25))
    low, high = result.gate_good_or_not_good.kappa_low, result.gate_good_or_not_good.kappa_high
    assert low is not None and high is not None and low < high
    assert [(d.case_id, d.label, d.judge_label) for d in result.disagreements] == [
        ("c2", "good", "bad"),
        ("c3", "acceptable", "bad"),
        ("c4", "acceptable", "good"),
    ]


def test_joined_by_run_case_and_trial() -> None:
    records = [
        record("c", "bad"),
        record("c", "good", trial=1),
        record("d", "acceptable", run_id="run-2"),
    ]
    labels = [label("d", "acceptable", run_id="run-2"), label("c", "good", trial=1)]
    result = measure_agreement(records, labels, "judge_label", seed=0)
    assert result.confusion_matrix == ((1, 0, 0), (0, 1, 0), (0, 0, 0))
    assert result.run_ids == ["run-1", "run-2"]


def test_the_order_of_the_inputs_does_not_matter() -> None:
    records, labels = data(PAIRS * 4)
    first = measure_agreement(records, labels, "judge_label", seed=0)
    assert measure_agreement(records[::-1], labels[::-1], "judge_label", seed=0) == first


def test_each_view_has_its_own_interval_with_the_given_seed() -> None:
    records, labels = data(PAIRS * 4)
    result = measure_agreement(records, labels, "judge_label", seed=3)
    order = ("good", "acceptable", "bad")
    # The items are resampled in the order of the matrix cells.
    items = sorted((order.index(value), order.index(judged)) for value, judged in PAIRS * 4)
    a, b = [x for x, _ in items], [y for _, y in items]
    for view, first, second in (
        (result.three_labels, a, b),
        (result.gate_good_or_not_good, [min(x, 1) for x in a], [min(x, 1) for x in b]),
    ):
        expected = cohen_kappa_interval(first, second, confidence=0.95, n_resamples=100, seed=3)
        assert expected is not None
        assert (view.kappa_low, view.kappa_high) == (expected.low, expected.high)


def test_disagreements_are_sorted_by_case_across_runs() -> None:
    records = [record("b", "bad"), record("a", "bad", run_id="run-2")]
    labels = [label("b"), label("a", run_id="run-2")]
    result = measure_agreement(records, labels, "judge_label", seed=0)
    assert [d.case_id for d in result.disagreements] == ["a", "b"]


@pytest.mark.parametrize("artifacts", [{}, {"judge_label": None}, {"other": "good"}])
def test_unusable_judge_answers_are_left_out_and_counted(artifacts: object) -> None:
    records, labels = data()
    records.append(record("z", artifacts=artifacts))
    labels.append(label("z", "bad"))
    result = measure_agreement(records, labels, "judge_label", seed=0)
    assert (result.n_labels, result.n_compared, result.n_without_judge_label) == (8, 7, 1)
    assert result.confusion_matrix == measure().confusion_matrix
    assert result.three_labels == measure().three_labels
    assert "without a usable judge label: 1" in render_agreement_markdown(result)


def test_a_record_without_artifacts_is_left_out_too() -> None:
    records, labels = data()
    bare = record("y").model_dump(by_alias=True, exclude={"artifacts"}, exclude_none=True)
    records.append(ResultRecord.model_validate(bare))
    labels.append(label("y"))
    result = measure_agreement(records, labels, "judge_label", seed=0)
    assert (result.n_compared, result.n_without_judge_label) == (7, 1)


def test_one_compared_reply_has_no_interval() -> None:
    result = measure([("good", "bad")])
    assert result.three_labels.kappa == 0
    assert result.three_labels.kappa_low is None
    text = render_agreement_markdown(result)
    assert "| 0 of 1 (0.0%) | 0.0000 | — |" in text
    assert "undefined" not in text
    assert Agreement.model_validate_json(render_agreement_json(result)) == result


@pytest.mark.parametrize(
    "records, labels, message",
    [
        ([record("c")], [], "no labels"),
        ([record("c")], [label("c"), label("d")], "1 label\\(s\\) have no record.*'d'"),
        ([record("c")], [label("c", trial=1)], "no record"),
        ([record("c")], [label("c", run_id="run-2")], "no record"),
        ([record("c"), record("d", variant="weak")], [label("c")], "2 variants"),
        ([record("c"), record("d", suite="other")], [label("c")], "2 suites"),
        ([record("c", "Good")], [label("c")], "'c', trial 0: judge_label is 'Good'"),
        ([record("c", 1)], [label("c")], "judge_label is 1"),
        ([record("c", None)], [label("c")], "no labeled record has a value"),
    ],
)
def test_errors(records: list[ResultRecord], labels: list[Label], message: str) -> None:
    with pytest.raises(AgreementError, match=message):
        measure_agreement(records, labels, "judge_label", seed=0)


def test_markdown() -> None:
    text = render_agreement_markdown(measure())
    assert "| Good or not good (the gate uses this) | 5 of 7 (71.4%) | 0.4167 |" in text
    assert "| Three labels | 4 of 7 (57.1%) | 0.3438 |" in text
    assert "95% interval of kappa" in text
    assert "it has no width, but that doesn't make kappa certain" in text
    assert "| good | 2 | 0 | 1 |\n| acceptable | 1 | 0 | 1 |\n| bad | 0 | 0 | 2 |" in text
    assert "| ` c4 ` | 0 | acceptable | good |" in text
    assert "human" not in text.lower()
    assert "undefined" not in text


def test_markdown_says_why_kappa_is_undefined() -> None:
    result = measure([("good", "good")] * 3)
    assert result.gate_good_or_not_good.kappa is None
    assert result.gate_good_or_not_good.kappa_low is None
    text = render_agreement_markdown(result)
    assert "| 3 of 3 (100.0%) | — | — |" in text
    assert "Kappa is undefined for “Three labels”: the labels file and the judge both" in text
    assert "## Disagreements\n\nNone." in text


def test_kappa_can_be_undefined_for_good_or_not_only() -> None:
    result = measure([("acceptable", "bad"), ("bad", "acceptable")])
    assert result.gate_good_or_not_good.kappa is None
    assert result.three_labels.kappa is not None


def write_report(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_report_round_trip(tmp_path: Path) -> None:
    payload = json.loads(render_agreement_json(measure()))
    assert payload["schema"] == "evalgate.judge-agreement/v1"
    assert load_agreement(write_report(tmp_path / "a.json", payload)) == measure()


@pytest.mark.parametrize(
    "keys, value, message",
    [
        (["gate_good_or_not_good", "kappa"], 0.9, "gate_good_or_not_good.kappa doesn't"),
        (["gate_good_or_not_good", "kappa"], None, "gate_good_or_not_good.kappa doesn't"),
        (["gate_good_or_not_good", "kappa"], "0.4166666666666667", "kappa"),
        (["three_labels", "kappa"], 0.9, "three_labels.kappa doesn't"),
        (["three_labels", "agreement_share"], 0.9, "agreement_share doesn't"),
        (["three_labels", "kappa_low"], None, "don't fit kappa"),
        (["three_labels", "kappa_high"], None, "don't fit kappa"),
        (["n_compared"], 6, "n_labels"),
        (["confusion_matrix"], [[3, 0, 1], [1, 0, 1], [0, 0, 2]], "doesn't sum"),
        (["disagreements"], [], "disagreements don't match"),
        (["schema"], "evalgate.judge-agreement/v2", "schema"),
        (["extra"], 1, "extra"),
    ],
)
def test_edited_report_is_refused(
    tmp_path: Path, keys: list[str], value: object, message: str
) -> None:
    payload = json.loads(render_agreement_json(measure()))
    target = payload
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value
    path = write_report(tmp_path / "a.json", payload)
    with pytest.raises(AgreementError, match=message) as info:
        load_agreement(path)
    assert str(path) in str(info.value)


@pytest.mark.parametrize("content", [None, b"not json", b"\xff", b"{}"])
def test_missing_or_broken_report_names_the_file(tmp_path: Path, content: bytes | None) -> None:
    path = tmp_path / "a.json"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(AgreementError, match="a.json"):
        load_agreement(path)


def write_inputs(folder: Path) -> tuple[Path, Path]:
    records, labels = data()
    results, labels_file = folder / "run.jsonl", folder / "labels.jsonl"
    results.write_text("".join(f"{r.to_json_line()}\n" for r in records), encoding="utf-8")
    labels_file.write_text("".join(f"{x.model_dump_json()}\n" for x in labels), encoding="utf-8")
    return labels_file, results


def run(labels: Path, results: Path, *extra: str, field: str = "judge_label") -> Result:
    return runner.invoke(
        app,
        [
            "judge-agreement",
            "--labels",
            str(labels),
            "--results",
            str(results),
            "--judge-field",
            field,
            *extra,
        ],
    )


def test_command_writes_both_reports_and_prints_the_markdown(tmp_path: Path) -> None:
    labels, results = write_inputs(tmp_path)
    md, js = tmp_path / "out.md", tmp_path / "out.json"
    outputs = ("--report", str(md), "--json", str(js))
    first = run(labels, results, *outputs)
    assert first.exit_code == 0, first.output
    assert first.stdout == md.read_text(encoding="utf-8") == render_agreement_markdown(measure())
    assert load_agreement(js) == measure()
    before = (md.read_bytes(), js.read_bytes())
    assert run(labels, results, *outputs).stdout == first.stdout
    assert (md.read_bytes(), js.read_bytes()) == before


def test_command_uses_the_seed(tmp_path: Path) -> None:
    labels, results = write_inputs(tmp_path)
    js = tmp_path / "out.json"
    assert run(labels, results, "--seed", "5", "--json", str(js)).exit_code == 0
    assert load_agreement(js).seed == 5


@pytest.mark.parametrize("option", ["--report", "--json"])
@pytest.mark.parametrize("name", ["labels.jsonl", "run.jsonl"])
def test_an_output_never_overwrites_an_input(tmp_path: Path, option: str, name: str) -> None:
    labels, results = write_inputs(tmp_path)
    before = (tmp_path / name).read_bytes()
    result = run(labels, results, option, str(tmp_path / "." / name))
    assert result.exit_code == 2
    assert "choose another" in result.stderr
    assert (tmp_path / name).read_bytes() == before


def test_an_output_never_overwrites_the_labels_under_another_name(tmp_path: Path) -> None:
    # A hard link stands in for LABELS.jsonl on a file system that ignores case.
    labels, results = write_inputs(tmp_path)
    before = labels.read_bytes()
    other = tmp_path / "other.jsonl"
    other.hardlink_to(labels)
    assert run(labels, results, "--json", str(other)).exit_code == 2
    assert labels.read_bytes() == before


def test_outputs_must_differ_and_stay_out_of_a_results_folder(tmp_path: Path) -> None:
    labels, results = write_inputs(tmp_path)
    same = str(tmp_path / "out")
    assert run(labels, results, "--report", same, "--json", same).exit_code == 2
    assert not Path(same).exists()
    folder = tmp_path / "results"
    folder.mkdir()
    results.rename(folder / "run.jsonl")
    assert run(labels, folder, "--json", str(folder / "run.jsonl")).exit_code == 2
    assert run(labels, folder).exit_code == 0


@pytest.mark.parametrize(
    "extra, field, message",
    [
        ((), "nope", "no labeled record has a value"),
        (("--seed", "-1"), "judge_label", "seed"),
        (("--report", "/nonexistent/x.md"), "judge_label", "nonexistent"),
    ],
)
def test_command_errors_exit_2(
    tmp_path: Path, extra: tuple[str, ...], field: str, message: str
) -> None:
    labels, results = write_inputs(tmp_path)
    result = run(labels, results, *extra, field=field)
    assert result.exit_code == 2
    assert message in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("broken", ["labels", "results"])
def test_broken_input_exits_2(tmp_path: Path, broken: str) -> None:
    labels, results = write_inputs(tmp_path)
    (labels if broken == "labels" else results).write_text("{}\n", encoding="utf-8")
    result = run(labels, results)
    assert result.exit_code == 2
    assert "Traceback" not in result.stderr


def test_interrupt_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("evalgate.cli.measure_agreement", interrupt)
    assert run(*write_inputs(tmp_path)).exit_code == 2
