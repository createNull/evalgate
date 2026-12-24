"""Judge one reply draft with a second model: the prompt, the reply format and the request.

The judge grades the draft against the reply rules. It doesn't check the ticket's labels.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ticket_triage.client import ChatResult, OllamaClient
from ticket_triage.triage import escape_block_text, parse_reply, prompt_file, request_schema

JUDGE_MODEL = "ministral-3:14b-instruct-2512-q4_K_M"
JUDGE_PROMPT_VERSION = "judge.v1"
# ADR-0002 section 4.
JUDGE_OPTIONS = {"temperature": 0, "num_ctx": 8192, "num_batch": 512, "num_predict": 512}


class JudgeOutput(BaseModel):
    """The verdict on one draft. The reason comes first, so the model explains, then decides."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    reason: Annotated[str, Field(min_length=1)]
    label: Literal["good", "acceptable", "bad"]


JUDGE_SCHEMA = request_schema(JudgeOutput)


@dataclass(frozen=True)
class JudgeResult:
    """The model's reply, and either its parsed output or why it can't be used."""

    reply: ChatResult
    output: JudgeOutput | None
    problem: str | None


def judge_system_prompt() -> str:
    return prompt_file(f"{JUDGE_PROMPT_VERSION}.md")


def judge_user_template() -> str:
    return prompt_file(f"{JUDGE_PROMPT_VERSION}.user.md")


def judge_user_prompt(ticket_text: str, reply_draft: str) -> str:
    """The ticket and the draft, each inside its own block and unable to leave it."""
    return judge_user_template().format(
        ticket=escape_block_text(ticket_text), draft=escape_block_text(reply_draft)
    )


def judge(client: OllamaClient, ticket_text: str, reply_draft: str) -> JudgeResult:
    """Ask the judge about one draft. A bad answer is reported, not raised.

    Raises `RequestError` or `CallLimitError` from the client.
    """
    reply = client.chat(
        model=JUDGE_MODEL,
        messages=[
            {"role": "system", "content": judge_system_prompt()},
            {"role": "user", "content": judge_user_prompt(ticket_text, reply_draft)},
        ],
        schema=JUDGE_SCHEMA,
        options=JUDGE_OPTIONS,
    )
    return JudgeResult(reply, *parse_reply(reply, JudgeOutput))
