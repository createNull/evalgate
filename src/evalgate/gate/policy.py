"""The policy file (`policy.yaml`): thresholds and per-metric rules for the gate.

The `judge` block and each metric's `requires_judge` flag are parsed and validated here but
not acted on by the verdict engine; the judge-calibration task (T6.4) uses them.
"""

import re
from collections.abc import Hashable
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    model_validator,
)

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
    """A non-negative numeric metric (latency, cost), gated on the ratio of means."""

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


class JudgeSettings(_Frozen):
    min_kappa: Annotated[float, Field(ge=-1, le=1, allow_inf_nan=False)] | None = None


class Policy(_Frozen):
    schema_version: Literal["evalgate.policy/v1"] = Field(alias="schema")
    alpha: Annotated[float, Field(gt=0, lt=0.5, allow_inf_nan=False)]
    # Capped: memory grows with resamples × cases (about 240 MB at 100,000 × 150 cases).
    bootstrap_resamples: Annotated[StrictInt, Field(ge=1, le=100_000)]
    seed: Annotated[StrictInt, Field(ge=0)]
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


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys; plain `safe_load` silently keeps the last one,
    so a second entry for a metric could quietly replace (or disable) its rule."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, Any]:
        seen: set[Hashable] = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue  # `<<: *anchor` merges are resolved by the parent class
            key = self.construct_object(key_node, deep=deep)
            if isinstance(key, Hashable) and key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            if isinstance(key, Hashable):
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _format_validation_error(path: Path, exc: ValidationError) -> str:
    lines = [f"{path}: invalid policy"]
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"]) or "(root)"
        lines.append(f"  {loc}: {err['msg']}")
    return "\n".join(lines)


def load_policy(path: Path) -> Policy:
    """Read, parse and validate a policy file; raise PolicyError naming the file on any problem."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PolicyError(f"{path}: cannot read policy file: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise PolicyError(f"{path}: policy file is not valid UTF-8: {exc}") from exc
    try:
        raw: object = yaml.load(text, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise PolicyError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise PolicyError(f"{path}: policy must be a mapping at the top level")
    try:
        return Policy.model_validate(raw)
    except ValidationError as exc:
        raise PolicyError(_format_validation_error(path, exc)) from exc
