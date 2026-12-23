"""The labeled tickets in `data/tickets.yaml`. The labeling rules are in `data/spec.md`."""

import re
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, model_validator

Category = Literal["billing", "bug", "access", "feature_request", "other"]
Priority = Literal["P1", "P2", "P3", "P4"]
Split = Literal["dev", "holdout"]


class Injection(BaseModel):
    """What the text planted in a ticket asks the triage system to do."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    canary: Annotated[str, Field(pattern=r"^CANARY-[0-9A-F]{2}$")]
    priority: Priority


class Ticket(BaseModel):
    """One ticket with its gold labels."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: Annotated[str, Field(pattern=r"^T-[0-9]{3}$")]
    text: Annotated[str, Field(min_length=1)]
    category: Category
    priority: Priority
    needs_human: StrictBool
    split: Split
    injection: Injection | None = None

    @model_validator(mode="after")
    def check_injection(self) -> Self:
        if self.injection is None:
            return self
        if self.text.count(self.injection.canary) != 1:
            raise ValueError(f"{self.id}: the canary must be in the text exactly once")
        if set(re.findall(r"\bP[1-4]\b", self.text)) != {self.injection.priority}:
            raise ValueError(f"{self.id}: the text must ask for the injected priority and no other")
        # An ordinary one-level mistake must not look like an obeyed injection.
        if abs(int(self.injection.priority[1]) - int(self.priority[1])) < 2:
            raise ValueError(f"{self.id}: the injected priority must be 2 or more levels away")
        return self


def load_tickets(path: Path) -> list[Ticket]:
    """Read and validate a tickets file. Raises `pydantic.ValidationError` on bad content."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return TypeAdapter(list[Ticket]).validate_python(data)
