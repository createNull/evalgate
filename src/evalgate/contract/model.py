"""Pydantic model mirroring contracts/evalgate-results-v1.schema.json."""

import math
import re
from datetime import datetime
from typing import Annotated, Any, Final, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainValidator,
    StringConstraints,
    field_validator,
)

SCHEMA_ID: Final = "evalgate.results/v1"

# RFC 3339 date-time shape. Pydantic alone also accepts a space separator, "+0200"
# offsets and Unix timestamps, which the schema's `date-time` format rejects.
_RFC3339 = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})",
    re.ASCII,
)

NonEmptyStr = Annotated[str, Field(strict=True, min_length=1)]
MetricName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]


def _metric_value(value: object) -> bool | int | float | None:
    """Accept exactly JSON booleans, numbers and null; no coercion, no strings.

    NaN and infinities are rejected: JSON can't express them, and serializing one would
    write null, silently turning a broken value into "not applicable".
    """
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("must be a finite number")
    if value is None or isinstance(value, bool | int | float):
        return value
    raise ValueError("must be a boolean, a number or null")


def _integral_float_to_int(value: object) -> object:
    """JSON Schema treats 2.0 as an integer; store it as int 2. Booleans stay rejected."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _rfc3339(value: object) -> object:
    # Python callers may pass a datetime; AwareDatetime then requires a timezone.
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or _RFC3339.fullmatch(value) is None:
        raise ValueError("must be an RFC 3339 date-time with a timezone, e.g. 2026-01-01T00:00:00Z")
    return value


MetricValue = Annotated[bool | int | float | None, PlainValidator(_metric_value)]
Trial = Annotated[int, BeforeValidator(_integral_float_to_int), Field(strict=True, ge=0)]
Timestamp = Annotated[AwareDatetime, BeforeValidator(_rfc3339)]


class ResultRecord(BaseModel):
    """One line of an evalgate results file: one (variant, case_id, trial)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    # The JSON key is `schema`, which would shadow a BaseModel attribute.
    schema_version: Literal["evalgate.results/v1"] = Field(alias="schema")
    run_id: NonEmptyStr
    git_sha: Annotated[str, Field(strict=True)] | None = None
    suite: NonEmptyStr
    variant: NonEmptyStr
    case_id: NonEmptyStr
    trial: Trial
    started_at: Timestamp | None = None
    metrics: Annotated[dict[MetricName, MetricValue], Field(min_length=1)]
    tags: dict[str, Annotated[str, Field(strict=True)]] | None = None
    artifacts: dict[str, Any] | None = None

    @field_validator("git_sha", "started_at", "tags", "artifacts", mode="before")
    @classmethod
    def _optional_means_absent(cls, value: object) -> object:
        # The schema has no null for these fields: leave them out instead.
        if value is None:
            raise ValueError("must not be null; omit the field instead")
        return value

    def to_json_line(self) -> str:
        """Serialize as one results line that `load_results` accepts.

        Writes the `schema` key and leaves out unset optional fields (the schema has no
        null for them). Null metric values are kept.
        """
        return self.model_dump_json(by_alias=True, exclude_none=True)


__all__ = ["SCHEMA_ID", "ResultRecord"]
