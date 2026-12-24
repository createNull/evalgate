"""The Ollama client, with a fake in place of HTTP."""

import http.client
import json
import socket
import threading
import time
import urllib.error
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from ticket_triage.client import (
    CallLimitError,
    HttpReply,
    OllamaClient,
    RequestError,
    urllib_exchange,
    urllib_fetch,
)

pytestmark = pytest.mark.unit

RESPONSE: dict[str, Any] = {
    "message": {"role": "assistant", "content": "hello"},
    "done_reason": "stop",
    "total_duration": 5_250_000_000,
    "load_duration": 3_000_000_000,
    "prompt_eval_count": 900,
    "prompt_eval_cached_count": 700,
    "prompt_eval_duration": 111,
    "eval_count": 80,
    "eval_duration": 222,
}


def ok(**changes: Any) -> HttpReply:
    return HttpReply(200, json.dumps(RESPONSE | changes).encode())


class FakeExchange:
    """Answers with the queued replies and errors in order. The last one repeats."""

    def __init__(self, *outcomes: HttpReply | Exception) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[tuple[str, bytes, float]] = []

    def __call__(self, url: str, body: bytes, timeout: float) -> HttpReply:
        self.requests.append((url, body, timeout))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def chat(client: OllamaClient) -> Any:
    return client.chat(
        model="some-model",
        messages=[{"role": "user", "content": "hi"}],
        schema={"type": "object"},
        options={"temperature": 0},
    )


def make_client(exchange: FakeExchange, pauses: list[float], max_calls: int = 10) -> OllamaClient:
    return OllamaClient(max_calls, exchange=exchange, pause=pauses.append)


def test_request_carries_the_arguments_and_no_seed() -> None:
    exchange = FakeExchange(ok())

    chat(make_client(exchange, []))

    [(url, body, timeout)] = exchange.requests
    assert url == "http://localhost:11434/api/chat"
    assert timeout == 180
    assert json.loads(body) == {
        "model": "some-model",
        "messages": [{"role": "user", "content": "hi"}],
        "format": {"type": "object"},
        "options": {"temperature": 0},
        "stream": False,
        "think": False,
    }


def test_host_and_timeout_can_be_set() -> None:
    exchange = FakeExchange(ok())

    chat(OllamaClient(1, host="http://127.0.0.1:9", timeout=7, exchange=exchange))

    assert [(url, timeout) for url, _, timeout in exchange.requests] == [
        ("http://127.0.0.1:9/api/chat", 7)
    ]


def test_result_has_usage_and_latency_without_loading() -> None:
    result = chat(make_client(FakeExchange(ok()), []))

    assert result.content == "hello"
    assert result.done_reason == "stop"
    assert result.latency_ms == 2250
    assert result.load_ms == 3000
    assert result.prompt_tokens == 900
    assert result.cached_prompt_tokens == 700
    assert result.output_tokens == 80
    assert result.attempts == 1


def test_fields_that_ollama_leaves_out_are_zero_or_empty() -> None:
    body = json.dumps({"message": {"content": ""}, "total_duration": 1_000_000}).encode()

    result = chat(make_client(FakeExchange(HttpReply(200, body)), []))

    assert (result.done_reason, result.latency_ms, result.load_ms) == ("", 1, 0)
    assert (result.prompt_tokens, result.cached_prompt_tokens, result.output_tokens) == (0, 0, 0)


@pytest.mark.parametrize("body", [b"<html>", b"{}", b'{"message": {"content": "x"}}'])
def test_unexpected_response_fails_without_a_retry(body: bytes) -> None:
    exchange = FakeExchange(HttpReply(200, body))

    with pytest.raises(RequestError, match="unexpected response"):
        chat(make_client(exchange, []))

    assert len(exchange.requests) == 1


@pytest.mark.parametrize(
    "failure",
    [
        HttpReply(429, b'{"error": "busy"}'),
        HttpReply(500, b'{"error": "busy"}'),
        HttpReply(502, b'{"error": "busy"}'),
        HttpReply(503, b'{"error": "busy"}'),
        TimeoutError(),
        urllib.error.URLError(TimeoutError()),
        ConnectionResetError(),
        http.client.RemoteDisconnected("closed"),
        http.client.IncompleteRead(b""),
        urllib.error.URLError(BrokenPipeError()),
    ],
    ids=repr,
)
def test_temporary_failure_is_retried(failure: HttpReply | Exception) -> None:
    exchange = FakeExchange(failure, failure, ok())
    pauses: list[float] = []

    result = chat(make_client(exchange, pauses))

    assert result.content == "hello"
    assert result.attempts == 3
    assert len(exchange.requests) == 3
    assert pauses == [1.0, 2.0]


def test_gives_up_after_three_attempts() -> None:
    exchange = FakeExchange(HttpReply(503, b'{"error": "queue full"}'))
    pauses: list[float] = []

    with pytest.raises(RequestError, match="HTTP 503: queue full"):
        chat(make_client(exchange, pauses))

    assert len(exchange.requests) == 3
    assert pauses == [1.0, 2.0]


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (HttpReply(400, b'{"error": "bad format"}'), "HTTP 400: bad format"),
        (HttpReply(404, b'{"error": "model not found"}'), "HTTP 404: model not found"),
        (HttpReply(501, b"plain text"), "HTTP 501: plain text"),
        (HttpReply(403, b"[1]"), r"HTTP 403: \[1\]"),
        (
            urllib.error.URLError(ConnectionRefusedError()),
            "Ollama isn't running at http://localhost:11434",
        ),
        (urllib.error.URLError(socket.gaierror("unknown host")), "unknown host"),
        (urllib.error.URLError("no handler"), "no handler"),
        (http.client.BadStatusLine("junk"), "junk"),
    ],
    ids=["400", "404", "501", "403", "refused", "unknown-host", "url-error", "bad-status"],
)
def test_other_failures_are_not_retried(failure: HttpReply | Exception, message: str) -> None:
    exchange = FakeExchange(failure)
    pauses: list[float] = []

    with pytest.raises(RequestError, match=message):
        chat(make_client(exchange, pauses))

    assert len(exchange.requests) == 1
    assert pauses == []


@pytest.mark.parametrize(
    "changes",
    [{"done_reason": "length"}, {"message": {"content": "not json"}}],
    ids=["cut-off", "not-json"],
)
def test_unusable_answer_is_returned_not_retried(changes: dict[str, Any]) -> None:
    exchange = FakeExchange(ok(**changes))

    chat(make_client(exchange, []))

    assert len(exchange.requests) == 1


def test_call_after_the_cap_is_not_sent() -> None:
    exchange = FakeExchange(ok())
    client = make_client(exchange, [], max_calls=2)
    chat(client)
    chat(client)

    with pytest.raises(CallLimitError, match="cap of 2"):
        chat(client)

    assert len(exchange.requests) == 2


def test_retries_count_against_the_cap() -> None:
    exchange = FakeExchange(TimeoutError())
    client = make_client(exchange, [], max_calls=2)

    with pytest.raises(CallLimitError):
        chat(client)

    assert len(exchange.requests) == 2


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(404 if self.path == "/missing" else 200)
        self.end_headers()
        self.wfile.write(b"got " + self.path.encode())

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/slow":
            time.sleep(0.3)
        self.send_response(404 if self.path == "/missing" else 200)
        self.end_headers()
        self.wfile.write(self.headers["Content-Type"].encode() + b" " + body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def server_url() -> Iterator[str]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()
        thread.join()


@pytest.mark.parametrize(("path", "status"), [("/api/chat", 200), ("/missing", 404)])
def test_urllib_exchange_posts_json_and_returns_any_status(
    server_url: str, path: str, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)

    reply = urllib_exchange(server_url + path, b"{}", 5)

    assert reply == HttpReply(status, b"application/json {}")


def test_urllib_exchange_stops_waiting_after_the_timeout(server_url: str) -> None:
    with pytest.raises(TimeoutError):
        urllib_exchange(server_url + "/slow", b"{}", 0.05)


def test_real_refused_connection_says_ollama_isnt_running() -> None:
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        host = f"http://127.0.0.1:{closed.getsockname()[1]}"
    # Nothing listens on the port any more, so connecting is refused.

    with pytest.raises(RequestError, match="isn't running"):
        chat(OllamaClient(1, host=host, timeout=5))


TAGS = {
    "models": [
        {"name": "big:9b", "model": "big:9b", "digest": "0123456789abcdef0123", "size": 1},
        {"name": "judge:14b", "model": "judge:14b", "digest": "fedcba9876543210fedc"},
    ]
}


class FakeFetch:
    def __init__(self, outcome: HttpReply | Exception) -> None:
        self.outcome = outcome
        self.requests: list[tuple[str, float]] = []

    def __call__(self, url: str, timeout: float) -> HttpReply:
        self.requests.append((url, timeout))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_version_and_digests_are_read_and_are_not_model_calls() -> None:
    version = FakeFetch(HttpReply(200, b'{"version": "0.40.25"}'))
    tags = FakeFetch(HttpReply(200, json.dumps(TAGS).encode()))

    assert OllamaClient(0, fetch=version).version() == "0.40.25"
    digests = OllamaClient(0, fetch=tags).model_digests(["judge:14b", "big:9b"])

    assert digests == {"judge:14b": "fedcba987654", "big:9b": "0123456789ab"}
    assert version.requests == [("http://localhost:11434/api/version", 180)]
    assert tags.requests == [("http://localhost:11434/api/tags", 180)]


def test_missing_model_is_named_with_the_pull_command() -> None:
    client = OllamaClient(0, fetch=FakeFetch(HttpReply(200, json.dumps(TAGS).encode())))

    with pytest.raises(RequestError, match=r"small:2b isn't installed.*ollama pull small:2b"):
        client.model_digests(["big:9b", "small:2b"])


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (urllib.error.URLError(ConnectionRefusedError()), "isn't running"),
        (TimeoutError(), "no response"),
        (http.client.BadStatusLine("junk"), "junk"),
        (HttpReply(500, b'{"error": "boom"}'), "HTTP 500: boom"),
        (HttpReply(200, b"{}"), "unexpected response"),
    ],
    ids=["refused", "timeout", "bad-status", "500", "unexpected"],
)
def test_failed_reads_raise_request_error(outcome: HttpReply | Exception, message: str) -> None:
    client = OllamaClient(0, fetch=FakeFetch(outcome))

    with pytest.raises(RequestError, match=message):
        client.version()


@pytest.mark.parametrize(("path", "status"), [("/api/tags", 200), ("/missing", 404)])
def test_urllib_fetch_gets_and_returns_any_status(
    server_url: str, path: str, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)

    reply = urllib_fetch(server_url + path, 5)

    assert reply == HttpReply(status, b"got " + path.encode())
