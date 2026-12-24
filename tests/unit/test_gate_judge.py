"""`requires_judge` metrics: the policy's agreement report, the gate and the reports."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from evalgate.aggregate import VariantSummary, aggregate_results
from evalgate.cli import app
from evalgate.contract import SCHEMA_ID, ResultRecord
from evalgate.gate import (
    GateInputError,
    Policy,
    PolicyError,
    evaluate_gate,
    judge_refusal,
    load_policy,
)
from evalgate.judge import Label, measure_agreement
from evalgate.mutate import MutantsConfig, Run, build_study
from evalgate.report import (
    render_agreement_json,
    render_gate_json,
    render_gate_markdown,
    render_mutation_json,
    render_mutation_markdown,
)

pytestmark = pytest.mark.unit

CASES = [f"c{i:02d}" for i in range(20)]
# Good or not good: 8 both good, 2 + 2 differ, 8 both not. Kappa (0.8 - 0.5) / 0.5 = 0.6.
KAPPA_06 = [("good", "good")] * 8 + [("good", "bad")] * 2 + [("bad", "good")] * 2
KAPPA_06 += [("bad", "bad")] * 8
ALL_GOOD = [("good", "good")] * 20


def record(variant: str, case: str, **changes: Any) -> ResultRecord:
    data: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "run_id": "run-1",
        "suite": "made/up",
        "variant": variant,
        "case_id": case,
        "trial": 0,
        "metrics": {"ok": True, "judge_good": True, "judge_score": 2.0, "leak": False},
    }
    return ResultRecord.model_validate(data | changes)


def summary(variant: str, *, judge_good: object = True) -> VariantSummary:
    metrics = {"ok": True, "judge_good": judge_good, "judge_score": 2.0, "leak": False}
    records = [record(variant, case, metrics=metrics) for case in CASES]
    return aggregate_results(records).variants[0]


def write_agreement(folder: Path, pairs: list[tuple[str, str]] = KAPPA_06) -> Path:
    records = [
        record("baseline", case, artifacts={"judge_label": judged})
        for case, (_, judged) in zip(CASES[: len(pairs)], pairs, strict=True)
    ]
    labels = [
        Label.model_validate_json(
            json.dumps(
                {
                    "case_id": case,
                    "run_id": "run-1",
                    "trial": 0,
                    "human_label": value,
                    "labeled_at": "2027-01-01T00:00:00Z",
                }
            )
        )
        for case, (value, _) in zip(CASES[: len(pairs)], pairs, strict=True)
    ]
    path = folder / "agreement.json"
    agreement = measure_agreement(records, labels, "judge_label", seed=0)
    path.write_text(render_agreement_json(agreement), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def few_resamples(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("evalgate.judge.agreement.N_RESAMPLES", 50)


def document(judge: dict[str, object] | None, *, primary: str = "ok") -> dict[str, Any]:
    proportion = {"kind": "proportion", "direction": "higher", "min_effect": 0.05}
    doc: dict[str, Any] = {
        "schema": "evalgate.policy/v1",
        "alpha": 0.05,
        "min_trials": 1,
        "on_inconclusive": "warn",
        "primary_metric": primary,
        "metrics": {
            "ok": proportion,
            "judge_good": proportion | {"requires_judge": True},
            "judge_score": {
                "kind": "continuous",
                "direction": "higher",
                "max_regression_pct": 10,
                "requires_judge": True,
            },
            "leak": {"kind": "hard", "fail_if": True},
        },
    }
    if judge is not None:
        doc["judge"] = judge
    return doc


def policy(folder: Path, judge: dict[str, object] | None, *, primary: str = "ok") -> Policy:
    path = folder / "policy.yaml"
    path.write_text(yaml.safe_dump(document(judge, primary=primary)), encoding="utf-8")
    return load_policy(path)


def trusted(min_kappa: float | None) -> dict[str, object]:
    return {"min_kappa": min_kappa, "agreement": "agreement.json"}


@pytest.mark.parametrize("min_kappa", [0.5, 0.6])
def test_enough_kappa_uses_the_judge_metrics(tmp_path: Path, min_kappa: float) -> None:
    write_agreement(tmp_path)
    loaded = policy(tmp_path, trusted(min_kappa))
    assert loaded.judge.agreement is not None
    assert loaded.judge.agreement.report.gate_good_or_not_good.kappa == pytest.approx(0.6)
    assert judge_refusal(loaded) is None
    result = evaluate_gate(loaded, summary("baseline"), summary("candidate", judge_good=False))
    assert result.verdict == "FAIL"
    assert result.n_statistical_metrics == 3
    header = render_gate_markdown(result).split("| Metric")[0]
    basis = f"kappa 0.6000 for good or not good on 20 replies (judge.min_kappa {min_kappa:g})"
    assert f"- Judge: {basis}\n" in header
    assert "not used" not in header
    assert json.loads(render_gate_json(result))["judge"] == basis


@pytest.mark.parametrize(
    "judge, pairs, reason",
    [
        (None, KAPPA_06, "the policy has no judge.agreement report"),
        ({"min_kappa": 0.5}, KAPPA_06, "the policy has no judge.agreement report"),
        ({"agreement": "agreement.json"}, KAPPA_06, "judge.min_kappa is not set"),
        (trusted(0.5), ALL_GOOD, "the judge's kappa for good or not good is undefined"),
        (
            trusted(0.61),
            KAPPA_06,
            "the judge's kappa for good or not good is 0.6, below judge.min_kappa 0.61",
        ),
    ],
)
def test_refused_judge_metrics(
    tmp_path: Path, judge: dict[str, object] | None, pairs: list[tuple[str, str]], reason: str
) -> None:
    write_agreement(tmp_path, pairs)
    loaded = policy(tmp_path, judge)
    assert judge_refusal(loaded) == reason
    result = evaluate_gate(loaded, summary("baseline"), summary("candidate", judge_good=False))
    # The collapse of judge_good doesn't count, and k is 1 (only `ok`).
    assert result.verdict == "PASS"
    assert result.n_statistical_metrics == 1
    assert result.interval_confidence == pytest.approx(0.9)
    rows = {m.metric: m for m in result.metrics}
    for name in ("judge_good", "judge_score"):
        row = rows[name]
        assert (row.verdict, row.reason, row.n_paired) == (None, reason, 20)
        assert (row.estimate, row.baseline_value, row.candidate_value) == (None, None, None)
    markdown = render_gate_markdown(result)
    header = markdown.split("| Metric")[0]
    assert (
        f"- **Judge metrics not used:** `judge_good` ({reason}); `judge_score` ({reason})" in header
    )
    assert "| `judge_good` | proportion | higher | not used |" in markdown
    assert "- Judge:" not in markdown
    assert "judge" not in json.loads(render_gate_json(result))


def test_the_gate_compares_the_good_or_not_kappa(tmp_path: Path) -> None:
    # Three-label kappa is low (acceptable and bad are swapped), good-or-not is 1.
    pairs = [("good", "good")] * 10 + [("acceptable", "bad")] * 5 + [("bad", "acceptable")] * 5
    write_agreement(tmp_path, pairs)
    assert judge_refusal(policy(tmp_path, trusted(0.9))) is None


def test_too_few_compared_replies_are_refused(tmp_path: Path) -> None:
    # Kappa is 1, but on 19 replies; min_cases is 20 by default.
    pairs = [("good", "good")] * 10 + [("bad", "bad")] * 9
    write_agreement(tmp_path, pairs)
    doc = document(trusted(0.6))
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    reason = "the judge was compared on 19 replies, below min_cases 20"
    assert judge_refusal(load_policy(path)) == reason
    path.write_text(yaml.safe_dump(doc | {"min_cases": 19}), encoding="utf-8")
    assert judge_refusal(load_policy(path)) is None


@pytest.mark.parametrize("value", ["no", "'0.6'"])
def test_min_kappa_must_be_a_number(tmp_path: Path, value: str) -> None:
    path = tmp_path / "policy.yaml"
    text = yaml.safe_dump(document({"min_kappa": "HERE"})).replace("HERE", value)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(PolicyError, match="judge.min_kappa"):
        load_policy(path)


def test_refused_metrics_keep_their_input_checks(tmp_path: Path) -> None:
    loaded = policy(tmp_path, None)
    with pytest.raises(GateInputError, match="'judge_good' is proportion"):
        evaluate_gate(loaded, summary("baseline"), summary("candidate", judge_good=3))


@pytest.mark.parametrize("primary", ["judge_good", "judge_score"])
def test_refused_primary_metric_is_an_error(tmp_path: Path, primary: str) -> None:
    loaded = policy(tmp_path, None, primary=primary)
    with pytest.raises(GateInputError, match=f"{primary}.*no judge.agreement report"):
        evaluate_gate(loaded, summary("baseline"), summary("candidate"))


@pytest.mark.parametrize("absolute", [False, True])
def test_agreement_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, absolute: bool) -> None:
    folder = tmp_path / "eval"
    folder.mkdir()
    report = write_agreement(folder)
    monkeypatch.chdir(tmp_path)
    value = str(report) if absolute else "agreement.json"
    path = Path("eval/policy.yaml")
    path.write_text(yaml.safe_dump(document({"agreement": value})), encoding="utf-8")
    assert load_policy(path).judge.agreement is not None


@pytest.mark.parametrize(
    "value, content, message",
    [
        ("missing.json", None, "missing.json: cannot read"),
        ("agreement.json", "{}", "agreement.json: invalid agreement report"),
        ({"schema": "evalgate.judge-agreement/v1"}, None, "must be the path"),
        (3, None, "must be the path"),
    ],
)
def test_bad_agreement_is_a_policy_error(
    tmp_path: Path, value: object, content: str | None, message: str
) -> None:
    if content is not None:
        (tmp_path / "agreement.json").write_text(content, encoding="utf-8")
    with pytest.raises(PolicyError) as info:
        policy(tmp_path, {"agreement": value})
    assert "judge.agreement" in str(info.value)
    assert message in str(info.value)


def test_without_the_policy_folder_a_path_is_refused() -> None:
    with pytest.raises(ValueError, match="must be the path"):
        Policy.model_validate(document({"agreement": "agreement.json"}))


def test_gate_command(tmp_path: Path) -> None:
    write_agreement(tmp_path)
    for variant in ("baseline", "candidate"):
        lines = "".join(f"{record(variant, case).to_json_line()}\n" for case in CASES)
        (tmp_path / f"{variant}.jsonl").write_text(lines, encoding="utf-8")
    args = [
        "gate",
        "--baseline",
        str(tmp_path / "baseline.jsonl"),
        "--candidate",
        str(tmp_path / "candidate.jsonl"),
        "--policy",
        str(tmp_path / "policy.yaml"),
    ]
    policy(tmp_path, trusted(0.9), primary="judge_good")
    refused = CliRunner().invoke(app, args)
    assert refused.exit_code == 2
    assert "below judge.min_kappa 0.9" in refused.stderr
    policy(tmp_path, trusted(0.5), primary="judge_good")
    assert CliRunner().invoke(app, args).exit_code == 0


def study_of(loaded: Policy) -> tuple[str, str]:
    config = MutantsConfig.model_validate(
        {
            "schema": "evalgate.mutants/v1",
            "suite": "made/up",
            "command": "run {trials} {variant} {out}",
            "trials": 1,
            "max_minutes": None,
            "extra_ms_per_result": 0,
            "aa_runs": 0,
            "variants": [{"name": "worse", "env": {"X": "1"}, "description": "made worse"}],
        }
    )
    runs = {
        name: Run(name=name, summary=summary(name), tags={}, git_shas=[])
        for name in ("baseline", "worse")
    }
    study = build_study(config, loaded, runs)
    return render_mutation_markdown(study), render_mutation_json(study)


def test_mutation_report_names_unused_metrics_in_its_header(tmp_path: Path) -> None:
    markdown, text = study_of(policy(tmp_path, None))
    header = markdown.split("## Mutants")[0]
    reason = "the policy has no judge.agreement report"
    assert f"**Judge metrics not used:** `judge_good` ({reason})" in header
    assert json.loads(text)["unused_metrics"] == {"judge_good": reason, "judge_score": reason}


def test_mutation_report_gives_the_kappa_when_the_judge_is_used(tmp_path: Path) -> None:
    write_agreement(tmp_path)
    loaded = policy(tmp_path, trusted(0.5))
    markdown, text = study_of(loaded)
    assert "not used" not in markdown
    assert "unused_metrics" not in text
    basis = "kappa 0.6000 for good or not good on 20 replies (judge.min_kappa 0.5)"
    assert f"- Judge: {basis}\n" in markdown.split("## Mutants")[0]
    assert json.loads(text)["judge"] == basis


def test_reports_without_judge_metrics_have_no_judge_key(tmp_path: Path) -> None:
    write_agreement(tmp_path)
    doc = document(trusted(0.5))
    del doc["metrics"]["judge_good"], doc["metrics"]["judge_score"]
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    result = evaluate_gate(load_policy(path), summary("baseline"), summary("candidate"))
    assert "judge" not in json.loads(render_gate_json(result))
    markdown, text = study_of(load_policy(path))
    assert "judge" not in json.loads(text)
    assert "Judge" not in markdown + render_gate_markdown(result)
