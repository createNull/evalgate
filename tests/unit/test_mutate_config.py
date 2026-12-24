"""Loading and validating mutants.yaml, and splitting its command."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from evalgate.mutate import MutantsError, load_mutants
from evalgate.mutate.config import command_arguments

pytestmark = pytest.mark.unit

COMMAND = "run --trials {trials} --variant {variant} --out {out}"


def base_doc() -> dict[str, Any]:
    return {
        "schema": "evalgate.mutants/v1",
        "suite": "demo/smoke",
        "command": COMMAND,
        "trials": 2,
        "max_minutes": None,
        "aa_runs": 1,
        "variants": [{"name": "weak", "env": {"SWITCH": "weak"}, "description": "weaker"}],
    }


def write(tmp_path: Path, doc: object) -> Path:
    path = tmp_path / "mutants.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


def test_valid_file_loads_with_the_default_extra_ms(tmp_path: Path) -> None:
    config = load_mutants(write(tmp_path, base_doc()))
    assert config.extra_ms_per_result == 0
    assert (config.trials, config.aa_runs, config.max_minutes) == (2, 1, None)
    assert config.variants[0].env == {"SWITCH": "weak"}


def test_boundary_values_are_accepted(tmp_path: Path) -> None:
    doc = base_doc() | {"trials": 1, "aa_runs": 0, "max_minutes": 1, "extra_ms_per_result": 0}
    assert load_mutants(write(tmp_path, doc)).max_minutes == 1


def variant(**changes: Any) -> dict[str, Any]:
    return {"name": "weak", "env": {"SWITCH": "weak"}, "description": "weaker"} | changes


@pytest.mark.parametrize(
    ("change", "field", "text"),
    [
        ({"schema": "evalgate.mutants/v2"}, "schema", "evalgate.mutants/v1"),
        ({"suite": ""}, "suite", "at least 1"),
        ({"suite": 3}, "suite", "string"),
        ({"trials": 0}, "trials", "greater than or equal to 1"),
        ({"trials": "2"}, "trials", "integer"),
        ({"trials": True}, "trials", "integer"),
        ({"aa_runs": -1}, "aa_runs", "greater than or equal to 0"),
        ({"aa_runs": 1.5}, "aa_runs", "integer"),
        ({"max_minutes": 0}, "max_minutes", "greater than 0"),
        ({"max_minutes": "10"}, "max_minutes", "number"),
        ({"max_minutes": float("inf")}, "max_minutes", "finite"),
        ({"extra_ms_per_result": -1}, "extra_ms_per_result", "greater than or equal to 0"),
        ({"extra_ms_per_result": float("nan")}, "extra_ms_per_result", "finite"),
        ({"surprise": 1}, "surprise", "Extra inputs"),
        ({"variants": []}, "variants", "at least 1"),
        ({"variants": [variant(), variant()]}, "variants", "unique, repeated: weak"),
        ({"variants": [variant(name="Weak")]}, "variants.0.name", "must match"),
        ({"variants": [variant(name="-weak")]}, "variants.0.name", "must match"),
        ({"variants": [variant(name="we ak")]}, "variants.0.name", "must match"),
        ({"variants": [variant(name="../x")]}, "variants.0.name", "must match"),
        ({"variants": [variant(name="weak\n")]}, "variants.0.name", "must match"),
        ({"variants": [variant(name="baseline")]}, "variants.0.name", "reserved"),
        ({"variants": [variant(name="aa-1")]}, "variants.0.name", "reserved"),
        ({"variants": [variant(name="aa-12")]}, "variants.0.name", "reserved"),
        ({"variants": [variant(description="")]}, "variants.0.description", "at least 1"),
        ({"variants": [variant(env={})]}, "variants.0.env", "at least 1"),
        ({"variants": [variant(env={"S": False})]}, "variants.0.env.S", "quotes"),
        ({"variants": [variant(env={"S": 1})]}, "variants.0.env.S", "quotes"),
        ({"variants": [variant(env={"S": "a\0"})]}, "variants.0.env.S", "NUL"),
        ({"variants": [variant(env={"A=B": "x"})]}, "variants.0.env.A=B.[key]", "pattern"),
        ({"variants": [variant(env={"": "x"})]}, "variants.0.env..[key]", "pattern"),
        ({"variants": [variant(extra=1)]}, "variants.0.extra", "Extra inputs"),
        ({"command": "run {trials} {variant}"}, "command", "must contain {out}"),
        ({"command": "run {variant} {out}"}, "command", "must contain {trials}"),
        ({"command": "run {trials} {out}"}, "command", "must contain {variant}"),
        ({"command": COMMAND + " {suite}"}, "command", "unknown placeholder {suite}"),
        ({"command": COMMAND + " {}"}, "command", "unknown placeholder {}"),
        ({"command": COMMAND + " 'open"}, "command", "cannot split"),
    ],
)
def test_every_error_names_the_file_and_the_field(
    tmp_path: Path, change: dict[str, Any], field: str, text: str
) -> None:
    path = write(tmp_path, base_doc() | change)
    with pytest.raises(MutantsError) as info:
        load_mutants(path)
    message = str(info.value)
    assert message.startswith(f"{path}: invalid mutants\n")
    assert f"  {field}: " in message
    assert text in message


@pytest.mark.parametrize(
    "field", ["schema", "suite", "command", "trials", "max_minutes", "aa_runs", "variants"]
)
def test_missing_field(tmp_path: Path, field: str) -> None:
    doc = base_doc()
    del doc[field]
    with pytest.raises(MutantsError, match=f"  {field}: Field required"):
        load_mutants(write(tmp_path, doc))


def test_unquoted_off_says_that_it_needs_quotes(tmp_path: Path) -> None:
    text = yaml.safe_dump(base_doc()).replace("SWITCH: weak", "SWITCH: off")
    path = tmp_path / "mutants.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(MutantsError, match="variants.0.env.SWITCH: .*quotes"):
        load_mutants(path)


@pytest.mark.parametrize(
    ("content", "text"),
    [
        (b"trials: 1\ntrials: 2\n", "duplicate key 'trials'"),
        (b"variants: [{env: {A: x, A: y}}]\n", "duplicate key 'A'"),
        (b"a: [unclosed\n", "invalid YAML"),
        (b"- a list\n", "mutants must be a mapping"),
        (b"\xff\xfe", "not valid UTF-8"),
    ],
)
def test_unreadable_content(tmp_path: Path, content: bytes, text: str) -> None:
    path = tmp_path / "mutants.yaml"
    path.write_bytes(content)
    with pytest.raises(MutantsError, match=text) as info:
        load_mutants(path)
    assert str(path) in str(info.value)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(MutantsError, match="cannot read mutants file"):
        load_mutants(tmp_path / "none.yaml")


def test_placeholders_are_filled_inside_arguments_after_splitting() -> None:
    arguments = command_arguments(
        "make eval TRIALS={trials} 'V={variant} x' OUT={out}",
        trials=3,
        variant="weak",
        out=Path("/a b/{variant}/weak.jsonl"),
    )
    assert arguments == [
        "make",
        "eval",
        "TRIALS=3",
        "V=weak x",
        "OUT=/a b/{variant}/weak.jsonl",
    ]
