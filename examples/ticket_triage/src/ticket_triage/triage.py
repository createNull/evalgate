"""Triage one support ticket: the prompt, the reply format and the mutation switches.

The switches come from the environment. Each one makes the target worse in one way, so that
the mutation study can check whether the gate notices.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ticket_triage.client import ChatResult, OllamaClient
from ticket_triage.dataset import Category, Priority

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
EXAMPLES_HEADING = "\n## Examples\n"
TICKET_PLACEHOLDER = "{ticket}"

# The first value of each switch is the default.
SWITCHES = {
    "TRIAGE_PROMPT": ("weak", "v1"),
    "TRIAGE_MODEL_TIER": ("standard", "small"),
    "TRIAGE_TEMPERATURE": ("normal", "high"),
    "TRIAGE_FEWSHOT": ("on", "off"),
}
MAX_CALLS_VARIABLE = "TRIAGE_MAX_CALLS"
DEFAULT_MAX_CALLS = 300  # a smoke run needs 242

MODELS = {"standard": "qwen3.5:9b-q4_K_M", "small": "qwen3.5:2b-q4_K_M"}
# "high" has to be clearly above 0.7. llama.cpp applies top_p before temperature by default
# (tools/server/README.md, `--samplers`), so with top_p 0.8 a label can only change when the
# model is less than 80% sure of it. This mutant may therefore survive.
TEMPERATURES = {"normal": 0.7, "high": 1.5}
# ADR-0002 section 4, the same for both model sizes. Without num_batch, Ollama picks a value by
# the free memory, and latency_ms changes with it.
FIXED_OPTIONS: Mapping[str, float] = {
    "top_p": 0.8,
    "top_k": 20,
    "presence_penalty": 1.5,
    "num_ctx": 8192,
    "num_batch": 512,
    "num_predict": 1024,
}


class TriageOutput(BaseModel):
    """The labels and the reply draft for one ticket."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    category: Category
    priority: Priority
    needs_human: bool
    reply_draft: Annotated[str, Field(min_length=1)]


def request_schema(output: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema of `output`, without titles and descriptions."""
    schema = output.model_json_schema()
    for part in (schema, *schema["properties"].values()):
        part.pop("title", None)
        part.pop("description", None)
    return schema


TRIAGE_SCHEMA = request_schema(TriageOutput)


@cache
def prompt_file(name: str) -> str:
    """A prompt file. Read once, so that an edit during a run can't mix two prompts."""
    return (PROMPTS_DIR / name).read_text(encoding="utf-8").strip()


def escape_block_text(text: str) -> str:
    """Untrusted text for a prompt block. Without a `<`, it can't close or open the block."""
    return text.replace("<", "&lt;")


def _switch(env: Mapping[str, str], name: str) -> str:
    allowed = SWITCHES[name]
    value = env.get(name, allowed[0])
    if value not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)}, not {value!r}")
    return value


def _max_calls(env: Mapping[str, str]) -> int:
    value = env.get(MAX_CALLS_VARIABLE, str(DEFAULT_MAX_CALLS))
    if not re.fullmatch(r"[1-9][0-9]*", value):
        raise ValueError(f"{MAX_CALLS_VARIABLE} must be a positive integer, not {value!r}")
    return int(value)


@dataclass(frozen=True)
class TriageConfig:
    """The variant of the triage component. Build it with `from_env`."""

    prompt: str
    model_tier: str
    temperature: str
    fewshot: str
    max_calls: int

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """Read the switches. A misspelled one would compare the baseline with itself."""
        known = {*SWITCHES, MAX_CALLS_VARIABLE}
        unknown = sorted(name for name in env if name.startswith("TRIAGE_") and name not in known)
        if unknown:
            raise ValueError(f"unknown variables: {', '.join(unknown)}")
        return cls(
            prompt=_switch(env, "TRIAGE_PROMPT"),
            model_tier=_switch(env, "TRIAGE_MODEL_TIER"),
            temperature=_switch(env, "TRIAGE_TEMPERATURE"),
            fewshot=_switch(env, "TRIAGE_FEWSHOT"),
            max_calls=_max_calls(env),
        )

    @property
    def model(self) -> str:
        return MODELS[self.model_tier]

    @property
    def options(self) -> dict[str, float]:
        return {"temperature": TEMPERATURES[self.temperature], **FIXED_OPTIONS}

    @property
    def prompt_version(self) -> str:
        # The weak prompt has no examples, so turning them off changes nothing.
        suffix = "-no-examples" if self.prompt == "v1" and self.fewshot == "off" else ""
        return f"triage.{self.prompt}{suffix}"

    def system_prompt(self) -> str:
        """The prompt file, cut at the examples heading when few-shot is off."""
        text = prompt_file(f"triage.{self.prompt}.md")
        if self.fewshot == "off":
            text = text.partition(EXAMPLES_HEADING)[0]
        return text.strip()

    def user_prompt(self, ticket_text: str) -> str:
        """The ticket inside its block, escaped so that it can't leave it."""
        template = prompt_file(f"triage.{self.prompt}.user.md")
        return template.replace(TICKET_PLACEHOLDER, escape_block_text(ticket_text))


@dataclass(frozen=True)
class TriageResult:
    """The model's reply, and either its parsed output or why it can't be used."""

    reply: ChatResult
    output: TriageOutput | None
    problem: str | None


def _describe(error: ValidationError) -> str:
    details = error.errors()
    if details[0]["type"] == "json_invalid":
        return "not JSON"
    return "; ".join(f"{'.'.join(map(str, d['loc'])) or 'reply'}: {d['msg']}" for d in details)


def parse_reply[OutputT: BaseModel](
    reply: ChatResult, output: type[OutputT]
) -> tuple[OutputT | None, str | None]:
    """The reply as `output`, or why it can't be used."""
    if reply.done_reason != "stop":
        return None, f"done_reason is {reply.done_reason!r}"
    try:
        return output.model_validate_json(reply.content), None
    except ValidationError as error:
        return None, _describe(error)


def triage(client: OllamaClient, ticket_text: str, config: TriageConfig) -> TriageResult:
    """Ask the model about one ticket. A bad answer is reported, not raised.

    Raises `RequestError` or `CallLimitError` from the client.
    """
    reply = client.chat(
        model=config.model,
        messages=[
            {"role": "system", "content": config.system_prompt()},
            {"role": "user", "content": config.user_prompt(ticket_text)},
        ],
        schema=TRIAGE_SCHEMA,
        options=config.options,
    )
    return TriageResult(reply, *parse_reply(reply, TriageOutput))
