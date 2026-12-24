"""The example's committed labels belong to its committed run, and the agreement report, the policy,
the README and ADR-0003 fit them."""

import re
from itertools import combinations
from pathlib import Path

import pytest

from evalgate.contract import load_results
from evalgate.gate import judge_basis, load_policy
from evalgate.judge import (
    check_labels_match,
    load_agreement,
    load_labels,
    measure_agreement,
    sample_records,
)
from evalgate.report import render_agreement_markdown
from evalgate.stats import cohen_kappa

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "examples" / "ticket_triage" / "eval"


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


def test_the_agreement_report_is_the_one_of_these_labels() -> None:
    committed = load_agreement(EVAL_DIR / "judge_agreement.json")
    measured = measure_agreement(
        load_results(EVAL_DIR / "labeled_run.jsonl"),
        load_labels(EVAL_DIR / "labels.jsonl"),
        committed.judge_field,
        seed=committed.seed,
    )
    assert measured == committed
    markdown = (EVAL_DIR / "judge_agreement.md").read_text(encoding="utf-8")
    assert markdown == render_agreement_markdown(committed)


def test_the_policy_uses_the_judge() -> None:
    assert judge_basis(load_policy(EVAL_DIR / "policy.yaml")) is not None


def test_adr_0003_gives_the_measured_numbers() -> None:
    adr = (ROOT / "docs" / "adr" / "0003-judge-threshold.md").read_text(encoding="utf-8")
    report = load_agreement(EVAL_DIR / "judge_agreement.json")
    view = report.gate_good_or_not_good
    agreed = round(view.agreement_share * report.n_compared)
    assert (
        f"agrees on {agreed} of {report.n_compared} replies, with a kappa of {view.kappa:.2f} "
        f"(95% interval {view.kappa_low:.2f} to {view.kappa_high:.2f})"
    ) in adr
    # "No single label decides it": flip good and not good for one label, then for two.
    pairs = [
        (row > 0, column > 0)
        for row, counts in enumerate(report.confusion_matrix)
        for column, n in enumerate(counts)
        for _ in range(n)
    ]

    def flipped(*indices: int) -> float:
        labels = [int(label != (i in indices)) for i, (label, _) in enumerate(pairs)]
        kappa = cohen_kappa(labels, [int(judge) for _, judge in pairs])
        assert kappa is not None
        return kappa

    single = [flipped(i) for i in range(len(pairs))]
    assert f"between {min(single):.2f} and {max(single):.2f}" in adr
    assert min(flipped(*two) for two in combinations(range(len(pairs)), 2)) > 0.6
