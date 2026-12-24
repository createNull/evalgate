"""The labeling loop: shows a sample of replies and records one human label for each."""

import textwrap
import unicodedata
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Final

from evalgate.contract import ResultRecord
from evalgate.judge.labels import HumanLabel, Label

WIDTH: Final = 100
INDENT: Final = "  "
PROMPT: Final = "g = good, a = acceptable, b = bad, u = back, ? = guide, q = quit: "
LAST_PROMPT: Final = "That was the last one. u = back, Enter = finish: "
_LABELS: Final[dict[str, HumanLabel]] = {
    "g": "good",
    "good": "good",
    "a": "acceptable",
    "acceptable": "acceptable",
    "b": "bad",
    "bad": "bad",
}


def _clean(text: str) -> str:
    """Keep the text readable, and keep escape sequences from reaching the terminal."""
    text = text.replace("\r\n", "\n")
    return "".join(
        "\ufffd" if unicodedata.category(c) in ("Cc", "Cs") and c not in "\n\t" else c for c in text
    )


def _wrap(text: str) -> str:
    lines: list[str] = []
    for paragraph in _clean(text).strip("\n").split("\n"):
        wrapped = textwrap.wrap(
            paragraph, width=WIDTH, initial_indent=INDENT, subsequent_indent=INDENT
        )
        lines.extend(wrapped or [""])
    return "\n".join(lines)


def _guide_text(guide: str) -> str:
    return _clean(guide).rstrip("\n") + "\n"


def label_sample(
    sample: Sequence[ResultRecord],
    labels: list[Label],
    *,
    show: Sequence[str],
    guide: str | None,
    ask: Callable[[str], str],
    write: Callable[[str], None],
    save: Callable[[list[Label], list[Label]], None],
    now: Callable[[], datetime],
) -> bool:
    """Label the records that have no label yet.

    `labels` are those of the first records of the sample. It is changed in place, each time
    after `save(new, old)` has worked, so it always holds what was saved.
    Returns True when every record is labeled, False when the labeler quit.
    """

    def change(new: list[Label]) -> None:
        save(new, labels)
        labels[:] = new

    if guide is not None:
        write(_guide_text(guide))
    if labels:
        write(f"{len(labels)} of {len(sample)} already labeled.\n")

    shown = -1  # the position on the screen
    while True:
        position = len(labels)
        finished = position == len(sample)
        if not finished and shown != position:
            record = sample[position]
            write(f"\n--- {position + 1} of {len(sample)} ---\n")
            for name in show:
                write(f"{name}:\n{_wrap(str((record.artifacts or {})[name]))}\n\n")
        shown = position

        answer = ask(LAST_PROMPT if finished else PROMPT).strip().lower()
        if answer == "u" and labels:
            change(labels[:-1])
        elif answer == "u":
            write("There is nothing to go back to: this is the first record.\n")
        elif answer == "?":
            write("There is no guide.\n" if guide is None else _guide_text(guide))
        elif finished and answer in ("", "q"):
            return True
        elif answer == "q":
            return False
        elif not finished and answer in _LABELS:
            label = Label(
                case_id=record.case_id,
                run_id=record.run_id,
                trial=record.trial,
                human_label=_LABELS[answer],
                labeled_at=now(),
            )
            change([*labels, label])
