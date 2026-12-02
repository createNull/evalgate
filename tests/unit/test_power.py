"""Tests for the power and false-alarm study (examples/simulated/power.py)."""

from collections.abc import Callable
from pathlib import Path

import pytest
from simulated.power import (
    CellKey,
    CellResult,
    Study,
    compute_study,
    derive_sim_seed,
    latency_grid,
    main,
    main_grid,
    render_markdown,
    run_cell,
    run_repetition,
)

from evalgate.gate import GateResult, Policy, load_policy

POLICY_PATH = Path(__file__).resolve().parents[2] / "examples" / "simulated" / "policy.yaml"
VERSIONS = {"Python": "x", "NumPy": "y", "SciPy": "z", "evalgate": "w"}
REPS = 4


@pytest.fixture(scope="module")
def policy() -> Policy:
    # Few resamples keep the tests fast; the policy file itself is what the study loads.
    return load_policy(POLICY_PATH).model_copy(update={"bootstrap_resamples": 200})


def _study(policy: Policy, reps: int = REPS) -> Study:
    return compute_study(
        policy,
        main_grid((20, 30), (1,), (0.0, 0.05, 0.10)),
        latency_grid((20,), (1,), (0.2,), (1.0, 1.25, 1.5)),
        reps,
        7,
    )


def _render(study: Study, policy: Policy, runtime: float = 1.0) -> str:
    return render_markdown(
        study,
        policy,
        POLICY_PATH.read_text(encoding="utf-8"),
        command="cmd",
        master_seed=7,
        repetitions=REPS,
        versions=VERSIONS,
        runtime_seconds=runtime,
    )


@pytest.mark.unit
def test_counts_sum_to_repetitions(policy: Policy) -> None:
    cell = run_cell(policy, CellKey(20, 1, 0.05), REPS, 7)
    assert sum(cell.gate.values()) == REPS
    assert set(cell.metrics) == {"correct", "latency_ms", "cost_usd"}
    for counts in cell.metrics.values():
        assert sum(counts.values()) == REPS


@pytest.mark.unit
def test_study_and_markdown_are_deterministic(policy: Policy) -> None:
    a, b = _study(policy), _study(policy)
    assert a == b
    assert _render(a, policy) == _render(b, policy)
    # Only the runtime line differs when the runtime differs.
    diff = [
        (x, y)
        for x, y in zip(
            _render(a, policy, 1.0).splitlines(), _render(a, policy, 2.0).splitlines(), strict=True
        )
        if x != y
    ]
    assert len(diff) == 1 and diff[0][0].startswith("- Runtime")


@pytest.mark.unit
def test_sim_seed_is_common_across_variants_and_distinct_across_cells() -> None:
    # The seed function has no delta, factor or sigma input: same (cases, trials, rep) => same.
    assert derive_sim_seed(1, 30, 3, 5) == derive_sim_seed(1, 30, 3, 5)
    seeds = {derive_sim_seed(1, c, t, r) for c in (20, 30) for t in (1, 3) for r in range(10)}
    assert len(seeds) == 40
    assert derive_sim_seed(1, 30, 3, 5) != derive_sim_seed(2, 30, 3, 5)


@pytest.mark.unit
def test_raising_delta_never_turns_a_failing_pass_rate_into_a_better_one(policy: Policy) -> None:
    """Common random numbers: the candidate pass count of `correct` cannot rise with delta, so the
    FAIL count of the gate on `correct` cannot fall."""
    fails = [
        run_cell(policy, CellKey(80, 3, d), 6, 11).metrics["correct"]["FAIL"]
        for d in (0.0, 0.1, 0.4)
    ]
    assert fails == sorted(fails)


@pytest.mark.unit
def test_large_drop_always_fails(policy: Policy) -> None:
    """A true drop near 0.4 on 80 cases x 3 trials is far outside the interval's noise."""
    cell = run_cell(policy, CellKey(80, 3, 0.4), 5, 3)
    assert cell.gate["FAIL"] == 5


@pytest.mark.unit
def test_no_change_rarely_fails(policy: Policy) -> None:
    """Fixed-seed regression check, not a statistical claim: with alpha = 5% a false FAIL in 5
    repetitions has probability at most about 23%, and this seed gives none."""
    cell = run_cell(policy, CellKey(150, 5, 0.0), 5, 3)
    assert cell.gate["FAIL"] == 0


@pytest.mark.unit
def test_markdown_content(policy: Policy) -> None:
    text = _render(_study(policy), policy)
    for needle in (
        "Don't edit it by hand.",
        "## Table 1",
        "## Table 2: candidate worse by delta = 0.05",
        "## Table 2: candidate worse by delta = 0.1",
        "## Table 3",
        "### latency_factor = 1.25",
        "alpha/k",
        "alpha/k: 1.7%",  # 5% / 3, one decimal
        "(k): 3",
        "98.33%",  # one-sided bound confidence, 1 - alpha/k
        "96.67%",  # two-sided interval confidence, 1 - 2 alpha/k
        "primary_metric: correct",
    ):
        assert needle in text
    assert "nan" not in text.lower()
    assert "inf" not in text.lower()


@pytest.mark.unit
@pytest.mark.parametrize("bad", ["--repetitions=0", "--repetitions=-3", "--policy=/no/such.yaml"])
def test_bad_arguments_exit_2_without_writing(
    bad: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "power.md"
    with pytest.raises(SystemExit) as exc:
        main([bad, f"--out={out}"])
    assert exc.value.code == 2
    assert "error:" in capsys.readouterr().err
    assert not out.exists()


def _estimate(result: GateResult, metric: str) -> float:
    (mv,) = [m for m in result.metrics if m.metric == metric]
    assert mv.estimate is not None
    return mv.estimate


@pytest.mark.unit
def test_cell_counts_match_the_gate_results_they_come_from(policy: Policy) -> None:
    """Recount the verdicts of each repetition independently of run_cell: catches swapped
    verdict keys and counts attributed to the wrong metric. Latency is slowed past its margin so
    latency_ms and cost_usd get different verdicts and a swap between them shows."""
    key, reps, master = CellKey(30, 3, 0.05, latency_factor=1.5), 6, 11
    cell = run_cell(policy, key, reps, master)
    results = [run_repetition(policy, key, master, rep)[0] for rep in range(reps)]
    assert cell.metrics["latency_ms"] != cell.metrics["cost_usd"]
    for verdict in ("PASS", "FAIL", "INCONCLUSIVE"):
        assert cell.gate[verdict] == sum(r.verdict == verdict for r in results)
        for metric in ("correct", "latency_ms", "cost_usd"):
            expected = sum(
                m.verdict == verdict for r in results for m in r.metrics if m.metric == metric
            )
            assert cell.metrics[metric][verdict] == expected


@pytest.mark.unit
def test_each_cell_setting_reaches_the_simulator_and_nothing_else_changes(policy: Policy) -> None:
    """Common random numbers in the gate's own output: delta must not change latency, the
    latency factor must scale the latency ratio exactly, and sigma must change latency but not
    the pass/fail outcomes."""
    master, rep = 5, 2

    def run(key: CellKey) -> GateResult:
        return run_repetition(policy, key, master, rep)[0]

    plain = run(CellKey(30, 3))
    worse = run(CellKey(30, 3, delta=0.3))
    slower = run(CellKey(30, 3, latency_factor=2.0))
    noisier = run(CellKey(30, 3, latency_trial_sigma=1.0))
    assert _estimate(worse, "latency_ms") == _estimate(plain, "latency_ms")
    assert _estimate(worse, "correct") < _estimate(plain, "correct")
    assert _estimate(slower, "latency_ms") == pytest.approx(2 * _estimate(plain, "latency_ms"))
    assert _estimate(slower, "correct") == _estimate(plain, "correct")
    assert _estimate(noisier, "latency_ms") != _estimate(plain, "latency_ms")
    assert _estimate(noisier, "correct") == _estimate(plain, "correct")


def _cell(key: CellKey, gate: dict[str, int], **metrics: dict[str, int]) -> CellResult:
    return CellResult(
        key=key,
        repetitions=10,
        gate=gate,
        metrics=metrics,
        mean_true_drop=key.delta,
        n_statistical_metrics=3,
        bound_confidence=1 - 0.05 / 3,
        interval_confidence=1 - 2 * 0.05 / 3,
    )


def _v(fail: int, inconclusive: int, passed: int) -> dict[str, int]:
    return {"FAIL": fail, "INCONCLUSIVE": inconclusive, "PASS": passed}


def _row(section: str, prefix: str) -> list[str]:
    (line,) = [x for x in section.splitlines() if x.startswith(prefix)]
    return [cell.strip() for cell in line.strip("|").split("|")]


@pytest.mark.unit
def test_tables_show_the_right_cells_and_metrics(policy: Policy) -> None:
    """Hand-built counts, distinct per cell and metric, so a table that reads the wrong cell,
    metric or verdict shows a wrong number."""
    study = Study(
        main=[
            _cell(
                CellKey(20, 1, 0.0),
                _v(2, 7, 1),
                correct=_v(3, 6, 1),
                latency_ms=_v(0, 4, 6),
                cost_usd=_v(0, 2, 8),
            ),
            _cell(
                CellKey(20, 1, 0.05),
                _v(5, 5, 0),
                correct=_v(5, 4, 1),
                latency_ms=_v(0, 0, 10),
                cost_usd=_v(0, 0, 10),
            ),
        ],
        latency=[
            _cell(
                CellKey(20, 1, 0.0, 1.25, 0.2),
                _v(3, 4, 3),
                correct=_v(0, 0, 10),
                latency_ms=_v(7, 2, 1),
                cost_usd=_v(0, 1, 9),
            )
        ],
    )
    text = _render(study, policy)
    table1, rest = text.split("## Table 2", 1)
    table2, table3 = rest.split("## Table 3", 1)

    row1 = _row(table1, "| 20 | 1 |")
    assert row1[2].startswith("20.0% [") and row1[3] == "5.0%"
    assert row1[4:9] == [
        "30.0% / 60.0% / 10.0%",
        "0.0% / 40.0% / 60.0%",
        "0.0% / 20.0% / 80.0%",
        "70.0%",
        "10.0%",
    ]

    row2 = _row(table2, "| 20 | 1 |")
    assert row2[2] == "0.0500"
    assert row2[3].startswith("50.0% [") and row2[4:6] == ["50.0%", "0.0%"]
    assert row2[6].startswith("10.0% [") and row2[7] == "1.7%"  # correct PASS, not FAIL

    row3 = _row(table3, "| 0.2 | 20 | 1 |")
    assert row3[3].startswith("70.0% [") and row3[4] == "20.0%"  # latency_ms, not cost_usd
    assert row3[5].startswith("10.0% [") and row3[6] == "1.7%"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda t: t.replace("  latency_ms:", "  # latency_ms:"), "latency_ms"),
        (lambda t: t.replace("primary_metric: correct", "primary_metric: cost_usd"), "proportion"),
        (lambda t: t + "  accuracy: {kind: info}\n", "accuracy"),
    ],
)
def test_policy_the_study_cannot_use_exits_2_before_computing(
    edit: Callable[[str], str], message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "policy.yaml"
    bad.write_text(edit(POLICY_PATH.read_text(encoding="utf-8")), encoding="utf-8")
    out = tmp_path / "power.md"
    with pytest.raises(SystemExit) as exc:
        main([f"--policy={bad}", f"--out={out}"])  # default R=1000: would take minutes
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.unit
def test_out_directory_exits_2_before_computing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main([f"--out={tmp_path}"])  # default R=1000: would take minutes
    assert exc.value.code == 2
    assert "is a directory" in capsys.readouterr().err
