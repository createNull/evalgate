"""`evalgate label`: the loop with injected terminal functions, and the command with CliRunner."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from evalgate.cli import app
from evalgate.contract import ResultRecord
from evalgate.contract.model import SCHEMA_ID
from evalgate.judge import Label, LabelsError, label_sample, load_labels, sample_records

pytestmark = pytest.mark.unit

runner = CliRunner()
SHOW = ["ticket", "reply_draft"]
TIME = datetime(2027, 1, 12, 9, 30, tzinfo=UTC)
PROMPT = "g = good, a = acceptable, b = bad, u = back, ? = guide, q = quit: "
GUIDE = "# How to label a reply\n\nSome rule text.\n"
LAST = "That was the last one. u = back, Enter = finish: "
MARKERS = ["JUDGEMARK", "PREDMARK", "TAGMARK", "METRICMARK", "CASEMARK", "RUNMARK", "VARMARK"]


def make_record(
    case: str, trial: int = 0, *, artifacts: dict[str, Any] | None = None
) -> ResultRecord:
    if artifacts is None:
        artifacts = {"ticket": f"Ticket text for {case}.", "reply_draft": f"Reply for {case}."}
    return ResultRecord.model_validate(
        {
            "schema": SCHEMA_ID,
            "run_id": "RUNMARK",
            "suite": "ticket-triage/smoke",
            "variant": "VARMARK",
            "case_id": case,
            "trial": trial,
            "metrics": {"ok": True, "metricmark_rate": 1, "judge_good": trial != 1},
            "tags": {"team": "TAGMARK"},
            "artifacts": artifacts,
        }
    )


def make_label(case: str, human: str = "good") -> Label:
    return Label(
        case_id=case,
        run_id="RUNMARK",
        trial=0,
        human_label=human,  # type: ignore[arg-type]
        labeled_at=TIME,
    )


def loop(
    sample: list[ResultRecord],
    labels: list[Label],
    answers: list[str],
    *,
    guide: str | None = None,
    save: Callable[[list[Label], list[Label]], None] | None = None,
) -> tuple[bool, str]:
    replies = iter([*answers, ""])  # Enter, if the loop asks whether this is the end
    shown: list[str] = []
    finished = label_sample(
        sample,
        labels,
        show=SHOW,
        guide=guide,
        ask=lambda prompt: next(replies),
        write=shown.append,
        save=save or (lambda _new, _old: None),
        now=lambda: TIME,
    )
    return finished, "".join(shown)


def sample_of(n: int = 3) -> list[ResultRecord]:
    return [make_record(case) for case in ["A", "B", "C", "D"][:n]]


def test_labels_are_recorded_and_the_loop_quits() -> None:
    sample = sample_of()
    labels: list[Label] = []
    finished, _ = loop(sample, labels, ["g", "a", "q"])
    assert not finished
    assert [(label.case_id, label.human_label) for label in labels] == [
        ("A", "good"),
        ("B", "acceptable"),
    ]


def test_every_label_is_saved_before_the_next_record() -> None:
    sample = sample_of()
    labels: list[Label] = []
    saved: list[tuple[int, int]] = []

    def save(new: list[Label], old: list[Label]) -> None:
        saved.append((len(old), len(new)))

    loop(sample, labels, ["b", "g", "u", "g", "a"], save=save)
    assert saved == [(0, 1), (1, 2), (2, 1), (1, 2), (2, 3)]


def test_the_label_is_stored_for_the_record_on_the_screen() -> None:
    labels: list[Label] = []
    loop([make_record("A", 2), make_record("B", 1)], labels, ["g", "b"])
    keys = [(label.run_id, label.case_id, label.trial, label.human_label) for label in labels]
    assert keys == [("RUNMARK", "A", 2, "good"), ("RUNMARK", "B", 1, "bad")]


def test_finished_when_every_record_is_labeled() -> None:
    labels: list[Label] = []
    finished, output = loop(sample_of(), labels, ["b", "b", "b"])
    assert finished
    assert len(labels) == 3
    assert "--- 3 of 3 ---" in output


@pytest.mark.parametrize(
    "answer, human",
    [
        ("g", "good"),
        ("G", "good"),
        ("good", "good"),
        ("  Good  ", "good"),
        ("a", "acceptable"),
        ("ACCEPTABLE", "acceptable"),
        ("b", "bad"),
        (" bad ", "bad"),
    ],
)
def test_letters_and_words_in_any_case_with_spaces_are_accepted(answer: str, human: str) -> None:
    labels: list[Label] = []
    loop(sample_of(1), labels, [answer])
    assert labels[0].human_label == human


def test_other_answers_ask_again_and_record_nothing() -> None:
    labels: list[Label] = []
    finished, output = loop(sample_of(1), labels, ["", "x", "gg", "?", "bad good", "b"])
    assert finished
    assert output.count("--- 1 of 1 ---") == 1
    assert [label.human_label for label in labels] == ["bad"]


def test_back_removes_the_last_label_and_shows_that_record_again() -> None:
    sample = sample_of()
    labels: list[Label] = []
    finished, output = loop(sample, labels, ["g", "a", "u", "b", "g"])
    assert finished
    assert [(label.case_id, label.human_label) for label in labels] == [
        ("A", "good"),
        ("B", "bad"),
        ("C", "good"),
    ]
    assert output.count("--- 2 of 3 ---") == 2


def test_the_last_label_can_still_be_changed() -> None:
    labels: list[Label] = []
    finished, output = loop(sample_of(2), labels, ["g", "g", "x", "g", "u", "b", ""])
    assert finished
    assert [label.human_label for label in labels] == ["good", "bad"]
    assert output.count("--- 2 of 2 ---") == 2


def test_the_last_label_of_an_earlier_session_can_still_be_changed() -> None:
    labels = [make_label("A"), make_label("B")]
    finished, _ = loop(sample_of(2), labels, ["u", "b", "q"])
    assert finished
    assert [label.human_label for label in labels] == ["good", "bad"]


def test_back_on_the_first_record_says_there_is_nothing_to_go_back_to() -> None:
    labels: list[Label] = []
    finished, output = loop(sample_of(1), labels, ["u", "g"])
    assert finished
    assert "nothing to go back to" in output
    assert [label.case_id for label in labels] == ["A"]


def test_back_across_sessions_removes_a_label_from_the_earlier_session() -> None:
    sample = sample_of()
    labels = [make_label("A", "good")]
    finished, output = loop(sample, labels, ["u", "b", "b", "g"])
    assert finished
    assert "1 of 3 already labeled." in output
    assert [(label.case_id, label.human_label) for label in labels] == [
        ("A", "bad"),
        ("B", "bad"),
        ("C", "good"),
    ]


def test_question_mark_shows_the_guide_and_asks_again() -> None:
    labels: list[Label] = []
    _, output = loop(sample_of(1), labels, ["?", "q"], guide=GUIDE)
    assert output.count(GUIDE) == 2


def test_question_mark_without_a_guide_says_so() -> None:
    labels: list[Label] = []
    _, output = loop(sample_of(1), labels, ["?", "q"])
    assert "There is no guide." in output


@pytest.mark.parametrize("error", [OSError, LabelsError, KeyboardInterrupt])
@pytest.mark.parametrize("answer", ["g", "u"])
def test_after_a_failed_save_the_labels_are_the_saved_ones(
    error: type[BaseException], answer: str
) -> None:
    labels = [make_label("A")]

    def fail(_new: list[Label], _old: list[Label]) -> None:
        raise error

    with pytest.raises(error):
        loop(sample_of(3), labels, [answer], save=fail)
    assert labels == [make_label("A")]


def test_escape_sequences_and_carriage_returns_in_a_ticket_are_neutralised() -> None:
    ticket = "Hi \x1b[2J\x1b]0;title\x07 there\r\nsecond\x00line\x7f \x9b2J \ud800 end"
    sample = [make_record("A", artifacts={"ticket": ticket, "reply_draft": "ok"})]
    _, output = loop(sample, [], ["g"])
    assert "\x1b" not in output
    assert "\x07" not in output
    assert "\x00" not in output
    assert "\x7f" not in output
    assert "\r" not in output
    assert "\x9b" not in output
    assert "\ud800" not in output
    assert " there\n" in output
    assert "\ufffd" in output
    assert "  Hi \ufffd[2J" in output
    assert "  second\ufffdline" in output


def test_text_is_wrapped_at_100_columns_and_indented() -> None:
    long_text = " ".join(f"word{i}" for i in range(80)) + "\n"
    sample = [make_record("A", artifacts={"ticket": long_text, "reply_draft": "ok"})]
    _, output = loop(sample, [], ["g"])
    ticket_lines = output.split("ticket:\n", 1)[1].split("\n\nreply_draft:", 1)[0].split("\n")
    assert max(map(len, ticket_lines)) > 92  # the longest line of the example's tickets
    assert all(line.startswith("  ") and len(line) <= 100 for line in ticket_lines)


def test_the_position_and_the_shown_fields_are_printed_and_nothing_else() -> None:
    _, output = loop([make_record("A", 7)], [], ["g"])
    assert output == (
        "\n--- 1 of 1 ---\nticket:\n  Ticket text for A.\n\nreply_draft:\n  Reply for A.\n\n"
    )


# The command, end to end with CliRunner.


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    results = tmp_path / "run.jsonl"
    rows = []
    for case, trial in [(case, trial) for case in ["A", "B", "C"] for trial in range(3)]:
        record = make_record(
            f"CASEMARK-{case}",
            trial,
            artifacts={
                "ticket": f"Ticket for {case}.",
                "reply_draft": f"Reply {trial} for {case}.",
                "judge_label": "JUDGEMARK",
                "judge_reason": "JUDGEMARK reason",
                "triage_output": "PREDMARK",
            },
        )
        rows.append(record.to_json_line())
    results.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return {"results": results, "out": tmp_path / "labels.jsonl", "root": tmp_path}


def command(files: dict[str, Path], *extra: str, sample: str = "3") -> list[str]:
    return [
        "label",
        "--results",
        str(files["results"]),
        "--out",
        str(files["out"]),
        "--sample",
        sample,
        "--seed",
        "1",
        "--show",
        "ticket",
        "--show",
        "reply_draft",
        *extra,
    ]


def sample_order(files: dict[str, Path], seed: int = 1) -> list[str]:
    records = [
        ResultRecord.model_validate_json(line)
        for line in files["results"].read_text(encoding="utf-8").splitlines()
    ]
    return [r.case_id for r in sample_records(records, SHOW, 3, seed)]


def test_quit_then_go_on_then_go_back_then_finish(files: dict[str, Path]) -> None:
    order = sample_order(files)

    first = runner.invoke(app, command(files), input="g\na\nq\n")
    assert first.exit_code == 0, first.stderr
    assert "2 of 3 done. Run the same command to go on." in first.stdout

    second = runner.invoke(app, command(files), input="u\nb\ng\n\n")
    assert second.exit_code == 0, second.stderr
    assert "All 3 labeled" in second.stdout

    labels = load_labels(files["out"])
    assert [(label.case_id, label.human_label) for label in labels] == [
        (order[0], "good"),
        (order[1], "bad"),
        (order[2], "good"),
    ]

    third = runner.invoke(app, command(files), input="\n")
    assert third.exit_code == 0
    assert LAST in third.stdout
    assert "All 3 labeled" in third.stdout
    assert PROMPT not in third.stdout


def test_labels_join_to_the_replies_that_were_shown(files: dict[str, Path]) -> None:
    result = runner.invoke(app, command(files), input="g\ng\ng\n\n")
    assert result.exit_code == 0, result.stderr
    shown = re.findall(r"Reply (\d) for (\w)\.", result.stdout)
    labels = load_labels(files["out"])
    assert [(str(x.trial), x.case_id.removeprefix("CASEMARK-")) for x in labels] == shown
    assert {trial for trial, _ in shown} != {"0"}


def test_a_second_session_does_not_wipe_out_the_labels_of_the_first(
    files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    order = sample_order(files)
    other = make_label(order[0], "bad").model_dump_json() + "\n"

    def answer(*_args: Any, **_kwargs: Any) -> str:
        files["out"].write_text(other, encoding="utf-8")  # the other session saves first
        return "g"

    monkeypatch.setattr("evalgate.cli.typer.prompt", answer)
    result = runner.invoke(app, command(files))
    assert result.exit_code == 2
    assert "changed by another session" in result.stderr
    assert files["out"].read_text(encoding="utf-8") == other


def test_judge_fields_and_other_artifacts_never_appear_in_the_output(
    files: dict[str, Path],
) -> None:
    result = runner.invoke(app, command(files), input="g\ng\ng\n\n")
    assert result.exit_code == 0
    everything = result.stdout + result.stderr
    for marker in [*MARKERS, "judge_label", "judge_reason", "triage_output", "team"]:
        assert marker.lower() not in everything.lower()


def test_judge_field_refused_before_the_first_question(files: dict[str, Path]) -> None:
    result = runner.invoke(app, command(files, "--show", "judge_label"), input="g\n")
    assert result.exit_code == 2
    assert "judge fields are hidden" in result.stderr
    assert not files["out"].exists()


def test_end_of_input_exits_2_and_says_how_many_are_saved(files: dict[str, Path]) -> None:
    result = runner.invoke(app, command(files), input="g\n")
    assert result.exit_code == 2
    assert result.stderr.startswith(
        "\nevalgate: error: stopped by Ctrl-C or end of input; 1 labels are saved"
    )
    assert len(load_labels(files["out"])) == 1


def test_ctrl_c_exits_2_and_says_how_many_are_saved(
    files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(*_args: Any, **_kwargs: Any) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr("evalgate.cli.label_sample", interrupted)
    result = runner.invoke(app, command(files), input="")
    assert result.exit_code == 2
    assert "0 labels are saved" in result.stderr


def test_a_save_that_fails_exits_2_and_writes_no_file(
    files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def replace(*_args: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr("evalgate.judge.labels.os.replace", replace)
    result = runner.invoke(app, command(files), input="g\n")
    assert result.exit_code == 2
    assert "read-only file system" in result.stderr
    assert not files["out"].exists()
    assert sorted(p.name for p in files["root"].iterdir()) == ["run.jsonl"]


def test_out_that_is_another_file_is_refused_and_keeps_its_bytes(
    files: dict[str, Path],
) -> None:
    other = files["root"] / "notes.txt"
    other.write_bytes(b"not a labels file\n")
    args = command(files)
    args[args.index("--out") + 1] = str(other)
    result = runner.invoke(app, args, input="g\n")
    assert result.exit_code == 2
    assert other.read_bytes() == b"not a labels file\n"


def test_out_that_is_the_results_file_is_refused_and_keeps_its_bytes(
    files: dict[str, Path],
) -> None:
    before = files["results"].read_bytes()
    args = command(files)
    args[args.index("--out") + 1] = str(files["results"])
    result = runner.invoke(app, args, input="g\n")
    assert result.exit_code == 2
    assert "--out must not be" in result.stderr
    assert files["results"].read_bytes() == before


def test_out_that_is_the_guide_is_refused(files: dict[str, Path]) -> None:
    guide = files["root"] / "guide.md"
    guide.write_text(GUIDE, encoding="utf-8")
    args = command(files, "--guide", str(guide))
    args[args.index("--out") + 1] = str(guide)
    refused = runner.invoke(app, args, input="")
    assert refused.exit_code == 2
    assert guide.read_text(encoding="utf-8") == GUIDE


def test_out_in_the_results_folder_is_refused(files: dict[str, Path]) -> None:
    args = command(files)
    args[args.index("--results") + 1] = str(files["root"])
    result = runner.invoke(app, args, input="g\n")
    assert result.exit_code == 2
    assert "--out must not be in the --results folder" in result.stderr
    assert not files["out"].exists()


def test_a_missing_guide_leaves_no_labels_file(files: dict[str, Path]) -> None:
    result = runner.invoke(app, command(files, "--guide", str(files["root"] / "none.md")))
    assert result.exit_code == 2
    assert "none.md" in result.stderr
    assert not files["out"].exists()


def test_labels_of_another_sample_are_refused_and_kept(files: dict[str, Path]) -> None:
    runner.invoke(app, command(files), input="g\nb\nq\n")
    # Spaces that the tool doesn't write show whether a refused file is written again.
    files["out"].write_bytes(files["out"].read_bytes().replace(b'":', b'": '))
    before = files["out"].read_bytes()
    args = command(files)
    args[args.index("--seed") + 1] = "4"
    assert sample_order(files, seed=4)[:2] != sample_order(files)[:2]
    result = runner.invoke(app, args, input="g\n")
    assert result.exit_code == 2
    assert "another sample" in result.stderr
    assert files["out"].read_bytes() == before


def test_guide_is_shown_at_the_start(files: dict[str, Path]) -> None:
    guide = files["root"] / "guide.md"
    guide.write_text(GUIDE, encoding="utf-8")
    result = runner.invoke(app, command(files, "--guide", str(guide)), input="q\n")
    assert result.exit_code == 0
    assert result.stdout.startswith(GUIDE)


def test_a_labels_file_that_is_not_valid_is_refused_and_not_changed(files: dict[str, Path]) -> None:
    files["out"].write_text('{"case_id": "A"}\n', encoding="utf-8")
    result = runner.invoke(app, command(files), input="g\n")
    assert result.exit_code == 2
    assert str(files["out"]) in result.stderr
    assert files["out"].read_text(encoding="utf-8") == '{"case_id": "A"}\n'


def test_sample_below_one_is_a_usage_error(files: dict[str, Path]) -> None:
    result = runner.invoke(app, command(files, sample="0"), input="")
    assert result.exit_code == 2


def test_missing_show_is_a_usage_error(files: dict[str, Path]) -> None:
    args = [a for a in command(files) if a not in ("--show",)]
    args = [a for a in args if a not in ("ticket", "reply_draft")]
    result = runner.invoke(app, args, input="")
    assert result.exit_code == 2


def test_fewer_cases_than_the_sample_is_an_error(files: dict[str, Path]) -> None:
    result = runner.invoke(app, command(files, sample="4"), input="")
    assert result.exit_code == 2
    assert "only 3 cases can be labeled, need 4" in result.stderr


def test_the_labels_file_holds_one_line_per_label(files: dict[str, Path]) -> None:
    runner.invoke(app, command(files), input="g\n")
    line = json.loads(files["out"].read_text(encoding="utf-8").splitlines()[0])
    assert list(line) == ["case_id", "run_id", "trial", "human_label", "labeled_at"]
    assert line["labeled_at"].endswith("Z")
    assert "." not in line["labeled_at"]
