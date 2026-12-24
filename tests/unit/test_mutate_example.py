"""The example's study files load, and every switch in them changes the component."""

from pathlib import Path

import pytest
from ticket_triage.triage import TriageConfig

from evalgate.gate import load_policy
from evalgate.mutate import load_mutants

pytestmark = pytest.mark.unit

EVAL_DIR = Path(__file__).resolve().parents[2] / "examples" / "ticket_triage" / "eval"


def component(env: dict[str, str]) -> tuple[object, ...]:
    """What the model is sent."""
    config = TriageConfig.from_env(env)
    return (config.model, config.options, config.system_prompt(), config.user_prompt("a ticket"))


def test_policy_and_mutants_load() -> None:
    policy = load_policy(EVAL_DIR / "policy.yaml")
    config = load_mutants(EVAL_DIR / "mutants.yaml")
    assert config.suite == "ticket-triage/smoke"
    assert config.trials >= policy.min_trials
    assert [v.name for v in config.variants] == [
        "prompt-weak",
        "model-small",
        "temperature-high",
        "fewshot-off",
    ]


@pytest.mark.parametrize(
    "variant", load_mutants(EVAL_DIR / "mutants.yaml").variants, ids=lambda v: v.name
)
def test_every_switch_is_accepted_and_changes_the_component(variant: object) -> None:
    env: dict[str, str] = variant.env  # type: ignore[attr-defined]
    for name, value in env.items():
        assert component({name: value}) != component({})
