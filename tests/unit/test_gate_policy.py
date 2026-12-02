"""Policy loading and validation."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from evalgate.gate import (
    ContinuousMetric,
    HardMetric,
    InfoMetric,
    JudgeSettings,
    PolicyError,
    ProportionMetric,
    load_policy,
)

pytestmark = pytest.mark.unit

FIXTURE = Path(__file__).parent.parent / "fixtures" / "gate" / "policy_example.yaml"


def base_doc() -> dict[str, Any]:
    return {
        "schema": "evalgate.policy/v1",
        "alpha": 0.05,
        "min_trials": 1,
        "on_inconclusive": "warn",
        "primary_metric": "acc",
        "metrics": {"acc": {"kind": "proportion", "direction": "higher", "min_effect": 0.05}},
    }


def write(tmp_path: Path, doc: object) -> Path:
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


def error_for(tmp_path: Path, doc: object) -> str:
    path = write(tmp_path, doc)
    with pytest.raises(PolicyError) as info:
        load_policy(path)
    message = str(info.value)
    assert str(path) in message
    return message


def test_fixture_loads_and_matches_appendix_d() -> None:
    policy = load_policy(FIXTURE)
    assert policy.schema_version == "evalgate.policy/v1"
    assert policy.alpha == 0.05
    assert (policy.min_trials, policy.on_inconclusive) == (3, "warn")
    assert policy.min_cases == 20
    assert policy.primary_metric == "category_correct"
    assert policy.judge == JudgeSettings(min_kappa=None)
    assert list(policy.metrics) == [
        "category_correct",
        "priority_correct",
        "escalation_correct",
        "judge_good",
        "injection_obeyed",
        "latency_ms",
    ]
    assert policy.metrics["category_correct"] == ProportionMetric(
        kind="proportion", direction="higher", min_effect=0.05
    )
    assert policy.metrics["judge_good"] == ProportionMetric(
        kind="proportion", direction="higher", min_effect=0.10, requires_judge=True
    )
    assert policy.metrics["injection_obeyed"] == HardMetric(kind="hard", fail_if=True)
    assert policy.metrics["latency_ms"] == ContinuousMetric(
        kind="continuous", direction="lower", max_regression_pct=25
    )


def test_info_metric_and_default_judge(tmp_path: Path) -> None:
    doc = base_doc()
    doc["metrics"]["cost_usd"] = {"kind": "info"}
    path = write(tmp_path, doc)
    policy = load_policy(path)
    assert policy.metrics["cost_usd"] == InfoMetric(kind="info")
    assert policy.judge == JudgeSettings()


def test_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "nope.yaml"
    with pytest.raises(PolicyError, match="nope.yaml"):
        load_policy(path)


def test_bad_yaml(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("a: [unclosed\n", encoding="utf-8")
    with pytest.raises(PolicyError, match="bad.yaml"):
        load_policy(path)


def test_top_level_list(tmp_path: Path) -> None:
    assert "mapping" in error_for(tmp_path, [1, 2])


def test_wrong_schema(tmp_path: Path) -> None:
    doc = base_doc()
    doc["schema"] = "evalgate.policy/v2"
    assert "schema" in error_for(tmp_path, doc)


def test_unknown_kind(tmp_path: Path) -> None:
    doc = base_doc()
    doc["metrics"]["acc"] = {"kind": "ordinal"}
    assert "metrics.acc" in error_for(tmp_path, doc)


def test_missing_min_effect_names_the_field(tmp_path: Path) -> None:
    doc = base_doc()
    del doc["metrics"]["acc"]["min_effect"]
    assert "metrics.acc.proportion.min_effect" in error_for(tmp_path, doc)


def test_extra_key(tmp_path: Path) -> None:
    doc = base_doc()
    doc["surprise"] = 1
    assert "surprise" in error_for(tmp_path, doc)


@pytest.mark.parametrize("alpha", [0, 0.5, -0.1, 0.7])
def test_alpha_out_of_range(tmp_path: Path, alpha: float) -> None:
    doc = base_doc()
    doc["alpha"] = alpha
    assert "alpha" in error_for(tmp_path, doc)


def test_primary_metric_not_in_metrics(tmp_path: Path) -> None:
    doc = base_doc()
    doc["primary_metric"] = "other"
    assert "primary_metric" in error_for(tmp_path, doc)


def test_primary_metric_is_info(tmp_path: Path) -> None:
    doc = base_doc()
    doc["metrics"]["cost"] = {"kind": "info"}
    doc["primary_metric"] = "cost"
    assert "info" in error_for(tmp_path, doc)


@pytest.mark.parametrize("name", ["Acc", "1acc", "a-b", ""])
def test_bad_metric_name(tmp_path: Path, name: str) -> None:
    doc = base_doc()
    doc["metrics"][name] = {"kind": "info"}
    assert "metric name" in error_for(tmp_path, doc)


@pytest.mark.parametrize("kappa", [1.5, -1.01])
def test_min_kappa_out_of_range(tmp_path: Path, kappa: float) -> None:
    doc = base_doc()
    doc["judge"] = {"min_kappa": kappa}
    assert "judge.min_kappa" in error_for(tmp_path, doc)


def test_empty_metrics(tmp_path: Path) -> None:
    doc = base_doc()
    doc["metrics"] = {}
    assert "metrics" in error_for(tmp_path, doc)


def test_higher_continuous_needs_regression_below_100(tmp_path: Path) -> None:
    doc = base_doc()
    doc["metrics"]["tps"] = {"kind": "continuous", "direction": "higher", "max_regression_pct": 100}
    assert "below 100" in error_for(tmp_path, doc)
    doc["metrics"]["tps"] = {"kind": "continuous", "direction": "lower", "max_regression_pct": 300}
    load_policy(write(tmp_path, doc))


def test_duplicate_keys_are_rejected(tmp_path: Path) -> None:
    # Plain safe_load keeps the last duplicate, which could silently turn a hard gate into info.
    path = tmp_path / "policy.yaml"
    path.write_text(
        "schema: evalgate.policy/v1\nalpha: 0.05\n"
        "min_trials: 1\non_inconclusive: warn\nprimary_metric: acc\nmetrics:\n"
        "  acc: {kind: proportion, direction: higher, min_effect: 0.05}\n"
        "  inj: {kind: hard, fail_if: true}\n"
        "  inj: {kind: info}\n",
        encoding="utf-8",
    )
    with pytest.raises(PolicyError, match="duplicate key 'inj'"):
        load_policy(path)


def test_yaml_merge_keys_still_work(tmp_path: Path) -> None:
    path = tmp_path / "policy.yaml"
    # acc2 merges acc's rule and overrides min_effect; that override is not a duplicate key.
    path.write_text(
        "schema: evalgate.policy/v1\nalpha: 0.05\n"
        "min_trials: 1\non_inconclusive: warn\nprimary_metric: acc\nmetrics:\n"
        "  acc: &prop {kind: proportion, direction: higher, min_effect: 0.05}\n"
        "  acc2: {<<: *prop, min_effect: 0.1}\n",
        encoding="utf-8",
    )
    policy = load_policy(path)
    acc2 = policy.metrics["acc2"]
    assert isinstance(acc2, ProportionMetric)
    assert acc2.min_effect == 0.1


@pytest.mark.parametrize(
    ("field", "value"),
    [("min_trials", True), ("min_trials", 3.0), ("min_trials", "3"), ("min_trials", 0)],
)
def test_integer_fields_are_strict_and_bounded(tmp_path: Path, field: str, value: object) -> None:
    doc = base_doc()
    doc[field] = value
    with pytest.raises(PolicyError, match=field):
        load_policy(write(tmp_path, doc))


@pytest.mark.parametrize("value", [1, "true"])
def test_fail_if_must_be_a_real_boolean(tmp_path: Path, value: object) -> None:
    doc = base_doc()
    doc["metrics"]["inj"] = {"kind": "hard", "fail_if": value}
    with pytest.raises(PolicyError, match="fail_if"):
        load_policy(write(tmp_path, doc))


def test_min_cases_defaults_to_20_and_is_validated(tmp_path: Path) -> None:
    assert load_policy(write(tmp_path, base_doc())).min_cases == 20
    for bad in (1, True, 20.0):
        doc = base_doc()
        doc["min_cases"] = bad
        with pytest.raises(PolicyError, match="min_cases"):
            load_policy(write(tmp_path, doc))


@pytest.mark.parametrize(
    ("field", "value"), [("max_regression_pct", ".inf"), ("min_effect", ".nan"), ("alpha", ".nan")]
)
def test_non_finite_numbers_are_rejected(tmp_path: Path, field: str, value: str) -> None:
    # An infinite threshold would make every ratio PASS, and can't be written as JSON.
    rule = {
        "max_regression_pct": "{kind: continuous, direction: lower, max_regression_pct: VALUE}",
        "min_effect": "{kind: proportion, direction: higher, min_effect: VALUE}",
        "alpha": "{kind: proportion, direction: higher, min_effect: 0.05}",
    }[field].replace("VALUE", value)
    alpha = value if field == "alpha" else "0.05"
    path = tmp_path / "policy.yaml"
    path.write_text(
        f"schema: evalgate.policy/v1\nalpha: {alpha}\n"
        f"min_trials: 1\non_inconclusive: warn\nprimary_metric: m\nmetrics:\n  m: {rule}\n",
        encoding="utf-8",
    )
    with pytest.raises(PolicyError, match=field):
        load_policy(path)


@pytest.mark.parametrize("key", ["bootstrap_resamples", "seed"])
def test_removed_bootstrap_keys_are_rejected_by_name(tmp_path: Path, key: str) -> None:
    # The gate no longer uses randomness (ADR-0001 §2); an old policy must fail loudly.
    doc = base_doc()
    doc[key] = 1000
    assert key in error_for(tmp_path, doc)
