"""Tests for the evalgate pytest plugin, run through pytest's own `pytester` fixture.

The plugin loads through its `pytest11` entry point in every nested run, so no `-p` is passed.
Pytester docs: https://docs.pytest.org/en/stable/how-to/writing_plugins.html#testing-plugins
"""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from evalgate.aggregate import aggregate_results
from evalgate.contract import ResultRecord, load_results

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((REPO / "contracts" / "evalgate-results-v1.schema.json").read_text())
DEMO = REPO / "examples" / "pytest_demo" / "test_demo.py"
OUT = "out/results.jsonl"


def run(pytester: pytest.Pytester, source: str, *args: str) -> pytest.RunResult:
    pytester.makepyfile(test_mod=source)
    return pytester.runpytest("--evalgate-out", OUT, *args)


def records(pytester: pytest.Pytester) -> list[ResultRecord]:
    return load_results(pytester.path / OUT)


def passed_by_case(pytester: pytest.Pytester) -> dict[tuple[str, int], bool | None]:
    out: dict[tuple[str, int], bool | None] = {}
    for r in records(pytester):
        value = r.metrics["passed"]
        assert value is None or isinstance(value, bool)
        out[(r.case_id, r.trial)] = value
    return out


def test_inactive_plugin_changes_nothing(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_mod="""
        import pytest

        @pytest.mark.evalgate_case(case_id="x")
        def test_a(): pass

        @pytest.mark.parametrize("v", [1, 2])
        def test_b(v): pass
        """
    )
    result = pytester.runpytest("--collect-only", "-q")
    assert result.outlines[:3] == [
        "test_mod.py::test_a",
        "test_mod.py::test_b[1]",
        "test_mod.py::test_b[2]",
    ]
    result = pytester.runpytest("--strict-markers")
    result.assert_outcomes(passed=3)
    assert "records (" not in result.stdout.str()
    assert "flaky cases" not in result.stdout.str()
    assert not list(pytester.path.rglob("*.jsonl"))


def test_inactive_fixtures_work(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_mod="""
        def test_a(evalgate_record, evalgate_trial):
            evalgate_record("x", 1)
            assert evalgate_trial == 0
        """
    )
    pytester.runpytest().assert_outcomes(passed=1)


def test_cases_times_trials_exact_records(pytester: pytest.Pytester) -> None:
    result = run(
        pytester,
        """
        def test_a(): pass
        def test_b(): assert False
        """,
        "--evalgate-trials",
        "3",
        "--evalgate-variant",
        "cand",
        "--evalgate-suite",
        "s1",
        "--evalgate-run-id",
        "r9",
    )
    result.assert_outcomes(passed=3, failed=3)
    recs = records(pytester)
    assert [(r.case_id, r.trial, r.metrics) for r in recs] == [
        ("test_mod.py::test_a", 0, {"passed": True}),
        ("test_mod.py::test_a", 1, {"passed": True}),
        ("test_mod.py::test_a", 2, {"passed": True}),
        ("test_mod.py::test_b", 0, {"passed": False}),
        ("test_mod.py::test_b", 1, {"passed": False}),
        ("test_mod.py::test_b", 2, {"passed": False}),
    ]
    assert {(r.variant, r.suite, r.run_id) for r in recs} == {("cand", "s1", "r9")}
    line = (pytester.path / OUT).read_text().splitlines()[0]
    assert set(json.loads(line)) == {
        "schema",
        "run_id",
        "suite",
        "variant",
        "case_id",
        "trial",
        "metrics",
    }


def test_defaults_and_node_ids_show_trials(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_mod="def test_a(): pass")
    result = pytester.runpytest("--evalgate-out", OUT, "--evalgate-trials", "2", "-v")
    assert "test_mod.py::test_a[trial0] PASSED" in result.stdout.str()
    assert "test_mod.py::test_a[trial1] PASSED" in result.stdout.str()
    (rec, _) = records(pytester)
    assert (rec.variant, rec.suite, rec.run_id) == ("baseline", "pytest", "pytest-baseline")


def test_passed_mapping(pytester: pytest.Pytester) -> None:
    run(
        pytester,
        """
        import pytest

        @pytest.fixture
        def bad_setup(): raise RuntimeError("setup")

        @pytest.fixture
        def bad_teardown():
            yield
            raise RuntimeError("teardown")

        def test_pass(): pass
        def test_assert(): assert False
        def test_setup_error(bad_setup): pass
        def test_teardown_error(bad_teardown): pass
        def test_skip(): pytest.skip("no")
        @pytest.mark.skip
        def test_skip_mark(): pass
        @pytest.mark.xfail
        def test_xfail(): assert False
        @pytest.mark.xfail
        def test_xpass(): pass
        @pytest.mark.xfail(strict=True)
        def test_xpass_strict(): pass
        """,
    )
    assert passed_by_case(pytester) == {
        ("test_mod.py::test_assert", 0): False,
        ("test_mod.py::test_pass", 0): True,
        ("test_mod.py::test_setup_error", 0): False,
        ("test_mod.py::test_skip", 0): None,
        ("test_mod.py::test_skip_mark", 0): None,
        ("test_mod.py::test_teardown_error", 0): False,
        ("test_mod.py::test_xfail", 0): False,
        ("test_mod.py::test_xpass", 0): True,
        ("test_mod.py::test_xpass_strict", 0): False,
    }


def test_recorded_metrics(pytester: pytest.Pytester) -> None:
    run(
        pytester,
        """
        def test_a(evalgate_record):
            evalgate_record("score", 0.5)
            evalgate_record("tokens", 12)
            evalgate_record("flag", True)
            evalgate_record("missing", None)

        def test_fail_after_record(evalgate_record):
            evalgate_record("score", 0.25)
            assert False
        """,
    )
    by_case = {r.case_id: r.metrics for r in records(pytester)}
    assert by_case["test_mod.py::test_a"] == {
        "passed": True,
        "score": 0.5,
        "tokens": 12,
        "flag": True,
        "missing": None,
    }
    assert by_case["test_mod.py::test_fail_after_record"] == {"passed": False, "score": 0.25}


@pytest.mark.parametrize(
    "call",
    [
        'record("Bad", 1)',
        'record("1x", 1)',
        'record("", 1)',
        'record("passed", True)',
        'record("x", "text")',
        'record("x", float("nan"))',
        'record("x", float("inf"))',
        'record("x", [1])',
        'record("x", 1); record("x", 2)',
    ],
)
def test_record_validation_fails_the_test(pytester: pytest.Pytester, call: str) -> None:
    result = run(
        pytester,
        f"""
        def test_a(evalgate_record):
            record = evalgate_record
            {call}
        """,
    )
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*ValueError*"])
    assert passed_by_case(pytester) == {("test_mod.py::test_a", 0): False}


def test_record_validates_when_inactive(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_mod="""
        def test_a(evalgate_record):
            evalgate_record("score", 1)
            evalgate_record("score", 2)
        """
    )
    pytester.runpytest().assert_outcomes(failed=1)


def test_marker_case_id_and_node_id_default(pytester: pytest.Pytester) -> None:
    run(
        pytester,
        """
        import pytest

        @pytest.mark.evalgate_case(case_id="my/case")
        def test_marked(): pass

        def test_unmarked(): pass

        class TestK:
            def test_m(self): pass

        two = pytest.mark.evalgate_case(case_id="two")

        @pytest.mark.parametrize("v", [1, pytest.param(2, marks=two)])
        def test_param(v): pass
        """,
        "--evalgate-trials",
        "2",
    )
    assert {r.case_id for r in records(pytester)} == {
        "my/case",
        "test_mod.py::test_unmarked",
        "test_mod.py::TestK::test_m",
        "test_mod.py::test_param[1]",
        "two",
    }


def test_duplicate_case_id_is_an_error(pytester: pytest.Pytester) -> None:
    result = run(
        pytester,
        """
        import pytest

        @pytest.mark.evalgate_case(case_id="same")
        def test_a(): pass

        @pytest.mark.evalgate_case(case_id="same")
        def test_b(): pass
        """,
    )
    assert result.ret != 0
    result.stderr.fnmatch_lines(["*'same'*test_mod.py::test_a*test_mod.py::test_b*"])


def test_marker_on_parametrized_test_is_a_duplicate(pytester: pytest.Pytester) -> None:
    result = run(
        pytester,
        """
        import pytest

        @pytest.mark.evalgate_case(case_id="same")
        @pytest.mark.parametrize("v", [1, 2])
        def test_a(v): pass
        """,
    )
    assert result.ret != 0
    result.stderr.fnmatch_lines(["*'same'*test_a[[]1-trial0]*test_a[[]2-trial0]*"])


@pytest.mark.parametrize(
    "marker",
    [
        'evalgate_case("x")',
        "evalgate_case",
        'evalgate_case(case_id="")',
        "evalgate_case(case_id=3)",
        'evalgate_case(case_id="x", extra=1)',
        'evalgate_case(name="x")',
    ],
)
def test_bad_marker_usage(pytester: pytest.Pytester, marker: str) -> None:
    result = run(
        pytester,
        f"""
        import pytest

        @pytest.mark.{marker}
        def test_a(): pass
        """,
    )
    assert result.ret != 0
    assert "evalgate_case" in result.stderr.str()


def test_unrepeatable_items_are_an_error(pytester: pytest.Pytester) -> None:
    result = run(
        pytester,
        """
        import unittest

        def test_plain(): pass

        class T(unittest.TestCase):
            def test_u(self): pass
        """,
    )
    assert result.ret != 0
    result.stderr.fnmatch_lines(["*test_mod.py::T::test_u*"])
    assert "test_plain" not in result.stderr.str()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--evalgate-out", OUT, "--evalgate-trials", "0"], "at least 1"),
        (["--evalgate-out", OUT, "--evalgate-variant", ""], "--evalgate-variant"),
        (["--evalgate-out", OUT, "--evalgate-suite", " "], "--evalgate-suite"),
        (["--evalgate-out", OUT, "--evalgate-run-id", ""], "--evalgate-run-id"),
        (["--evalgate-trials", "2"], "--evalgate-trials requires --evalgate-out"),
        (["--evalgate-variant", "v", "--evalgate-suite", "s"], "requires --evalgate-out"),
        (["--evalgate-run-id", "r"], "--evalgate-run-id requires --evalgate-out"),
        (["--evalgate-out", ""], "--evalgate-out must not be empty"),
    ],
)
def test_option_validation(pytester: pytest.Pytester, args: list[str], message: str) -> None:
    pytester.makepyfile(test_mod="def test_a(): pass")
    result = pytester.runpytest(*args)
    assert result.ret != 0
    assert message in result.stderr.str()
    assert not list(pytester.path.rglob("*.jsonl"))


def test_written_file_validates(pytester: pytest.Pytester) -> None:
    run(
        pytester,
        """
        import pytest

        def test_a(evalgate_record):
            evalgate_record("score", 0.5)

        def test_b(): assert False
        def test_c(): pytest.skip("x")
        """,
        "--evalgate-trials",
        "2",
    )
    assert len(records(pytester)) == 6
    validator = Draft202012Validator(SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER)
    for line in (pytester.path / OUT).read_text().splitlines():
        validator.validate(json.loads(line))


def test_identical_runs_are_byte_identical(pytester: pytest.Pytester) -> None:
    source = """
    def test_a(evalgate_record):
        evalgate_record("score", 0.5)
    def test_b(): assert False
    """
    run(pytester, source, "--evalgate-trials", "3")
    first = (pytester.path / OUT).read_bytes()
    (pytester.path / OUT).unlink()
    run(pytester, source, "--evalgate-trials", "3")
    assert (pytester.path / OUT).read_bytes() == first


def test_deselected_unrepeatable_items_are_ignored(pytester: pytest.Pytester) -> None:
    source = """
        import unittest

        def test_plain(): pass

        class T(unittest.TestCase):
            def test_u(self): pass
        """
    result = run(pytester, source, "-k", "not test_u")
    assert result.ret == 0
    assert [r.case_id for r in records(pytester)] == ["test_mod.py::test_plain"]


_PLAIN = """
    def test_fails(): assert False
    def test_ok(): pass
    """
_DUPLICATE = """
    import pytest

    @pytest.mark.evalgate_case(case_id="same")
    def test_a(): pass

    @pytest.mark.evalgate_case(case_id="same")
    def test_b(): pass
    """


@pytest.mark.parametrize(
    ("args", "source"),
    [
        (["--collect-only"], _PLAIN),
        (["--setup-only"], _PLAIN),  # no call phase: nothing ran, so no `passed: true`
        (["--setup-plan"], _PLAIN),
        (["-k", "nomatch"], _PLAIN),
        (["--evalgate-trials", "0"], _PLAIN),  # usage error from the options
        ([], _DUPLICATE),  # usage error at collection
    ],
)
def test_existing_file_kept_when_no_trial_finished(
    pytester: pytest.Pytester, args: list[str], source: str
) -> None:
    out = pytester.path / OUT
    out.parent.mkdir()
    out.write_text("previous\n", encoding="utf-8")
    result = run(pytester, source, *args)
    assert out.read_text(encoding="utf-8") == "previous\n"
    if "--evalgate-trials" not in args:  # the summary needs a configured plugin
        assert "results not written" in result.stdout.str()


def test_existing_file_kept_after_a_collection_error(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_broken="def test_x(:\n    pass\n")
    out = pytester.path / OUT
    out.parent.mkdir()
    out.write_text("previous\n", encoding="utf-8")
    result = run(pytester, "def test_a(): pass")
    assert result.ret == pytest.ExitCode.INTERRUPTED
    assert out.read_text(encoding="utf-8") == "previous\n"
    assert "results not written" in result.stdout.str()


def test_nothing_written_when_nothing_is_selected(pytester: pytest.Pytester) -> None:
    result = run(pytester, "def test_a(): pass", "-k", "nomatch")
    assert not (pytester.path / OUT).exists()
    assert "no trial finished" in result.stdout.str()
    assert "flaky" not in result.stdout.str()


def test_records_sorted_by_case_then_trial(pytester: pytest.Pytester) -> None:
    run(
        pytester,
        """
        import pytest

        @pytest.mark.evalgate_case(case_id="b")
        def test_first(): pass

        @pytest.mark.evalgate_case(case_id="a")
        def test_second(): pass
        """,
        "--evalgate-trials",
        "2",
    )
    lines = (pytester.path / OUT).read_text(encoding="utf-8").splitlines()
    assert [(json.loads(x)["case_id"], json.loads(x)["trial"]) for x in lines] == [
        ("a", 0),
        ("a", 1),
        ("b", 0),
        ("b", 1),
    ]


def test_stopped_run_is_flagged_incomplete(pytester: pytest.Pytester) -> None:
    result = run(
        pytester,
        """
        def test_a(): assert False
        def test_b(): pass
        """,
        "--evalgate-trials",
        "2",
        "-x",
    )
    assert len(records(pytester)) == 1
    assert "WARNING: incomplete run, 1 of 4 selected trials finished" in result.stdout.str()


def test_a_rerun_records_only_the_first_run(pytester: pytest.Pytester) -> None:
    # Re-runs a failing item the way pytest-rerunfailures does (runtestprotocol again).
    pytester.makeconftest(
        """
        import pytest
        from _pytest.runner import runtestprotocol

        @pytest.hookimpl(tryfirst=True)
        def pytest_runtest_protocol(item, nextitem):
            reports = runtestprotocol(item, nextitem=nextitem, log=False)
            if any(r.failed for r in reports):
                reports = runtestprotocol(item, nextitem=nextitem, log=False)
            for r in reports:
                item.ihook.pytest_runtest_logreport(report=r)
            return True
        """
    )
    result = run(
        pytester,
        """
        calls = []

        def test_a(evalgate_record):
            calls.append(1)
            evalgate_record("attempt", len(calls))
            assert len(calls) > 1
        """,
    )
    assert [(r.case_id, r.trial, r.metrics) for r in records(pytester)] == [
        ("test_mod.py::test_a", 0, {"passed": False, "attempt": 1})
    ]
    assert "1 trial run(s) repeated by a rerun" in result.stdout.str()
    # The rerun records "attempt" again; it must not fail as a duplicate of the first run's.
    result.assert_outcomes(passed=1)


def test_xdist_is_refused(pytester: pytest.Pytester) -> None:
    # Stand-in for pytest-xdist's -n option (dest "numprocesses"); xdist isn't a dependency.
    pytester.makeconftest(
        """
        def pytest_addoption(parser):
            parser.addoption("--numprocesses", dest="numprocesses", default=None)
        """
    )
    result = run(pytester, "def test_a(): pass", "--numprocesses", "2")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert "does not support pytest-xdist" in result.stderr.str()
    assert not (pytester.path / OUT).exists()


def test_written_after_interrupt(pytester: pytest.Pytester) -> None:
    # A KeyboardInterrupt would escape an in-process nested run, so use a subprocess.
    pytester.makepyfile(
        test_mod="""
        def test_a(): pass
        def test_b(): raise KeyboardInterrupt
        def test_c(): pass
        """
    )
    pytester.runpytest_subprocess("--evalgate-out", OUT)
    assert {(r.case_id) for r in records(pytester)} == {"test_mod.py::test_a"}


def test_terminal_summary_lists_flaky_cases(pytester: pytest.Pytester) -> None:
    result = run(
        pytester,
        """
        def test_steady(): pass

        def test_flip(evalgate_trial):
            assert evalgate_trial % 2 == 0
        """,
        "--evalgate-trials",
        "4",
    )
    out = result.stdout.str()
    assert f"results: {OUT}" in out
    assert "8 records (2 cases x 4 trials)" in out
    assert "flaky cases: test_mod.py::test_flip" in out


def test_terminal_summary_none_flaky(pytester: pytest.Pytester) -> None:
    result = run(pytester, "def test_a(): pass", "--evalgate-trials", "2")
    assert "flaky cases: none" in result.stdout.str()


def test_demo_with_five_trials_flags_flaky_tests(pytester: pytest.Pytester) -> None:
    """Done-when: the demo at 5 trials gives valid JSONL; the flaky tests come out flaky."""
    pytester.makepyfile(test_demo=DEMO.read_text())
    result = pytester.runpytest("--evalgate-out", OUT, "--evalgate-trials", "5")
    assert result.ret == 1  # test_always_fail fails on purpose
    agg = aggregate_results(load_results(pytester.path / OUT))
    (variant,) = agg.variants
    stability = {c.case_id: c.stability for c in variant.cases if c.metric == "passed"}
    assert stability == {
        "demo/always-pass": "stable_pass",
        "demo/always-pass-plain": "stable_pass",
        "demo/always-fail": "stable_fail",
        "demo/flaky-coin": "flaky",
        "test_demo.py::test_flaky_80_unmarked": "flaky",
    }
    assert {c.case_id for c in variant.cases if c.metric == "score" and c.n_values} == {
        "demo/always-pass"
    }
    assert (
        "flaky cases: demo/flaky-coin, test_demo.py::test_flaky_80_unmarked" in result.stdout.str()
    )
