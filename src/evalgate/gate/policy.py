"""The policy file (`policy.yaml`): thresholds and per-metric rules for the gate.

The `judge` block says how far the judge can be trusted: `min_kappa`, and in `agreement` the
path of an `evalgate judge-agreement` JSON report, relative to the policy file. The verdict
engine refuses `requires_judge` metrics unless the report's kappa is high enough.
"""

import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationInfo,
    field_validator,
    model_validator,
)

from evalgate.judge import Agreement, load_agreement
from evalgate.yaml_file import load_yaml_model

SCHEMA_ID = "evalgate.policy/v1"
_METRIC_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

Direction = Literal["higher", "lower"]


class PolicyError(ValueError):
    """The policy file is missing, unreadable or invalid."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProportionMetric(_Frozen):
    """A pass-rate metric, gated on the paired difference of pass rates."""

    kind: Literal["proportion"]
    direction: Direction
    min_effect: Annotated[float, Field(gt=0, lt=1, allow_inf_nan=False)]
    requires_judge: StrictBool = False


class ContinuousMetric(_Frozen):
    """A non-negative numeric metric (latency, cost), gated on the geometric mean ratio."""

    kind: Literal["continuous"]
    direction: Direction
    max_regression_pct: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    requires_judge: StrictBool = False

    @model_validator(mode="after")
    def _higher_is_better_needs_below_100(self) -> "ContinuousMetric":
        if self.direction == "higher" and self.max_regression_pct >= 100:
            raise ValueError("max_regression_pct must be below 100 when direction is 'higher'")
        return self


class HardMetric(_Frozen):
    """A boolean metric where any violating trial in the candidate fails the gate."""

    kind: Literal["hard"]
    # Strict: `fail_if: 1` or `"true"` is more likely a typo than a decision.
    fail_if: StrictBool


class InfoMetric(_Frozen):
    """Reported only, never gates."""

    kind: Literal["info"]


MetricPolicy = Annotated[
    ProportionMetric | ContinuousMetric | HardMetric | InfoMetric, Field(discriminator="kind")
]


class AgreementFile(_Frozen):
    path: Path
    report: Agreement


class JudgeSettings(_Frozen):
    # Strict: `min_kappa: no` would otherwise mean 0, which every useless judge reaches.
    min_kappa: Annotated[float, Field(strict=True, ge=-1, le=1, allow_inf_nan=False)] | None = None
    # In the file: the report's path. Here: that path and the loaded report.
    agreement: AgreementFile | None = None

    @field_validator("agreement", mode="before")
    @classmethod
    def _load_report(cls, value: object, info: ValidationInfo) -> object:
        if value is None or isinstance(value, AgreementFile):
            return value
        # The context is the policy file's folder. A mapping written into the policy itself
        # is refused: the numbers must come from a report.
        if not isinstance(value, str) or not isinstance(info.context, Path):
            raise ValueError("must be the path of a JSON report of judge-agreement")
        path = info.context / value
        return AgreementFile(path=path, report=load_agreement(path))


class Policy(_Frozen):
    schema_version: Literal["evalgate.policy/v1"] = Field(alias="schema")
    alpha: Annotated[float, Field(gt=0, lt=0.5, allow_inf_nan=False)]
    min_trials: Annotated[StrictInt, Field(ge=1)]
    # Below this many paired cases a proportion or continuous metric stays INCONCLUSIVE:
    # the intervals' error guarantees need enough cases (ADR-0001 §5).
    min_cases: Annotated[StrictInt, Field(ge=2)] = 20
    on_inconclusive: Literal["warn", "fail"]
    primary_metric: str
    metrics: Annotated[dict[str, MetricPolicy], Field(min_length=1)]
    judge: JudgeSettings = JudgeSettings()

    @model_validator(mode="after")
    def _check_metrics(self) -> "Policy":
        for name in self.metrics:
            if not _METRIC_NAME.fullmatch(name):
                raise ValueError(f"metric name {name!r} must match {_METRIC_NAME.pattern}")
        primary = self.metrics.get(self.primary_metric)
        if primary is None:
            raise ValueError(f"primary_metric {self.primary_metric!r} is not in metrics")
        if primary.kind == "info":
            raise ValueError(f"primary_metric {self.primary_metric!r} must not be an info metric")
        return self


def load_policy(path: Path) -> Policy:
    """Read, parse and validate a policy file; raise PolicyError naming the file on any problem."""
    return load_yaml_model(path, Policy, what="policy", error=PolicyError, context=path.parent)
