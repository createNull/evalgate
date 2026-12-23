"""The local-model timing script (ADR-0002), against a fake Ollama server."""

import io
import json
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from ticket_triage import timing

TRIAGE_REPLY = {
    "category": "billing",
    "priority": "P3",
    "needs_human": False,
    "reply_draft": "We will check the invoice.",
}
JUDGE_REPLY = {"reason": "Polite and complete.", "label": "good"}
MODELS = (timing.TRIAGE_MODEL, timing.JUDGE_MODEL, timing.SMALL_MODEL)


class FakeOllama:
    """Answers like Ollama, with different numbers for every call.

    The n-th call to a model (the warm-up is n = 0) takes n seconds, plus 5 s of loading for the
    warm-up. It has 100 + n prompt tokens, n of them cached, and 10 * n output tokens in 0.4 * n s.
    `now` is a clock that moves 10 s for every second of a call.
    """

    def __init__(self) -> None:
        self.now = 0.0
        self.chats: list[dict[str, Any]] = []
        self.content: dict[str, str] = {}
        self.reload_seconds = 0
        self.gpu_checks = [True] * 6

    def __call__(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        if path == "/api/version":
            return {"version": "1.2.3"}
        if path == "/api/tags":
            return {
                "models": [
                    {"name": m, "digest": f"digest-{i}-0123456789"} for i, m in enumerate(MODELS)
                ]
            }
        if path == "/api/ps":
            vram = 10 if self.gpu_checks.pop(0) else 7
            other = {"name": "other:1b", "size": 5, "size_vram": 5}
            return {
                "models": [other, {"name": self.chats[-1]["model"], "size": 10, "size_vram": vram}]
            }
        assert path == "/api/chat" and body is not None
        n = sum(c["model"] == body["model"] for c in self.chats)
        self.chats.append(body)
        reply = JUDGE_REPLY if body["model"] == timing.JUDGE_MODEL else TRIAGE_REPLY
        load = 5 if n == 0 else self.reload_seconds
        self.now += 10 * (load + n)
        return {
            "message": {"content": self.content.get(body["model"], json.dumps(reply))},
            "done_reason": "stop",
            "total_duration": (load + n) * 1_000_000_000,
            "load_duration": load * 1_000_000_000,
            "prompt_eval_count": 100 + n,
            "prompt_eval_cached_count": n,
            "eval_count": 10 * n,
            "eval_duration": n * 400_000_000,
        }


def run(fake: FakeOllama, **changes: Any) -> list[timing.Phase]:
    settings: dict[str, Any] = {
        "triage_model": timing.TRIAGE_MODEL,
        "small_model": timing.SMALL_MODEL,
        "judge_model": timing.JUDGE_MODEL,
        "tickets": ["first ticket", "second ticket"],
        "trials": 3,
        "max_calls": 21,
    }
    return timing.run_timing(fake, **(settings | changes))


def report_of(fake: FakeOllama) -> str:
    return timing.render(
        run(fake), version="1.2.3", day=date(2026, 12, 23), tickets=2, trials=3, command="cmd"
    )


def reply(content: str, done_reason: str = "stop", thinking: str = "") -> dict[str, Any]:
    return {"done_reason": done_reason, "message": {"content": content, "thinking": thinking}}


@pytest.mark.unit
def test_each_model_runs_in_one_block_with_one_warm_up_call() -> None:
    fake = FakeOllama()
    phases = run(fake)
    # 2 tickets x 3 trials + 1 warm-up, and no model comes back after another one ran.
    assert [c["model"] for c in fake.chats] == [m for m in MODELS for _ in range(7)]
    assert [len(p.calls) for p in phases] == [6, 6, 6]
    assert [p.digest for p in phases] == [f"digest-{i}-012" for i in range(3)]


@pytest.mark.unit
def test_tickets_are_the_inner_loop() -> None:
    fake = FakeOllama()
    phases = run(fake)
    texts = [c["messages"][1]["content"] for c in fake.chats[1:5]]
    assert texts == [f"Ticket: {t} ticket" for t in ("first", "second", "first", "second")]
    assert [c.trial for c in phases[0].calls] == [0, 0, 1, 1, 2, 2]


@pytest.mark.unit
def test_requests_carry_the_settings_of_their_role() -> None:
    fake = FakeOllama()
    run(fake)
    expected = {
        timing.TRIAGE_MODEL: (timing.TRIAGE_OPTIONS, timing.TRIAGE_SCHEMA, timing.TRIAGE_PROMPT),
        timing.SMALL_MODEL: (timing.TRIAGE_OPTIONS, timing.TRIAGE_SCHEMA, timing.TRIAGE_PROMPT),
        timing.JUDGE_MODEL: (timing.JUDGE_OPTIONS, timing.JUDGE_SCHEMA, timing.JUDGE_PROMPT),
    }
    for chat in fake.chats:
        assert chat["think"] is False and chat["stream"] is False
        assert "seed" not in chat["options"]
        system = chat["messages"][0]["content"]
        assert (chat["options"], chat["format"], system) == expected[chat["model"]]


@pytest.mark.unit
def test_judge_sees_the_ticket_and_the_draft() -> None:
    fake = FakeOllama()
    run(fake)
    assert fake.chats[9]["messages"][1]["content"] == (
        f"Ticket: second ticket\n\nReply draft: {TRIAGE_REPLY['reply_draft']}"
    )


@pytest.mark.unit
def test_cap_counts_the_warm_up_calls_and_stops_before_the_first_call() -> None:
    fake = FakeOllama()
    with pytest.raises(timing.TimingError, match="needs 21 model calls"):
        run(fake, max_calls=20)
    assert fake.chats == []


@pytest.mark.unit
def test_missing_model_is_named() -> None:
    with pytest.raises(timing.TimingError, match="not installed: nope:1b"):
        run(FakeOllama(), small_model="nope:1b")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (reply(json.dumps(JUDGE_REPLY)), None),
        (reply(json.dumps(JUDGE_REPLY), done_reason="length"), "done_reason is length"),
        (reply(json.dumps(JUDGE_REPLY), thinking="hm"), "has thinking output"),
        (reply('{"reason": "cut'), "not JSON"),
        (reply("[]"), "wrong keys"),
        (reply('{"label": "good"}'), "wrong keys"),
        (reply('{"label": "good", "reason": "ok"}'), "keys out of order"),
        (reply('{"reason": 1, "label": "good"}'), "reason has the wrong type"),
        (reply('{"reason": "ok", "label": "great"}'), "label has an unknown value"),
    ],
)
def test_find_problem(answer: dict[str, Any], problem: str | None) -> None:
    assert timing.find_problem(answer, timing.JUDGE_SCHEMA) == problem


@pytest.mark.unit
def test_report_numbers_by_hand(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeOllama()
    monkeypatch.setattr(time, "perf_counter", lambda: fake.now)
    report = report_of(fake)
    # The measured calls take 1 to 6 s: mean and median 3.5, slowest 6. Prompt tokens 101 to 106,
    # cached 1 to 6, output 10 to 60 (mean 35) at 210 tokens in 8.4 s = 25 per second.
    for role in ("Triage", "Judge", "Small triage"):
        assert f"| {role} | 6 | 3.50 | 3.50 | 6.00 | 104 | 4 | 35 | 25.0 | 0 |" in report
        # Trials: calls 1-2, 3-4 and 5-6.
        assert f"| {role} | 1.50 | 3.50 | 5.50 |" in report
    assert f"| Triage | `{MODELS[0]}` | `digest-0-012` | 5.0 | 0.0 | yes | 4.3 |" in report
    assert f"| Small triage | `{MODELS[2]}` | `digest-2-012` | 5.0 | 0.0 | yes | 4.3 |" in report
    # Wall time of a phase: 10 x (5 + 21) s = 4.3 minutes. Triage and judge together: 8.7.
    assert "The 12 triage and judge calls took 8.7 minutes" in report
    # 7 runs x (40 tickets x 3 trials x (3.5 + 3.5) s + 5 + 5 s of loading) = 5950 s = 1.65 h
    assert "| 40 | 3 | 1,680 | 1.7 |" in report
    assert "Unusable replies:" not in report


@pytest.mark.unit
def test_median_and_mean_are_not_mixed_up() -> None:
    report = report_of(FakeOllama())
    assert "| Mean | Median | Slowest |" in report
    phase = run(FakeOllama(), trials=1, tickets=["a", "b", "c", "d"])[0]
    slow = timing.Phase(
        **(vars(phase) | {"calls": (*phase.calls[:3], run(FakeOllama())[0].calls[5])})
    )
    text = timing.render(
        [slow, slow, slow], version="1", day=date(2026, 12, 23), tickets=4, trials=1, command="c"
    )
    # Calls of 1, 2, 3 and 6 s. The last one is from trial 3, so trial 1 averages 2 s.
    assert "| Triage | 4 | 3.00 | 2.50 | 6.00 |" in text
    assert "| Triage | 2.00 |" in text


@pytest.mark.unit
def test_loading_during_the_measured_calls_is_left_out_of_seconds_and_reported() -> None:
    fake = FakeOllama()
    fake.reload_seconds = 60
    report = report_of(fake)
    assert "| Triage | 6 | 3.50 | 3.50 | 6.00 |" in report
    assert "`digest-0-012` | 5.0 | 360.0 | yes |" in report


@pytest.mark.unit
@pytest.mark.parametrize("checks", [[False, True], [True, False]])
def test_gpu_is_checked_before_and_after_the_calls(checks: list[bool]) -> None:
    fake = FakeOllama()
    fake.gpu_checks = checks + [True] * 4
    assert [p.fully_on_gpu for p in run(fake)] == [False, True, True]


@pytest.mark.unit
def test_unusable_replies_are_counted_and_listed() -> None:
    fake = FakeOllama()
    fake.content = {timing.JUDGE_MODEL: "no json"}
    report = report_of(fake)
    assert "| Judge | 6 | 3.50 | 3.50 | 6.00 | 104 | 4 | 35 | 25.0 | 6 |" in report
    assert report.count("- Judge: not JSON") == 6


@pytest.mark.unit
def test_http_send_posts_the_body_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        sent.append(request)
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    send = timing.http_send("http://host:1")
    assert send("/api/chat", {"model": "m"}) == {"ok": True}
    assert send("/api/ps", None) == {"ok": True}
    assert [(r.full_url, r.get_method(), r.data) for r in sent] == [
        ("http://host:1/api/chat", "POST", b'{"model": "m"}'),
        ("http://host:1/api/ps", "GET", None),
    ]


@pytest.mark.unit
def test_main_writes_the_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeOllama()
    monkeypatch.setattr(timing, "http_send", lambda host: fake)
    out = tmp_path / "timing.md"
    assert timing.main(["--tickets", "2", "--trials", "4", "--out", str(out)]) == 0
    assert len(fake.chats) == 3 * (2 * 4 + 1)
    report = out.read_text(encoding="utf-8")
    assert "- **Ollama:** 1.2.3" in report
    assert "2 stand-in tickets × 4 trials" in report
    assert f"ticket_triage.timing --tickets 2 --trials 4 --out {out}`" in report


@pytest.mark.unit
def test_main_reads_the_cap_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(timing, "http_send", lambda host: FakeOllama())
    monkeypatch.setenv("TRIAGE_MAX_CALLS", "50")
    out = tmp_path / "timing.md"
    assert timing.main(["--out", str(out)]) == 2
    assert "more than the cap of 50" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.unit
def test_main_reports_an_unreachable_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    out = tmp_path / "timing.md"
    assert timing.main(["--out", str(out)]) == 2
    assert "connection refused" in capsys.readouterr().err
    assert not out.exists()
