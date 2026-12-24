"""The labeled run must come from the judge as it is now: the same model and prompt."""

import json
from pathlib import Path

import pytest
from ticket_triage import evaluate
from ticket_triage.judge import JUDGE_MODEL, judge_system_prompt, judge_user_template

pytestmark = pytest.mark.unit

LABELED_RUN = Path(__file__).resolve().parents[1] / "eval" / "labeled_run.jsonl"


def test_labeled_run_was_judged_by_the_current_judge() -> None:
    with LABELED_RUN.open(encoding="utf-8") as lines:
        tags = [json.loads(line)["tags"] for line in lines]
    current = (JUDGE_MODEL, evaluate._prompt_hash(judge_system_prompt(), judge_user_template()))
    assert {(t["judge_model"], t["judge_prompt_hash"]) for t in tags} == {current}, (
        "the judge changed since eval/labeled_run.jsonl was made: it has to be "
        "measured again (new run, labels and judge-agreement report)"
    )
