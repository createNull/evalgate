"""The example's committed labels belong to its committed run, and the README describes them."""

import re
from pathlib import Path

import pytest

from evalgate.contract import load_results
from evalgate.judge import check_labels_match, load_labels, sample_records

pytestmark = pytest.mark.unit

EVAL_DIR = Path(__file__).resolve().parents[2] / "examples" / "ticket_triage" / "eval"


def test_the_labels_are_the_whole_documented_sample() -> None:
    records = load_results(EVAL_DIR / "labeled_run.jsonl")
    labels = load_labels(EVAL_DIR / "labels.jsonl")
    sample = sample_records(records, ["ticket", "reply_draft"], 40, seed=1)
    check_labels_match(sample, labels)
    assert len(labels) == len(sample)


def test_the_readme_lists_exactly_the_replies_that_are_not_good() -> None:
    labels = load_labels(EVAL_DIR / "labels.jsonl")
    readme = (EVAL_DIR / "README.md").read_text(encoding="utf-8")
    listed = re.findall(r"^\| (T-\d{3}) \|", readme, flags=re.MULTILINE)
    assert listed == sorted(label.case_id for label in labels if label.human_label == "bad")
    assert {label.human_label for label in labels} == {"good", "bad"}
