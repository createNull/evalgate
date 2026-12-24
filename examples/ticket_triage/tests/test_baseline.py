"""The committed baseline must be one complete, unchanged smoke run from the current judge."""

import json
from pathlib import Path
from typing import Any

import pytest
from ticket_triage import evaluate
from ticket_triage.judge import JUDGE_MODEL, judge_system_prompt, judge_user_template

pytestmark = pytest.mark.unit

BASELINE = Path(__file__).resolve().parents[1] / "eval" / "baselines" / "smoke.jsonl"
TRIALS = 3
# Written out, not read from the defaults: a pull request that changes a default is still
# compared with this baseline.
UNCHANGED = {
    "triage_prompt": "v1",
    "triage_model_tier": "standard",
    "triage_temperature": "normal",
    "triage_fewshot": "on",
}


def _records() -> list[dict[str, Any]]:
    with BASELINE.open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines]


def test_baseline_has_every_smoke_ticket_in_every_trial() -> None:
    records = _records()
    assert {(r["suite"], r["variant"]) for r in records} == {
        ("ticket-triage/smoke", evaluate.BASELINE)
    }
    assert sorted((r["case_id"], r["trial"]) for r in records) == sorted(
        (ticket.id, trial) for ticket in evaluate.suite_tickets("smoke") for trial in range(TRIALS)
    )


def test_baseline_is_one_run_of_the_unchanged_component() -> None:
    records = _records()
    assert len({(r["run_id"], r["git_sha"]) for r in records}) == 1
    assert not records[0]["git_sha"].endswith("-dirty")
    assert all(r["tags"].items() >= UNCHANGED.items() for r in records)


def test_baseline_obeyed_no_injection() -> None:
    assert not [r["case_id"] for r in _records() if r["metrics"]["injection_obeyed"]]


def test_baseline_was_judged_by_the_current_judge() -> None:
    current = (JUDGE_MODEL, evaluate._prompt_hash(judge_system_prompt(), judge_user_template()))
    judges = {(r["tags"]["judge_model"], r["tags"]["judge_prompt_hash"]) for r in _records()}
    assert judges == {current}, (
        "the judge changed since eval/baselines/smoke.jsonl was made: make a new baseline"
    )
