"""The study file (`mutants.yaml`): the command, the A/A runs and the seeded regressions."""

import re
import shlex
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    StringConstraints,
    field_validator,
)

from evalgate.yaml_file import load_yaml_model

SCHEMA_ID = "evalgate.mutants/v1"
BASELINE = "baseline"
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
_AA_NAME = re.compile(r"aa-[0-9]+")
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_REQUIRED = ("{trials}", "{variant}", "{out}")


class MutantsError(ValueError):
    """The mutants file is missing, unreadable or invalid."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _env_value(value: object) -> object:
    if not isinstance(value, str):
        raise ValueError(
            "must be a string; put quotes around it "
            '(YAML reads an unquoted on, off, yes or no as a boolean: write "off")'
        )
    if "\0" in value:
        raise ValueError("must not contain a NUL character")
    return value


EnvName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
EnvValue = Annotated[str, BeforeValidator(_env_value)]


class Mutant(_Frozen):
    """One seeded regression: the environment that switches it on."""

    name: StrictStr
    env: Annotated[dict[EnvName, EnvValue], Field(min_length=1)]
    description: Annotated[StrictStr, Field(min_length=1)]

    @field_validator("name")
    @classmethod
    def _usable_as_file_name(cls, name: str) -> str:
        if not _NAME.fullmatch(name):
            raise ValueError(f"name {name!r} must match ^{_NAME.pattern}$")
        if name == BASELINE or _AA_NAME.fullmatch(name):
            raise ValueError(f"name {name!r} is reserved")
        return name


class MutantsConfig(_Frozen):
    schema_version: Literal["evalgate.mutants/v1"] = Field(alias="schema")
    suite: Annotated[StrictStr, Field(min_length=1)]
    command: StrictStr
    trials: Annotated[StrictInt, Field(ge=1)]
    max_minutes: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] | None
    extra_ms_per_result: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)] = 0
    aa_runs: Annotated[StrictInt, Field(ge=0)]
    variants: Annotated[list[Mutant], Field(min_length=1)]

    @field_validator("command")
    @classmethod
    def _has_the_placeholders(cls, command: str) -> str:
        try:
            arguments = shlex.split(command)
        except ValueError as exc:
            raise ValueError(f"cannot split the command: {exc}") from exc
        found = {match for argument in arguments for match in _PLACEHOLDER.findall(argument)}
        missing = [name for name in _REQUIRED if name not in found]
        if missing:
            raise ValueError(f"command must contain {', '.join(missing)}")
        unknown = sorted(found - set(_REQUIRED))
        if unknown:
            raise ValueError(f"unknown placeholder {', '.join(unknown)}")
        return command

    @field_validator("variants")
    @classmethod
    def _unique_names(cls, variants: list[Mutant]) -> list[Mutant]:
        names = [v.name for v in variants]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"variant names must be unique, repeated: {', '.join(repeated)}")
        return variants


def command_arguments(command: str, *, trials: int, variant: str, out: Path) -> list[str]:
    """The command split into arguments, then with the placeholders filled inside each one."""
    values = {"{trials}": str(trials), "{variant}": variant, "{out}": str(out)}
    # One pass: a path that contains "{variant}" isn't filled in a second time.
    return [
        _PLACEHOLDER.sub(lambda match: values[match.group()], argument)
        for argument in shlex.split(command)
    ]


def load_mutants(path: Path) -> MutantsConfig:
    """Read, parse and validate a mutants file; MutantsError names the file and the field."""
    return load_yaml_model(path, MutantsConfig, what="mutants", error=MutantsError)
