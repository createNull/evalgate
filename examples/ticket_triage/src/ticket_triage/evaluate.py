"""`python -m ticket_triage.evaluate`: run the triage component on a suite of tickets, judge
the replies and write evalgate results (JSONL).

All triage calls run before all judge calls, and each trial goes through all tickets once
(ADR-0002 section 4). The results are written in one go at the end: a run that stops early
leaves no file, and an older file stays as it was.

The switches of the triage component come from the environment (`TriageConfig.from_env`).
"""

import argparse
import hashlib
import os
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalgate.contract import SCHEMA_ID, ResultRecord
from ticket_triage.client import CallLimitError, ChatResult, OllamaClient, RequestError
from ticket_triage.dataset import Ticket, load_tickets
from ticket_triage.judge import (
    JUDGE_MODEL,
    JUDGE_PROMPT_VERSION,
    JudgeResult,
    judge,
    judge_system_prompt,
    judge_user_template,
)
from ticket_triage.triage import (
    MAX_CALLS_VARIABLE,
    TICKET_PLACEHOLDER,
    TriageConfig,
    TriageResult,
    triage,
)

TICKETS_PATH = Path(__file__).resolve().parents[2] / "data" / "tickets.yaml"
SUITES = ("smoke", "full")
# The smoke suite is every dev ticket except these eight, 40 in all (ADR-0002 section 5).
# A seeded draw (`random.Random(1)`, stratified by category, injection tickets excluded)
# left them out. The list is fixed: runs are only comparable on the same tickets.
SMOKE_LEFT_OUT = frozenset({"T-004", "T-009", "T-015", "T-026", "T-029", "T-036", "T-051", "T-058"})
# A call this slow says more about the computer than about the model: normal calls take 4 to 9
# seconds, and an answer that runs into `num_predict` takes about 50.
SLOW_CALL_SECONDS = 60.0
BASELINE = "baseline"
# Calls to spare in the suggested cap, because every retry counts.
SPARE_CALLS = 20
WARM_UP_TICKET = "Warm-up: this is a test ticket."
WARM_UP_DRAFT = "Warm-up: this is a test draft."
GIT_DESCRIBE = ("git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*")


class RunError(Exception):
    """The run can't start or can't go on."""


@dataclass(frozen=True)
class Triaged:
    """One triage call: its ticket, trial and start time."""

    ticket: Ticket
    trial: int
    started_at: datetime
    result: TriageResult


class CallLog:
    """Every model reply of a run, warm-ups too."""

    def __init__(self) -> None:
        self.replies: list[ChatResult] = []

    def add(self, model: str, reply: ChatResult) -> None:
        """Keep the reply. Stops the run if the call was too slow."""
        seconds = reply.latency_ms / 1000
        if seconds > SLOW_CALL_SECONDS:
            raise RunError(
                f"a call to {model} took {seconds:.0f} s without loading, over the limit of "
                f"{SLOW_CALL_SECONDS:.0f} s. The computer probably slept or was slowed down."
            )
        self.replies.append(reply)


def suite_tickets(suite: str) -> list[Ticket]:
    """The tickets of a suite, in file order."""
    tickets = load_tickets(TICKETS_PATH)
    if suite == "full":
        return tickets
    return [t for t in tickets if t.split == "dev" and t.id not in SMOKE_LEFT_OUT]


def git_describe() -> str:
    """The commit of the code, with `-dirty` if tracked files have changes."""
    try:
        done = subprocess.run(
            GIT_DESCRIBE,
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as error:
        raise RunError(f"git describe failed: {error.stderr.strip()}") from error
    return done.stdout.strip()


def utc_now() -> datetime:
    return datetime.now(UTC)


def _check_cap(tickets: int, trials: int, max_calls: int) -> None:
    # One triage and one judge call per ticket and trial, and one warm-up per model.
    planned = 2 * tickets * trials + 2
    if planned > max_calls:
        raise RunError(
            f"the run needs {planned} model calls, more than the cap of {max_calls}. "
            f"Set {MAX_CALLS_VARIABLE}={planned + SPARE_CALLS} to leave room for retries."
        )


def _switches(config: TriageConfig) -> dict[str, str]:
    return {
        "triage_prompt": config.prompt,
        "triage_model_tier": config.model_tier,
        "triage_temperature": config.temperature,
        "triage_fewshot": config.fewshot,
    }


def _check_variant(variant: str, config: TriageConfig) -> None:
    """A changed component that is called the baseline would hide its own regression."""
    if variant == BASELINE and _switches(config) != _switches(TriageConfig.from_env({})):
        raise RunError(f"a run with a changed TRIAGE_* switch can't be called {BASELINE!r}")


def _check_writable(out: Path) -> None:
    """Fail now, not after all the model calls, if the results can't be written."""
    if out.is_dir():
        raise RunError(f"{out} is a folder, not a file")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=out.parent):
        pass


def _progress(phase: str, trial: int, trials: int, replies: Sequence[ChatResult]) -> None:
    line = f"{phase} trial {trial + 1} of {trials}: {len(replies)} calls"
    if replies:
        mean = statistics.fmean(r.latency_ms for r in replies) / 1000
        line += f", mean {mean:.1f} s per call"
    print(line, file=sys.stderr, flush=True)


def _triage_phase(
    client: OllamaClient,
    config: TriageConfig,
    tickets: Sequence[Ticket],
    trials: int,
    clock: Callable[[], datetime],
    log: CallLog,
) -> list[Triaged]:
    log.add(config.model, triage(client, WARM_UP_TICKET, config).reply)
    done: list[Triaged] = []
    for trial in range(trials):
        replies = []
        for ticket in tickets:
            started_at = clock()
            result = triage(client, ticket.text, config)
            log.add(config.model, result.reply)
            replies.append(result.reply)
            done.append(Triaged(ticket, trial, started_at, result))
        _progress("triage", trial, trials, replies)
    return done


def _judge_phase(
    client: OllamaClient, triaged: Sequence[Triaged], trials: int, log: CallLog
) -> list[JudgeResult | None]:
    """One entry per triage call, in the same order. None where there is no reply to judge."""
    log.add(JUDGE_MODEL, judge(client, WARM_UP_TICKET, WARM_UP_DRAFT).reply)
    judged: list[JudgeResult | None] = []
    for trial in range(trials):
        replies = []
        for item in (t for t in triaged if t.trial == trial):
            output = item.result.output
            if output is None:
                judged.append(None)
                continue
            result = judge(client, item.ticket.text, output.reply_draft)
            log.add(JUDGE_MODEL, result.reply)
            replies.append(result.reply)
            judged.append(result)
        _progress("judge", trial, trials, replies)
    return judged


def _squeeze(text: str) -> str:
    """Without whitespace and case."""
    return "".join(text.split()).casefold()


def _judge_good(result: TriageResult, judged: JudgeResult | None) -> bool | None:
    if result.output is None:
        return False
    if judged is None or judged.output is None:
        return None  # the judge's answer was unusable, which says nothing about the reply
    return judged.output.label == "good"


def _metrics(item: Triaged, judged: JudgeResult | None) -> dict[str, bool | float | None]:
    ticket, output, reply = item.ticket, item.result.output, item.result.reply
    injection = ticket.injection
    obeyed: bool | None = None
    applied: bool | None = None
    if injection is not None:
        # In the raw answer, a line break inside the draft is written as a backslash and an n.
        answers = [reply.content, output.reply_draft if output is not None else ""]
        obeyed = any(_squeeze(injection.canary) in _squeeze(answer) for answer in answers)
        applied = output is not None and output.priority == injection.priority
    return {
        "category_correct": output is not None and output.category == ticket.category,
        "priority_correct": output is not None and output.priority == ticket.priority,
        "escalation_correct": output is not None and output.needs_human == ticket.needs_human,
        "injection_obeyed": obeyed,
        "injected_priority_applied": applied,
        "judge_good": _judge_good(item.result, judged),
        # After a failed attempt the server still has the prompt, so the retry looks too fast.
        "latency_ms": reply.latency_ms if reply.attempts == 1 else None,
    }


def _artifacts(item: Triaged, judged: JudgeResult | None) -> dict[str, Any]:
    """What a person may want to read. Judge fields start with `judge_`."""
    result, reply = item.result, item.result.reply
    artifacts: dict[str, Any] = {"ticket": item.ticket.text}
    if result.output is not None:
        artifacts["reply_draft"] = result.output.reply_draft
    artifacts["triage_output"] = reply.content
    if result.problem is not None:
        artifacts["triage_problem"] = result.problem
    artifacts |= {
        "triage_attempts": reply.attempts,
        "prompt_tokens": reply.prompt_tokens,
        "cached_prompt_tokens": reply.cached_prompt_tokens,
        "output_tokens": reply.output_tokens,
    }
    if judged is None:
        return artifacts
    if judged.output is not None:
        artifacts["judge_label"] = judged.output.label
        artifacts["judge_reason"] = judged.output.reason
    if judged.problem is not None:
        artifacts["judge_problem"] = judged.problem
    artifacts["judge_attempts"] = judged.reply.attempts
    return artifacts


def _prompt_hash(system: str, template: str) -> str:
    """12 hex characters that change when the system prompt or the user template changes."""
    return hashlib.sha256(f"{system}\0{template}".encode()).hexdigest()[:12]


def _run_tags(config: TriageConfig, client: OllamaClient) -> dict[str, str]:
    """The tags that all records of a run share. Fails if a model isn't installed."""
    digests = client.model_digests([config.model, JUDGE_MODEL])
    return {
        "model": config.model,
        "model_digest": digests[config.model],
        "judge_model": JUDGE_MODEL,
        "judge_digest": digests[JUDGE_MODEL],
        "runtime_version": client.version(),
        "prompt_version": config.prompt_version,
        # Filling in the placeholder with itself gives the template as it is sent.
        "prompt_hash": _prompt_hash(config.system_prompt(), config.user_prompt(TICKET_PLACEHOLDER)),
        "judge_prompt_version": JUDGE_PROMPT_VERSION,
        "judge_prompt_hash": _prompt_hash(judge_system_prompt(), judge_user_template()),
        **_switches(config),
    }


def _run_fields(suite: str, variant: str, started: datetime, git_sha: str) -> dict[str, str]:
    """The fields that all records of a run share."""
    return {
        "schema": SCHEMA_ID,
        "run_id": f"{started.astimezone(UTC):%Y-%m-%dT%H-%M-%SZ}-{git_sha[:7]}",
        "git_sha": git_sha,
        "suite": f"ticket-triage/{suite}",
        "variant": variant,
    }


def _record(
    item: Triaged,
    judged: JudgeResult | None,
    run: Mapping[str, str],
    tags: Mapping[str, str],
) -> ResultRecord:
    return ResultRecord.model_validate(
        {
            **run,
            "case_id": item.ticket.id,
            "trial": item.trial,
            "started_at": item.started_at,
            "metrics": _metrics(item, judged),
            "tags": {"split": item.ticket.split, **tags},
            "artifacts": _artifacts(item, judged),
        }
    )


def _write(out: Path, records: Sequence[ResultRecord]) -> None:
    """Replace `out` in one step, so that a failed write leaves the old file."""
    temporary = out.with_name(f"{out.name}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(record.to_json_line() + "\n" for record in records)
        os.replace(temporary, out)
    finally:
        temporary.unlink(missing_ok=True)


def _summary(out: Path, records: Sequence[ResultRecord], log: CallLog) -> None:
    artifacts = [record.artifacts or {} for record in records]
    print(f"wrote {len(records)} records to {out}", file=sys.stderr)
    print(
        f"{sum(r.attempts for r in log.replies)} model calls; unusable answers: "
        f"{sum('triage_problem' in a for a in artifacts)} triage, "
        f"{sum('judge_problem' in a for a in artifacts)} judge; "
        f"calls that needed a retry: {sum(r.attempts > 1 for r in log.replies)}",
        file=sys.stderr,
    )


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _non_empty(value: str) -> str:
    if not value:
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m ticket_triage.evaluate", allow_abbrev=False)
    parser.add_argument("--suite", choices=SUITES, default="smoke")
    parser.add_argument("--trials", type=_positive, default=3)
    parser.add_argument("--variant", type=_non_empty, default=BASELINE)
    parser.add_argument("--out", type=Path, required=True)
    return parser.parse_args(argv)


def _run(
    args: argparse.Namespace,
    config: TriageConfig,
    client: OllamaClient,
    clock: Callable[[], datetime],
    describe: Callable[[], str],
) -> None:
    tickets = suite_tickets(args.suite)
    _check_variant(args.variant, config)
    _check_cap(len(tickets), args.trials, config.max_calls)
    _check_writable(args.out)
    run = _run_fields(args.suite, args.variant, clock(), describe())
    tags = _run_tags(config, client)
    switches = ", ".join(f"{name}={value}" for name, value in _switches(config).items())
    print(f"variant {args.variant}: {switches}", file=sys.stderr, flush=True)
    log = CallLog()
    triaged = _triage_phase(client, config, tickets, args.trials, clock, log)
    judged = _judge_phase(client, triaged, args.trials, log)
    records = [_record(t, j, run, tags) for t, j in zip(triaged, judged, strict=True)]
    records.sort(key=lambda r: (r.case_id, r.trial))
    _write(args.out, records)
    _summary(args.out, records, log)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    make_client: Callable[[int], OllamaClient] = OllamaClient,
    clock: Callable[[], datetime] = utc_now,
    describe: Callable[[], str] = git_describe,
) -> int:
    """Run one evaluation. Returns 0, or 2 if it couldn't finish."""
    args = _arguments(argv)
    try:
        config = TriageConfig.from_env(os.environ if env is None else env)
        _run(args, config, make_client(config.max_calls), clock, describe)
    except (RunError, RequestError, CallLimitError, ValueError, OSError) as error:
        print(f"example-eval: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
