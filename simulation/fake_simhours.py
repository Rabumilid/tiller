"""Sim Hours in memory: a relay with an inbox, and one market world. Both speak MCP, so the real client talks to them."""

import json
import threading
import time
from itertools import count
from queue import Empty, Queue

import httpx

from tiller.adapters.mcp import McpClient


class ToolError(Exception):
    """The tool answers with an error, as a server does when its own code broke."""


class McpServer:
    def __init__(self, tools):
        self.tools, self.calls, self.lock, self.stream = tools, [], threading.Lock(), False
        self.transport = httpx.MockTransport(self.handle)

    def client(self, url="https://mcp.test", **options):
        return McpClient(url, transport=self.transport, **options)

    def handle(self, request):
        message = json.loads(request.content)
        method, params = message["method"], message.get("params", {})
        if "id" not in message:
            return httpx.Response(202)
        if method == "initialize":
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {}}
        elif method == "tools/list":
            result = {"tools": [{"name": name, "inputSchema": schema} for name, (schema, _) in self.tools.items()]}
        else:
            try:
                answer, failed = self.tools[params["name"]][1](**params["arguments"]), False
            except ToolError as error:
                answer, failed = str(error), True
            result = {"content": [{"type": "text", "text": json.dumps(answer)}], "isError": failed}
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if self.stream:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f": ping\n\nevent: message\ndata: {json.dumps(reply)}\n\n",
            )
        return httpx.Response(200, json=reply)


def needs(*names):
    return {"type": "object", "properties": {name: {} for name in names}, "required": list(names)}


class World(McpServer):
    """A market with tool names of its own. A repeated key is the same call, as Sim Hours promises."""

    def __init__(self, slots, facts):
        super().__init__(
            {
                "mail_send": (needs("to", "subject", "body", "idempotency_key"), self.mail_send),
                "calendar_free": (
                    needs(),
                    lambda: {"slots": [{"slot_id": id, "starts_at": at} for id, at in self.free.items()]},
                ),
                "calendar_book": (needs("slot_id", "email", "idempotency_key"), self.calendar_book),
                "company_facts": (
                    needs("company"),
                    lambda company: {"facts": [{"text": t} for t in facts.get(company, [])]},
                ),
            }
        )
        self.free, self.sent, self.booked, self.arrivals = dict(slots), {}, {}, 0
        self.lose_next_answer, self.on_send = False, lambda: None

    def mail_send(self, to, subject, body, idempotency_key):
        with self.lock:
            self.arrivals += 1
            self.sent.setdefault(idempotency_key, {"to": to, "subject": subject, "body": body})
            lost, self.lose_next_answer = self.lose_next_answer, False
        self.on_send()
        return {"error": "service_unavailable", "status": 503} if lost else {"message_id": f"m-{idempotency_key}"}

    def calendar_book(self, slot_id, email, idempotency_key):
        if idempotency_key not in self.booked:
            if slot_id not in self.free:
                return {"error": "slot_taken", "status": 409}
            del self.free[slot_id]
            self.booked[idempotency_key] = slot_id
        return {"booking_id": slot_id}


BINDINGS = """
actions:
  send_message:
    {tool: mail_send, args: {to: $to, subject: $subject, body: $body, idempotency_key: $key}, receipt: message_id,
     repeats_are_safe: true}
  book_call:
    {tool: calendar_book, args: {slot_id: $slot, email: $to, idempotency_key: $key}, receipt: booking_id}
reads:
  free_slots: {tool: calendar_free, rows: slots, fields: {id: slot_id, starts: starts_at}}
  public_facts: {tool: company_facts, args: {company: $company}, rows: facts, fields: {text: text}}
events:
  mail.received: {kind: message_received, fields: {sender: from, subject: subject, body: text}}
  lead.listed: {kind: prospect_added,
    fields: {id: id, company: company, company_name: company_name, first_name: first_name, role: role, email: email}}
"""


class Inbox(McpServer):
    """The relay. `ask` sends one item, as Sim Hours does, and waits for the answer."""

    def __init__(self):
        super().__init__(
            {
                "endpoint_inbox_next": (needs(), self.next),
                "endpoint_inbox_ack": (needs(), lambda message_id: {}),
                "endpoint_reply": (needs(), self.reply),
            }
        )
        self.items, self.replies, self.ids, self.lose_replies = Queue(), {}, count(1), 0

    def next(self, wait_s):
        try:
            return {"item": self.items.get(timeout=0.05)}
        except Empty:
            return {"item": None}

    def reply(self, message_id, **reply):
        with self.lock:
            if self.lose_replies:
                self.lose_replies -= 1
                raise httpx.ReadTimeout("lost on the way")
            first = self.replies.setdefault(message_id, reply)
        return {"status": "accepted" if first is reply else "duplicate"}

    def ask(self, tool, args=None, *, run_id=None, kind="call", id=None, wait=20):
        id = id or f"msg_{next(self.ids)}"
        self.replies.pop(id, None)
        self.items.put(
            {
                "message_id": id,
                "run_id": run_id,
                "kind": kind,
                "tool": tool,
                "args": args or {},
                "deadline_ms": int((time.time() + 60) * 1000),
            }
        )
        end = time.monotonic() + wait
        while id not in self.replies:
            assert time.monotonic() < end, f"no answer to {tool}"
            time.sleep(0.01)
        return self.replies[id].get("output", self.replies[id])


def until(check, wait=15):
    end = time.monotonic() + wait
    while not (found := check()):
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.02)
    return found
