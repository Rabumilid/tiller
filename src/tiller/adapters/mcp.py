"""A small MCP client over Streamable HTTP. Every call ends within its timeout, and says whether it can have had an
effect.
"""

import json
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from itertools import count
from typing import Any

import httpx

PROTOCOL = "2025-06-18"


class CallFailed(Exception):
    """No answer that can be trusted. The call may or may not have had its effect."""


class Refused(Exception):
    """The other side answered that it did not do it."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


class McpClient:
    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.url, self._ids = url, count(1)
        self._http = httpx.Client(
            headers={"Accept": "application/json, text/event-stream", **(headers or {})}, auth=auth, transport=transport
        )
        self._session: dict[str, str] | None = None
        self._opening = threading.Lock()

    def close(self) -> None:
        self._http.close()

    def tools(self, timeout: timedelta) -> list[dict]:
        return self._ask("tools/list", {}, _deadline(timeout))["tools"]

    def call(self, tool: str, arguments: dict[str, Any], timeout: timedelta) -> Any:
        """The tool's answer. Raises Refused when the tool said no, and CallFailed when nobody can tell."""
        result = self._ask("tools/call", {"name": tool, "arguments": arguments}, _deadline(timeout))
        answer = result.get("structuredContent")
        if answer is None:
            text = "\n".join(part.get("text", "") for part in result.get("content", []) if part.get("type") == "text")
            try:
                answer = json.loads(text)
            except ValueError:
                answer = text
        if isinstance(answer, dict) and set(answer) == {"result"}:
            answer = answer["result"]
        if result.get("isError"):
            error = answer.get("error", answer) if isinstance(answer, dict) else {}
            error = error if isinstance(error, dict) else {}
            raise Refused(str(error.get("code") or "tool_error"), str(error.get("message") or answer)[:500])
        return answer

    def _ask(self, method: str, params: dict, deadline: float) -> dict:
        with self._opening:
            if self._session is None:
                self._session = self._open(deadline)
            session = self._session
        id = next(self._ids)
        response = self._post({"jsonrpc": "2.0", "id": id, "method": method, "params": params}, session, deadline)
        if response.status_code == 404 and "Mcp-Session-Id" in session:
            self._session = None  # the server forgot us; the next call opens a new session
        return self._answer(response, id)

    def _open(self, deadline: float) -> dict[str, str]:
        id = next(self._ids)
        response = self._post(
            {
                "jsonrpc": "2.0",
                "id": id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "tiller", "version": "1"},
                },
            },
            {},
            deadline,
        )
        agreed = self._answer(response, id).get("protocolVersion", PROTOCOL)
        session = {"MCP-Protocol-Version": agreed}
        if key := response.headers.get("Mcp-Session-Id"):
            session["Mcp-Session-Id"] = key
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, session, deadline)
        return session

    def _post(self, message: dict, headers: dict[str, str], deadline: float) -> httpx.Response:
        """httpx times each read, not the whole call. A server that drips bytes is cut off here."""
        try:
            with self._http.stream(
                "POST", self.url, json=message, headers=headers, timeout=_left(deadline)
            ) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    _left(deadline)
        except httpx.HTTPError as error:
            raise CallFailed(type(error).__name__) from error
        return httpx.Response(response.status_code, headers=_plain(response.headers), content=bytes(body))

    def _answer(self, response: httpx.Response, id: int) -> dict:
        for message in _messages(response):
            if message.get("id") == id and "error" in message:
                raise Refused(str(message["error"].get("code")), str(message["error"].get("message"))[:500])
            if message.get("id") == id and "result" in message:
                return message["result"]
        if response.status_code in (401, 403):
            raise Refused(str(response.status_code), "not allowed in")
        raise CallFailed(f"HTTP {response.status_code} without an answer")


def _deadline(timeout: timedelta) -> float:
    return time.monotonic() + timeout.total_seconds()


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise CallFailed("out of time")
    return left


def _plain(headers: httpx.Headers) -> dict[str, str]:
    """The body is already unpacked here."""
    return {
        name: value
        for name, value in headers.items()
        if name not in ("content-encoding", "content-length", "transfer-encoding")
    }


def _messages(response: httpx.Response) -> Iterator[dict]:
    kind = response.headers.get("content-type", "")
    lines = (
        [line[5:] for line in response.text.splitlines() if line.startswith("data:")]
        if "event-stream" in kind
        else [response.text]
    )
    for line in lines:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            yield message
