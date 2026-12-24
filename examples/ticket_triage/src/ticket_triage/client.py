"""A small client for `POST /api/chat` on a local Ollama server.

It caps the model calls, retries temporary transport problems and reports usage. It returns
whatever the model said: judging the answer is the caller's job, and an unusable answer is
never retried, because that would hide the regressions the gate should see.

The cap is per client, so use one client per run.
"""

import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

from pydantic import BaseModel, ValidationError

DEFAULT_HOST = "http://localhost:11434"
REQUEST_TIMEOUT_SECONDS = 180.0
MAX_ATTEMPTS = 3
RETRY_PAUSE_SECONDS = 1.0  # doubles after each failed attempt
RETRY_STATUSES = frozenset({429, 500, 502, 503})


class Message(TypedDict):
    """One chat message."""

    role: str
    content: str


@dataclass(frozen=True)
class HttpReply:
    """The status and body of an HTTP response, whatever the status."""

    status: int
    body: bytes


# (url, request body, timeout in seconds). Raises OSError or HTTPException if there is no response.
Exchange = Callable[[str, bytes, float], HttpReply]


class CallLimitError(Exception):
    """The client has used all its model calls. The request wasn't sent."""


class RequestError(Exception):
    """No usable response from the server."""


class _TemporaryError(RequestError):
    """A failure that may not happen again."""


@dataclass(frozen=True)
class ChatResult:
    """One model reply. `latency_ms` leaves out the time to load the model.

    `latency_ms` is the last attempt's. More than one attempt means that earlier ones failed.
    """

    content: str
    done_reason: str
    latency_ms: float
    load_ms: float
    prompt_tokens: int
    cached_prompt_tokens: int
    output_tokens: int
    attempts: int


class _ReplyMessage(BaseModel):
    content: str


class _ChatResponse(BaseModel):
    """The fields we read. Ollama leaves out the ones that are zero or empty."""

    message: _ReplyMessage
    total_duration: int  # durations are in nanoseconds
    load_duration: int = 0
    done_reason: str = ""
    prompt_eval_count: int = 0
    prompt_eval_cached_count: int = 0
    eval_count: int = 0


def urllib_exchange(url: str, body: bytes, timeout: float) -> HttpReply:
    """POST `body` as JSON. Proxy settings are ignored: the server is local."""
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return HttpReply(response.status, response.read())
    except urllib.error.HTTPError as error:
        with error:
            return HttpReply(error.code, error.read())


def _transport_error(error: Exception, host: str) -> RequestError:
    """The error to raise when there was no response."""
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, ConnectionRefusedError):
        return RequestError(f"Ollama isn't running at {host} (connection refused)")
    message = f"no response from {host}: {reason!r}"
    if isinstance(reason, TimeoutError | ConnectionError | http.client.IncompleteRead):
        return _TemporaryError(message)
    return RequestError(message)


def _status_error(reply: HttpReply) -> RequestError:
    """The error to raise for a response that isn't 200, with Ollama's own message."""
    text = reply.body.decode("utf-8", errors="replace")
    try:
        detail = str(json.loads(text)["error"])
    except (json.JSONDecodeError, KeyError, TypeError):
        detail = text
    message = f"Ollama returned HTTP {reply.status}: {detail}"
    if reply.status in RETRY_STATUSES:
        return _TemporaryError(message)
    return RequestError(message)


def _chat_result(body: bytes, attempts: int) -> ChatResult:
    try:
        response = _ChatResponse.model_validate_json(body)
    except ValidationError as error:
        raise RequestError(f"unexpected response from Ollama: {error}") from error
    return ChatResult(
        content=response.message.content,
        done_reason=response.done_reason,
        latency_ms=(response.total_duration - response.load_duration) / 1e6,
        load_ms=response.load_duration / 1e6,
        prompt_tokens=response.prompt_eval_count,
        cached_prompt_tokens=response.prompt_eval_cached_count,
        output_tokens=response.eval_count,
        attempts=attempts,
    )


class OllamaClient:
    """Sends chat requests, at most `max_calls` HTTP attempts over its lifetime."""

    def __init__(
        self,
        max_calls: int,
        *,
        host: str = DEFAULT_HOST,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        exchange: Exchange = urllib_exchange,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._max_calls = max_calls
        self._calls = 0
        self._host = host
        self._timeout = timeout
        self._exchange = exchange
        self._pause = pause

    def chat(
        self,
        *,
        model: str,
        messages: Sequence[Message],
        schema: Mapping[str, Any],
        options: Mapping[str, Any],
    ) -> ChatResult:
        """One reply that the server was asked to shape after `schema`. No seed is sent."""
        request = {
            "model": model,
            "messages": list(messages),
            "format": dict(schema),
            "options": dict(options),
            "stream": False,
            "think": False,
        }
        calls_before = self._calls
        body = self._send_with_retries(json.dumps(request).encode())
        return _chat_result(body, attempts=self._calls - calls_before)

    def _send_with_retries(self, body: bytes) -> bytes:
        for attempt in range(MAX_ATTEMPTS - 1):
            try:
                return self._send(body)
            except _TemporaryError:
                self._pause(RETRY_PAUSE_SECONDS * 2**attempt)
        return self._send(body)

    def _send(self, body: bytes) -> bytes:
        """One HTTP attempt, counted against the cap before it is sent."""
        if self._calls >= self._max_calls:
            raise CallLimitError(f"the cap of {self._max_calls} model calls is used up")
        self._calls += 1
        try:
            reply = self._exchange(f"{self._host}/api/chat", body, self._timeout)
        except (OSError, http.client.HTTPException) as error:
            raise _transport_error(error, self._host) from error
        if reply.status != 200:
            raise _status_error(reply)
        return reply.body
