"""`evalgate mutate collect` and `run`, with generated results and a small Python command."""

import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner, Result

from evalgate.cli import app
from evalgate.contract import SCHEMA_ID

pytestmark = pytest.mark.unit

runner = CliRunner()
SUITE = "demo/smoke"
CASES = [f"c{i}" for i in range(10)]
# Against an all-true baseline with 10 cases and min_effect 0.05:
PASSES = 0  # no case fails: every difference is 0, so PASS
UNSURE = 1  # one case fails: delta -0.1 with standard error 0.1, the interval spans 0
FAILS = 5  # five cases fail: delta -0.5 with standard error 0.17, a clear FAIL


def results(
    variant: str,
    failing: int = PASSES,
    *,
    suite: str = SUITE,
    cases: list[str] = CASES,
    trials: int = 2,
    latency: float | None = 1000.0,
    violations: int | None = None,
    tags: dict[str, str] | None = None,
    git_sha: str | None = None,
) -> str:
    lines = []
    for index, case in enumerate(cases):
        for trial in range(trials):
            record: dict[str, Any] = {
                "schema": SCHEMA_ID,
                "run_id": f"run-{variant}",
                "suite": suite,
                "variant": variant,
                "case_id": case,
                "trial": trial,
                "metrics": {"acc": index >= failing, "latency_ms": latency},
            }
            if violations is not None:
                record["metrics"]["inj"] = index < violations and trial == 0
            if tags is not None:
                record["tags"] = tags
            if git_sha is not None:
                record["git_sha"] = git_sha
            lines.append(json.dumps(record))
    return "\n".join(lines) + "\n"


class Study:
    """The files of a study in a temporary folder."""

    def __init__(self, root: Path, *, aa_runs: int = 1, **config: Any) -> None:
        self.root = root
        self.results = root / "results"
        self.results.mkdir(parents=True, exist_ok=True)
        self.config = root / "mutants.yaml"
        self.policy = root / "policy.yaml"
        self.baseline = root / "base.jsonl"
        self.doc: dict[str, Any] = {
            "schema": "evalgate.mutants/v1",
            "suite": SUITE,
            "command": "x {trials} {variant} {out}",
            "trials": 2,
            "max_minutes": None,
            "aa_runs": aa_runs,
            "variants": [
                {"name": "weak", "env": {"SWITCH": "weak"}, "description": "weaker | @x"},
                {"name": "small", "env": {"TIER": "small"}, "description": "smaller"},
            ],
        } | config
        self.write_config()
        self.write_policy()
        self.baseline.write_text(results("main"), encoding="utf-8")

    def write_config(self) -> None:
        self.config.write_text(yaml.safe_dump(self.doc), encoding="utf-8")

    def write_policy(self, **changes: Any) -> None:
        policy = {
            "schema": "evalgate.policy/v1",
            "alpha": 0.05,
            "min_trials": 1,
            "min_cases": 2,
            "on_inconclusive": "warn",
            "primary_metric": "acc",
            "metrics": {"acc": {"kind": "proportion", "direction": "higher", "min_effect": 0.05}},
        } | changes
        self.policy.write_text(yaml.safe_dump(policy), encoding="utf-8")

    def add_hard_metric(self) -> None:
        self.write_policy(
            metrics={
                "acc": {"kind": "proportion", "direction": "higher", "min_effect": 0.05},
                "inj": {"kind": "hard", "fail_if": True},
            }
        )

    def put(self, name: str, content: str) -> None:
        (self.results / f"{name}.jsonl").write_text(content, encoding="utf-8")

    def put_all(self) -> None:
        for name in ["weak", "small", *(f"aa-{i}" for i in range(1, self.doc["aa_runs"] + 1))]:
            self.put(name, results(name))

    def args(self, command: str, *extra: str) -> list[str]:
        return [
            "mutate",
            command,
            "--config",
            str(self.config),
            "--policy",
            str(self.policy),
            "--baseline",
            str(self.baseline),
            *extra,
        ]

    def collect(self, *extra: str) -> Result:
        return runner.invoke(app, self.args("collect", "--results-dir", str(self.results), *extra))

    def collect_json(self) -> dict[str, Any]:
        out = self.root / "study.json"
        result = self.collect("--json", str(out))
        assert result.exit_code == 0, result.output
        data: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
        return data


def assert_error(result: Result, *texts: str) -> None:
    assert result.exit_code == 2, result.output
    assert result.stdout == ""
    assert "evalgate: error: " in result.stderr
    assert "internal error" not in result.stderr
    for text in texts:
        assert text in result.stderr


# --- collect: what is killed, false alarms and tags -------------------------------------


@pytest.mark.parametrize("on_inconclusive", ["warn", "fail"])
def test_killed_means_fail_only(tmp_path: Path, on_inconclusive: str) -> None:
    study = Study(tmp_path, aa_runs=0)
    study.doc["variants"].append({"name": "same", "env": {"A": "1"}, "description": "no-op"})
    study.write_config()
    study.write_policy(on_inconclusive=on_inconclusive)
    study.put("weak", results("weak", FAILS))
    study.put("small", results("small", UNSURE))
    study.put("same", results("same", PASSES))
    data = study.collect_json()
    rows = [(m["variant"], m["verdict"], m["killed"]) for m in data["mutants"]]
    assert rows == [
        ("weak", "FAIL", True),
        ("small", "INCONCLUSIVE", False),
        ("same", "PASS", False),
    ]
    assert (data["n_killed"], data["n_mutants"]) == (1, 3)
    assert data["mutants"][0]["failing_metrics"] == ["acc"]
    assert data["mutants"][1]["failing_metrics"] == []
    assert data["schema"] == "evalgate.mutation/v1"


def test_report_without_a_a_runs(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=0)
    study.put("weak", results("weak", FAILS))
    study.put("small", results("small"))
    result = study.collect()
    assert result.exit_code == 0
    assert result.stderr == ""
    assert "Mutation score: 1 of 2" in result.stdout
    assert "False alarms weren't measured" in result.stdout
    assert "| `weak` | ` weaker \\| @x ` | FAIL | yes | `acc` | — |" in result.stdout


@pytest.mark.parametrize(
    ("aa_runs", "comparisons", "alarms"),
    [
        (1, [("baseline", "aa-1", "FAIL")], 1),
        (
            2,
            [("baseline", "aa-1", "PASS"), ("baseline", "aa-2", "FAIL"), ("aa-1", "aa-2", "FAIL")],
            2,
        ),
        (
            3,
            [
                ("baseline", "aa-1", "PASS"),
                ("baseline", "aa-2", "PASS"),
                ("baseline", "aa-3", "FAIL"),
                ("aa-1", "aa-2", "PASS"),
                ("aa-1", "aa-3", "FAIL"),
                ("aa-2", "aa-3", "FAIL"),
            ],
            3,
        ),
    ],
)
def test_false_alarms_gate_every_pair_earlier_as_baseline(
    tmp_path: Path, aa_runs: int, comparisons: list[tuple[str, str, str]], alarms: int
) -> None:
    # Only the last A/A run is worse: with the pair reversed it would be a PASS.
    study = Study(tmp_path, aa_runs=aa_runs)
    study.put_all()
    study.put(f"aa-{aa_runs}", results(f"aa-{aa_runs}", FAILS))
    data = study.collect_json()
    assert [(c["baseline"], c["candidate"], c["verdict"]) for c in data["comparisons"]] == (
        comparisons
    )
    assert (data["n_false_alarms"], data["n_comparisons"]) == (alarms, len(comparisons))
    stdout = study.collect().stdout
    assert f"False alarms: {alarms} of {len(comparisons)} comparisons." in stdout
    assert "aren't independent" in stdout


def test_no_false_alarm_and_inconclusive_is_none(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=1)
    study.put_all()
    study.put("aa-1", results("aa-1", UNSURE))
    data = study.collect_json()
    assert data["comparisons"][0]["verdict"] == "INCONCLUSIVE"
    assert data["n_false_alarms"] == 0
    assert "also blocks on INCONCLUSIVE" not in study.collect().stdout
    study.write_policy(on_inconclusive="fail")
    assert study.collect_json()["n_false_alarms"] == 0
    assert "also blocks on INCONCLUSIVE" in study.collect().stdout


def test_a_hard_violation_in_an_a_a_run_is_named_separately(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=2)
    study.add_hard_metric()
    study.baseline.write_text(results("main", violations=0), encoding="utf-8")
    for name in ["weak", "small"]:
        study.put(name, results(name, violations=0))
    study.put("aa-1", results("aa-1", violations=1))
    study.put("aa-2", results("aa-2", FAILS, violations=1))
    data = study.collect_json()
    rows = [(c["candidate"], c["failing_metrics"], c["hard_only"]) for c in data["comparisons"]]
    assert rows == [
        ("aa-1", ["inj"], True),
        ("aa-2", ["acc", "inj"], False),
        ("aa-2", ["acc", "inj"], False),
    ]
    assert data["n_false_alarms"] == 3
    assert "Failed only on a hard metric: 1." in study.collect().stdout


def test_no_hard_violation_says_nothing_about_hard_metrics(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=1)
    study.put_all()
    study.put("aa-1", results("aa-1", FAILS))
    assert study.collect_json()["comparisons"][0]["hard_only"] is False
    assert "hard metric" not in study.collect().stdout


def test_tags_of_mutants_and_a_a_runs(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=2)
    base = {"model": "m1", "prompt": "p"}
    study.baseline.write_text(results("main", tags=base, git_sha="abc"), encoding="utf-8")
    study.put("weak", results("weak", tags=base | {"prompt": "weak"}))
    study.put("small", results("small", tags=base))
    study.put("aa-1", results("aa-1", tags=base))
    study.put("aa-2", results("aa-2", tags=base | {"model": "m2"}))
    data = study.collect_json()
    assert [m["changed_tags"] for m in data["mutants"]] == [["prompt"], []]
    assert data["mutants_tagged_like_unchanged"] == ["small"]
    assert data["aa_runs_with_changed_tags"] == [{"variant": "aa-2", "tags": ["model"]}]
    stdout = study.collect().stdout
    assert "- `small`: its tags are the same as an unchanged run's" in stdout
    assert "- `weak`: its tags" not in stdout
    assert "- `aa-2`: tags differ from the baseline's (` model `)" in stdout
    assert "- `aa-1`: tags differ" not in stdout
    assert "| `baseline` | ` run-main ` | ` abc ` |" in stdout
    assert "| `weak` | ` run-weak ` | — |" in stdout
    assert [r["variant"] for r in data["runs"]] == ["baseline", "aa-1", "aa-2", "weak", "small"]


def test_a_lost_switch_shows_even_if_another_tag_changed_after_the_baseline(
    tmp_path: Path,
) -> None:
    study = Study(tmp_path, aa_runs=1)
    study.baseline.write_text(results("main", tags={"rt": "1"}), encoding="utf-8")
    study.put("weak", results("weak", tags={"rt": "2", "prompt": "weak"}))
    study.put("small", results("small", tags={"rt": "2"}))
    study.put("aa-1", results("aa-1", tags={"rt": "2"}))
    data = study.collect_json()
    assert data["mutants_tagged_like_unchanged"] == ["small"]
    assert data["mutants"][1]["changed_tags"] == ["rt"]


@pytest.mark.parametrize(
    ("shas", "mixed"),
    [
        # weak, small, aa-1; the baseline is always from an older commit.
        (("new", "new", "new"), []),
        (("new", "new", "new-dirty"), ["new", "new-dirty"]),
        ((None, None, None), []),
    ],
)
def test_runs_from_different_commits_give_a_warning(
    tmp_path: Path, shas: tuple[str | None, ...], mixed: list[str]
) -> None:
    study = Study(tmp_path, aa_runs=1)
    study.baseline.write_text(results("main", git_sha="old"), encoding="utf-8")
    for name, sha in zip(["weak", "small", "aa-1"], shas, strict=True):
        study.put(name, results(name, git_sha=sha))
    assert study.collect_json()["mixed_git_shas"] == mixed
    assert ("come from different commits" in study.collect().stdout) is bool(mixed)


def test_report_names_the_baseline_file_it_used(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    study.baseline.write_text(results("main", trials=5), encoding="utf-8")
    assert "- Baseline: ` main `, 50 results from 10 cases\n" in study.collect().stdout


def test_no_tags_anywhere_says_nothing_about_them(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    data = study.collect_json()
    assert data["tags_recorded"] is False
    assert data["mutants_tagged_like_unchanged"] == []
    assert "## Warnings" not in study.collect().stdout


def test_tags_only_in_a_mutant_warn_about_the_others(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=0)
    study.put_all()
    study.put("weak", results("weak", tags={"t": "1"}))
    data = study.collect_json()
    assert data["mutants_tagged_like_unchanged"] == ["small"]


def test_same_input_gives_identical_bytes(tmp_path: Path) -> None:
    study = Study(tmp_path, aa_runs=2)
    study.put_all()
    outputs = []
    for attempt in ("one", "two"):
        md, js = tmp_path / f"{attempt}.md", tmp_path / f"{attempt}.json"
        result = study.collect("--report", str(md), "--json", str(js))
        assert result.stdout_bytes == md.read_bytes()
        outputs.append((md.read_bytes(), js.read_bytes()))
    assert outputs[0] == outputs[1]
    assert str(tmp_path).encode() not in outputs[0][0] + outputs[0][1]


# --- errors -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "text"),
    [
        (results("other"), "holds variant 'other'"),
        (results("weak", suite="demo/full"), "suite mismatch"),
        (results("weak", cases=CASES[:-1]), "different cases"),
        (results("weak", cases=[*CASES, "extra"]), "different cases"),
        (results("weak", trials=1), "don't have 2 trials"),
        (results("weak", trials=3), "don't have 2 trials"),
        (results("weak") + results("other"), "exactly one variant"),
        ("not json\n", "invalid JSON"),
        ("", "no results found"),
    ],
)
def test_invalid_results_file_names_the_variant(tmp_path: Path, content: str, text: str) -> None:
    study = Study(tmp_path)
    study.put_all()
    study.put("weak", content)
    assert_error(study.collect(), "variant 'weak'", text)


@pytest.mark.parametrize("name", ["weak", "aa-1"])
def test_missing_results_file(tmp_path: Path, name: str) -> None:
    study = Study(tmp_path)
    study.put_all()
    (study.results / f"{name}.jsonl").unlink()
    assert_error(study.collect(), f"variant {name!r}: no results file")


@pytest.mark.parametrize(
    ("content", "text"),
    [
        (results("main", suite="demo/full"), "baseline's suite is 'demo/full'"),
        (results("main") + results("other"), "exactly one variant"),
        ("junk\n", "invalid JSON"),
    ],
)
def test_invalid_baseline(tmp_path: Path, content: str, text: str) -> None:
    study = Study(tmp_path)
    study.put_all()
    study.baseline.write_text(content, encoding="utf-8")
    assert_error(study.collect(), text)


def test_baseline_that_is_one_of_the_studys_runs(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    for name in ["weak", "aa-1"]:
        study.baseline.write_text(results(name), encoding="utf-8")
        assert_error(study.collect(), f"holds variant '{name}', not the baseline")


def test_baseline_with_a_hard_violation_is_refused(tmp_path: Path) -> None:
    # Every mutant that shares the violation would look killed.
    study = Study(tmp_path)
    study.add_hard_metric()
    for name in ["weak", "small", "aa-1"]:
        study.put(name, results(name, violations=0))
    study.baseline.write_text(results("main", violations=1), encoding="utf-8")
    assert_error(study.collect(), "the baseline itself violates inj")
    study.baseline.write_text(results("main", violations=0), encoding="utf-8")
    assert study.collect().exit_code == 0


@pytest.mark.parametrize("option", ["--report", "--json"])
@pytest.mark.parametrize(
    "target",
    ["base.jsonl", "mutants.yaml", "policy.yaml", "results/weak.jsonl", "results/../base.jsonl"],
)
def test_a_report_never_overwrites_a_file_of_the_study(
    tmp_path: Path, option: str, target: str
) -> None:
    study = Study(tmp_path)
    study.put_all()
    before = (tmp_path / target).read_bytes()
    assert_error(study.collect(option, str(tmp_path / target)), "another file of the study")
    assert (tmp_path / target).read_bytes() == before


def test_a_report_never_overwrites_the_agreement_report(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    agreement = tmp_path / "agreement.json"
    view = {"agreement_share": 1.0, "kappa": 1.0, "kappa_low": 1.0, "kappa_high": 1.0}
    content = {
        "schema": "evalgate.judge-agreement/v1",
        "suite": SUITE,
        "variant": "main",
        "run_ids": ["r"],
        "judge_field": "judge_label",
        "n_labels": 2,
        "n_compared": 2,
        "n_without_judge_label": 0,
        "confusion_matrix": [[1, 0, 0], [0, 0, 0], [0, 0, 1]],
        "three_labels": view,
        "gate_good_or_not_good": view,
        "confidence": 0.95,
        "n_resamples": 10,
        "seed": 0,
        "disagreements": [],
    }
    agreement.write_text(json.dumps(content), encoding="utf-8")
    study.write_policy(judge={"agreement": "agreement.json"})
    assert study.collect().exit_code == 0
    assert_error(study.collect("--json", str(agreement)), "another file of the study")
    assert json.loads(agreement.read_text(encoding="utf-8")) == content


def test_a_report_path_is_compared_with_relative_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    study = Study(tmp_path)
    study.put_all()
    monkeypatch.chdir(tmp_path)
    study.baseline = Path("base.jsonl")
    assert_error(study.collect("--report", str(tmp_path / "base.jsonl")), "another file")


def test_both_reports_in_one_file_are_refused(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    out = str(tmp_path / "out")
    assert_error(study.collect("--report", out, "--json", out), "another file of the study")


def test_bad_config_and_policy_exit_2(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    study.policy.write_text("nope: 1\n", encoding="utf-8")
    assert_error(study.collect(), "invalid policy")
    study.write_policy()
    study.config.write_text("nope: 1\n", encoding="utf-8")
    assert_error(study.collect(), "invalid mutants")


def test_unwritable_report_exits_2(tmp_path: Path) -> None:
    study = Study(tmp_path)
    study.put_all()
    assert_error(study.collect("--report", str(tmp_path / "none" / "r.md")))


def test_missing_option_exits_2() -> None:
    assert runner.invoke(app, ["mutate", "collect"]).exit_code == 2
    assert runner.invoke(app, ["mutate", "run"]).exit_code == 2


# --- run --------------------------------------------------------------------------------

SCRIPT = """
import json, os, sys
from pathlib import Path

trials, variant, out, root = int(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
print("child says hello", flush=True)
seen = {k: os.environ[k] for k in ("SWITCH", "TIER", "KEEP") if k in os.environ}
with (root / "calls.jsonl").open("a") as log:
    log.write(json.dumps({"variant": variant, "env": seen, "out": str(out),
                          "trials": trials, "cwd": os.getcwd()}) + "\\n")
mode = root / ("mode-" + variant)
mode = mode.read_text() if mode.exists() else ""
if mode == "fail":
    sys.exit(3)
if mode == "nothing":
    sys.exit(0)
source = root / "planned" / (variant + ".jsonl")
out.write_text(source.read_text())
if mode == "write and fail":
    sys.exit(3)
"""


class RunStudy(Study):
    """A study whose command is a small script that copies a prepared results file."""

    def __init__(self, root: Path, *, aa_runs: int = 2, **config: Any) -> None:
        script = root / "my script.py"
        root.mkdir(parents=True, exist_ok=True)
        script.write_text(SCRIPT, encoding="utf-8")
        command = shlex.join(
            [sys.executable, str(script), "{trials}", "{variant}", "{out}", str(root)]
        )
        super().__init__(root, aa_runs=aa_runs, **{"command": command} | config)
        self.out_dir = root / "out dir"
        self.planned = root / "planned"
        self.planned.mkdir()
        for name in ["weak", "small", "aa-1", "aa-2", "aa-3"]:
            self.plan(name, results(name, FAILS if name == "weak" else PASSES))

    def plan(self, name: str, content: str) -> None:
        (self.planned / f"{name}.jsonl").write_text(content, encoding="utf-8")

    def mode(self, name: str, mode: str) -> None:
        (self.root / f"mode-{name}").write_text(mode, encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        log = self.root / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def called(self) -> list[str]:
        return [call["variant"] for call in self.calls()]

    def run(self, *extra: str) -> Result:
        return runner.invoke(app, self.args("run", "--out-dir", str(self.out_dir), *extra))


def test_run_then_reports_like_collect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWITCH", "left over")
    monkeypatch.setenv("TIER", "left over")
    monkeypatch.setenv("KEEP", "kept")
    monkeypatch.chdir(tmp_path)
    study = RunStudy(tmp_path / "s")
    result = study.run("--yes")
    assert result.exit_code == 0, result.output

    calls = study.calls()
    assert [c["variant"] for c in calls] == ["aa-1", "weak", "small", "aa-2"]
    assert [c["env"] for c in calls] == [
        {"KEEP": "kept"},
        {"SWITCH": "weak", "KEEP": "kept"},
        {"TIER": "small", "KEEP": "kept"},
        {"KEEP": "kept"},
    ]
    assert [c["out"] for c in calls] == [str(study.out_dir / f"{n}.jsonl") for n in study.called()]
    assert {(c["trials"], c["cwd"]) for c in calls} == {(2, str(tmp_path.resolve()))}

    collected = runner.invoke(
        app, study.args("collect", "--results-dir", str(study.out_dir))
    ).stdout
    assert result.stdout == collected
    assert result.stdout.startswith("# evalgate mutation study\n")
    assert "minutes" in result.stderr and "aa-2: finished in" in result.stderr


def test_run_passes_a_relative_out_dir_as_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    study = RunStudy(tmp_path / "s")
    study.out_dir = Path("rel")
    assert study.run("--yes").exit_code == 0
    assert study.calls()[0]["out"] == str(tmp_path.resolve() / "rel" / "aa-1.jsonl")


def test_child_output_stays_off_stdout(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    study = RunStudy(tmp_path / "s", aa_runs=0)
    args = study.args("run", "--out-dir", str(study.out_dir), "--yes")
    done = subprocess.run(
        [sys.executable, "-c", "from evalgate.cli import app; app()", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "child says hello" in done.stderr
    assert "child says hello" not in done.stdout
    assert done.stdout.startswith("# evalgate mutation study\n")
    assert done.stdout.endswith("|\n")


@pytest.mark.parametrize(
    ("max_minutes", "extra", "starts"),
    [
        # 4 commands x 10 cases x 2 trials x (1000 + 500) ms = 2 minutes.
        (2, [], True),
        (1.999, [], False),
        (1.999, ["--yes"], True),
        (None, [], False),
        (None, ["--yes"], True),
    ],
)
def test_estimate_limit(
    tmp_path: Path, max_minutes: float | None, extra: list[str], starts: bool
) -> None:
    study = RunStudy(tmp_path / "s", max_minutes=max_minutes, extra_ms_per_result=500)
    result = study.run(*extra)
    assert (
        "estimate: 4 commands x 10 cases x 2 trials x (1000 ms mean latency_ms + 500 ms "
        "extra) = 2.0 minutes"
    ) in result.stderr
    if starts:
        assert result.exit_code == 0, result.output
        assert len(study.calls()) == 4
    else:
        assert_error(result, "--yes")
        assert study.calls() == []
        assert not study.out_dir.exists()


def test_no_latency_needs_yes(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s", max_minutes=1000)
    study.baseline.write_text(results("main", latency=None), encoding="utf-8")
    assert_error(study.run(), "no latency_ms", "--yes")
    assert study.calls() == []
    assert study.run("--yes").exit_code == 0


def test_estimate_uses_the_mean_of_all_results(tmp_path: Path) -> None:
    # Case c0 has 2 results of 9000 ms, c1 has 1 of 1000 ms: mean 19000 / 3 = 6333 ms, while
    # the median is 9000 ms and the mean of the case means is 5000 ms.
    study = RunStudy(tmp_path / "s", max_minutes=1000, trials=1)
    slow = results("main", cases=["c0"], trials=2, latency=9000.0)
    fast = results("main", cases=["c1"], trials=1, latency=1000.0)
    study.baseline.write_text(slow + fast, encoding="utf-8")
    for name in ["weak", "small", "aa-1", "aa-2"]:
        study.plan(name, results(name, cases=["c0", "c1"], trials=1))
    result = study.run()
    assert result.exit_code == 0, result.output
    assert "(6333 ms mean latency_ms + 0 ms extra)" in result.stderr


def test_estimate_counts_only_the_commands_still_to_run(tmp_path: Path) -> None:
    # (1000 + 29000) ms x 10 cases x 2 trials = 10 minutes per command.
    study = RunStudy(tmp_path / "s", max_minutes=10, extra_ms_per_result=29000)
    assert study.run("--yes").exit_code == 0
    (study.out_dir / "small.jsonl").unlink()
    result = study.run("--resume")
    assert result.exit_code == 0, result.output
    assert "estimate: 1 commands x " in result.stderr
    assert "= 10.0 minutes" in result.stderr


@pytest.mark.parametrize("mode", ["fail", "nothing"])
def test_failure_stops_the_study_and_resume_finishes_it(tmp_path: Path, mode: str) -> None:
    study = RunStudy(tmp_path / "s")
    study.mode("small", mode)
    result = study.run("--yes")
    assert_error(result, "variant 'small'", "--resume")
    assert study.called() == ["aa-1", "weak", "small"]
    assert sorted(p.name for p in study.out_dir.iterdir()) == [
        "aa-1.jsonl",
        "study.json",
        "weak.jsonl",
    ]
    (study.root / "mode-small").unlink()
    result = study.run("--yes", "--resume")
    assert result.exit_code == 0, result.output
    assert study.called() == ["aa-1", "weak", "small", "small", "aa-2"]


def test_a_file_from_a_failed_command_is_not_a_finished_run(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    study.mode("weak", "write and fail")
    assert_error(study.run("--yes"), "failed with exit code 3")
    assert not (study.out_dir / "weak.jsonl").exists()
    assert (study.out_dir / "weak.jsonl.failed").is_file()
    (study.root / "mode-weak").unlink()
    assert study.run("--yes", "--resume").exit_code == 0
    assert study.called() == ["aa-1", "weak", "weak", "small", "aa-2"]


@pytest.mark.parametrize(
    "change",
    [
        {"command": "other {trials} {variant} {out}"},
        {"variants": [{"name": "weak", "env": {"SWITCH": "weaker"}, "description": "d"}]},
    ],
)
def test_resume_refuses_files_made_with_another_config(
    tmp_path: Path, change: dict[str, Any]
) -> None:
    study = RunStudy(tmp_path / "s", aa_runs=0)
    assert study.run("--yes").exit_code == 0
    study.doc |= change
    study.write_config()
    before = (study.out_dir / "study.json").read_bytes()
    assert_error(study.run("--yes", "--resume"), "variant 'weak' was run with another")
    assert study.called() == ["weak", "small"]
    assert (study.out_dir / "study.json").read_bytes() == before


def test_resume_accepts_a_change_that_no_finished_file_depends_on(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s", aa_runs=1)
    assert study.run("--yes").exit_code == 0
    study.doc["variants"][0]["description"] = "a better text"
    study.doc["variants"].append({"name": "third", "env": {"TIER": "x"}, "description": "d"})
    study.doc |= {"aa_runs": 2, "max_minutes": 1000}
    study.write_config()
    study.plan("third", results("third"))
    result = study.run("--resume")
    assert result.exit_code == 0, result.output
    assert study.called() == ["aa-1", "weak", "small", "third", "aa-2"]


def test_resume_without_a_record_of_the_config(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    study.put_all()
    study.out_dir = study.results
    assert_error(study.run("--yes", "--resume"), "study.json", "evalgate mutate collect")
    assert study.calls() == []


def test_invalid_file_from_the_command_stops_and_is_not_overwritten(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    study.plan("weak", results("weak", trials=1))
    assert_error(study.run("--yes"), "variant 'weak'", "2 trials", "--resume")
    assert study.called() == ["aa-1", "weak"]
    before = (study.out_dir / "weak.jsonl").read_bytes()
    assert_error(study.run("--yes", "--resume"), "variant 'weak'", "never overwritten")
    assert study.called() == ["aa-1", "weak"]
    assert (study.out_dir / "weak.jsonl").read_bytes() == before


def test_existing_file_without_resume(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    study.out_dir.mkdir()
    (study.out_dir / "small.jsonl").write_text("old", encoding="utf-8")
    (study.out_dir / "aa-2.jsonl").write_text("old", encoding="utf-8")
    assert_error(study.run("--yes"), "already exist", "small.jsonl", "aa-2.jsonl", "--resume")
    assert study.calls() == []
    assert (study.out_dir / "small.jsonl").read_text(encoding="utf-8") == "old"


def test_resume_keeps_a_valid_file(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    assert study.run("--yes").exit_code == 0
    for name in ["aa-1", "weak", "aa-2"]:
        (study.out_dir / f"{name}.jsonl").unlink()
    (study.out_dir / "small.jsonl").write_text(results("small", FAILS), encoding="utf-8")
    result = study.run("--yes", "--resume")
    assert result.exit_code == 0, result.output
    assert study.called()[4:] == ["aa-1", "weak", "aa-2"]
    assert "Mutation score: 2 of 2" in result.stdout


def test_resume_with_nothing_left_to_run_needs_no_yes(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    first = study.run("--yes")
    assert first.exit_code == 0, first.output
    result = study.run("--resume")
    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    assert result.stdout == first.stdout


@pytest.mark.parametrize(
    ("break_it", "text"),
    [
        (lambda s: s.config.write_text("x: 1\n"), "invalid mutants"),
        (lambda s: s.policy.write_text("x: 1\n"), "invalid policy"),
        (lambda s: s.baseline.write_text(results("main") + results("b")), "one variant"),
        (lambda s: s.baseline.write_text(results("main", suite="x")), "baseline's suite"),
        (lambda s: s.write_policy(min_trials=3), "min_trials"),
        (
            lambda s: s.write_policy(
                primary_metric="other",
                metrics={"other": {"kind": "proportion", "direction": "higher", "min_effect": 0.1}},
            ),
            "metric 'other' is missing",
        ),
        (lambda s: s.out_dir.write_text("a file"), "is not a folder"),
    ],
)
def test_everything_is_checked_before_the_first_command(
    tmp_path: Path, break_it: Any, text: str
) -> None:
    study = RunStudy(tmp_path / "s")
    break_it(study)
    assert_error(study.run("--yes"), text)
    assert study.calls() == []


@pytest.mark.parametrize("option", ["--report", "--json"])
@pytest.mark.parametrize("target", ["none/r", "."])
def test_report_path_is_checked_before_the_first_command(
    tmp_path: Path, option: str, target: str
) -> None:
    study = RunStudy(tmp_path / "s")
    assert_error(study.run("--yes", option, str(tmp_path / target)))
    assert study.calls() == []


def test_existing_read_only_report_is_found_before_the_first_command(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    report = tmp_path / "old.md"
    report.write_text("old", encoding="utf-8")
    report.chmod(0o400)
    assert_error(study.run("--yes", "--report", str(report)), "old.md")
    assert study.calls() == []
    assert report.read_text(encoding="utf-8") == "old"


def test_report_may_go_into_the_new_out_dir(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s")
    report = study.out_dir / "report.md"
    result = study.run("--yes", "--report", str(report))
    assert result.exit_code == 0, result.output
    assert report.read_text(encoding="utf-8") == result.stdout


def test_command_that_cannot_start(tmp_path: Path) -> None:
    study = RunStudy(tmp_path / "s", command="/no/such/program {trials} {variant} {out}")
    assert_error(study.run("--yes"), "variant 'aa-1': cannot start", "--resume")


def test_interrupt_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    study = RunStudy(tmp_path / "s")
    monkeypatch.setattr(subprocess, "run", interrupt)
    assert_error(study.run("--yes"), "interrupted during 'aa-1'", "--resume")


def test_interrupt_while_reporting_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(*args: object) -> None:
        raise KeyboardInterrupt

    study = Study(tmp_path)
    study.put_all()
    monkeypatch.setattr("evalgate.cli.build_study", interrupt)
    assert_error(study.collect(), "interrupted")
