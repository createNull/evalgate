"""The results model and the JSON Schema must agree on every fixture line."""

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from evalgate.contract import ResultRecord

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts" / "evalgate-results-v1.schema.json"
FIXTURES = ROOT / "tests" / "fixtures" / "contract"


def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _lines(name: str) -> list[dict[str, Any]]:
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _under(path: str, expected: str) -> bool:
    return path == expected or path.startswith(expected + ".")


def _schema_error_paths(validator: Draft202012Validator, record: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for error in validator.iter_errors(record):
        parts = [str(p) for p in error.absolute_path]
        if error.validator == "required":
            missing = [k for k in error.validator_value if k not in error.instance]
            paths.extend(".".join([*parts, name]) for name in missing)
        else:
            paths.append(".".join(parts))
    return paths


def _model_error_paths(record: dict[str, Any]) -> list[str]:
    with pytest.raises(ValidationError) as info:
        ResultRecord.model_validate(record)
    return [".".join(str(p) for p in e["loc"]) for e in info.value.errors()]


@pytest.mark.unit
def test_valid_fixtures_accepted_by_schema_and_model() -> None:
    # Asserts: every line in agreement_valid.jsonl passes jsonschema (with format checking)
    # and builds a ResultRecord.
    validator = _validator()
    records = _lines("agreement_valid.jsonl")
    assert len(records) >= 20
    for record in records:
        assert validator.is_valid(record), record
        ResultRecord.model_validate(record)


@pytest.mark.unit
def test_invalid_fixtures_rejected_by_both_for_the_intended_field() -> None:
    # Asserts: every line in agreement_invalid.jsonl is rejected by jsonschema and by the
    # model, and every error on both sides is located at the field named by "_expect"
    # (an unknown field, ignored by both) so a line cannot fail for an accidental reason.
    validator = _validator()
    records = _lines("agreement_invalid.jsonl")
    assert len(records) >= 40
    for record in records:
        expected = record["_expect"]
        schema_paths = _schema_error_paths(validator, record)
        model_paths = _model_error_paths(record)
        assert schema_paths, record
        assert model_paths, record
        assert all(_under(p, expected) for p in schema_paths), (record, schema_paths)
        assert all(_under(p, expected) for p in model_paths), (record, model_paths)


@pytest.mark.unit
def test_null_metrics_are_accepted_and_preserved() -> None:
    # Asserts: null metric values survive as None; ints, floats and bools keep their type.
    base = _lines("agreement_valid.jsonl")[0]
    record = ResultRecord.model_validate(
        {**base, "metrics": {"a": None, "b": 1, "c": 1.0, "d": True}}
    )
    assert record.metrics == {"a": None, "b": 1, "c": 1.0, "d": True}
    assert type(record.metrics["b"]) is int
    assert type(record.metrics["c"]) is float
    assert type(record.metrics["d"]) is bool


@pytest.mark.unit
def test_unknown_fields_are_ignored() -> None:
    # Asserts: additionalProperties true in the schema means extra keys are dropped silently.
    base = _lines("agreement_valid.jsonl")[1]
    record = ResultRecord.model_validate({**base, "extra_field": 1})
    assert not hasattr(record, "extra_field")
    assert "extra_field" not in record.model_dump()


@pytest.mark.unit
def test_integral_float_trial_is_stored_as_int_and_timestamp_is_aware() -> None:
    # Asserts: trial 2.0 is accepted like jsonschema does and stored as int 2; started_at
    # keeps its offset.
    base = _lines("agreement_valid.jsonl")[1]
    record = ResultRecord.model_validate(
        {**base, "trial": 2.0, "started_at": "2026-03-04T05:06:07+02:00"}
    )
    assert record.trial == 2
    assert type(record.trial) is int
    assert record.started_at is not None
    offset = record.started_at.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 7200
    assert record.schema_version == "evalgate.results/v1"


@pytest.mark.unit
def test_python_datetime_accepted_when_timezone_aware() -> None:
    # Asserts: writers may pass a datetime object; like the schema, it needs a timezone.
    base = _lines("agreement_valid.jsonl")[1]
    when = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
    assert ResultRecord.model_validate({**base, "started_at": when}).started_at == when
    with pytest.raises(ValidationError):
        ResultRecord.model_validate({**base, "started_at": datetime(2026, 3, 4, 5, 6, 7)})


@pytest.mark.unit
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_metric_values_rejected(value: float) -> None:
    # Asserts: NaN and infinities can't come from JSON; built in Python they are rejected,
    # because serializing them would write null ("not applicable").
    base = _lines("agreement_valid.jsonl")[1]
    with pytest.raises(ValidationError):
        ResultRecord.model_validate({**base, "metrics": {"score": value}})
