"""Connects out to Sim Hours and serves the operator contract from its inbox, so Tiller needs no public address."""

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from pydantic import ValidationError

from ...api.operator import Operator, UnknownTool
from ..mcp import CallFailed, McpClient, Refused

log = logging.getLogger("tiller.relay")
POLLERS = 3  # Sim Hours allows four long polls at once
WAIT_S = 8
WAY_BACK_S = 12.0  # an answer must still travel back before the deadline
TRY_S = 8.0
COMES_AGAIN_S = 25.0  # an item that nobody acknowledged is handed out again after 30 seconds


class Relay:
    def __init__(self, operator: Operator, connect: Callable[[], McpClient]):
        self.operator, self.connect = operator, connect
        self.closing = threading.Event()
        # Deliveries can each take 40 seconds, and a health check may not wait behind them.
        self.pool = ThreadPoolExecutor(max_workers=48, thread_name_prefix="relay")
        self.pollers = [threading.Thread(target=self._poll, args=(n,), daemon=True) for n in range(POLLERS)]
        self.replies = connect()  # kept open: a new connection costs a second or more, and a health check has only five

    def start(self) -> None:
        try:
            self.replies.tools(timedelta(seconds=20))
        except (CallFailed, Refused) as error:
            log.warning("the relay does not answer yet: %s", error)
        for poller in self.pollers:
            poller.start()

    def close(self) -> None:
        self.closing.set()
        for poller in self.pollers:
            poller.join(timeout=WAIT_S + 5)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.replies.close()

    def _poll(self, number: int) -> None:
        client, pause = self.connect(), 1.0
        self.closing.wait(number * WAIT_S / POLLERS)  # so that one of them is always listening
        while not self.closing.is_set():
            try:
                found = client.call("endpoint_inbox_next", {"wait_s": WAIT_S}, timedelta(seconds=WAIT_S + 15))
                pause = 1.0
            except (CallFailed, Refused) as error:
                log.warning("poll failed: %s", error)
                client.close()
                client = self.connect()
                self.closing.wait(pause)
                pause = min(pause * 2, 30.0)
                continue
            if item := (found or {}).get("item"):
                self.pool.submit(self._serve, item)
        client.close()

    def _serve(self, item: dict) -> None:
        deadline = item["deadline_ms"] / 1000 if item.get("deadline_ms") else time.time() + 60
        try:
            if deadline - time.time() > COMES_AGAIN_S:
                self.pool.submit(self._ack, item["message_id"])
            began = time.monotonic()
            reply = self.answer(item, deadline - time.time() - WAY_BACK_S)
            status = self._reply(item["message_id"], reply, deadline)
            log.info(
                "%s %s: %s, %s after %.1f s",
                item.get("kind"),
                item.get("tool") or "",
                reply.get("output", reply),
                status,
                time.monotonic() - began,
            )
        except Exception:
            log.exception("item %s was not answered", item.get("message_id"))

    def answer(self, item: dict, within: float) -> dict:
        """The body of the reply: an output, or an error with a code."""
        kind, tool = item.get("kind"), item.get("tool") or "describe"
        if kind == "probe":
            return {"output": {"status": 200, "body": self.operator.call("describe", {})}}
        if kind == "webhook":
            body = item.get("body") or {}
            self.operator.webhook(
                item.get("run_id"),
                item.get("webhook_id") or item["message_id"],
                str(item.get("type") or body.get("type")),
                body.get("data") or {},
            )
            return {"output": {"status": 200}}
        if kind not in ("call", "health"):
            return {"error": {"code": "not_supported", "message": f"no use for {kind}"}}
        try:
            return {
                "output": self.operator.call(tool, item.get("args") or {}, run_id=item.get("run_id"), within=within)
            }
        except ValidationError as error:
            fields = ", ".join(sorted({".".join(map(str, e["loc"])) for e in error.errors()}))
            return {"error": {"code": "invalid_arguments", "message": f"check {fields}"[:500]}}
        except UnknownTool:
            return {"error": {"code": "unknown_tool", "message": f"no tool {tool}"[:500]}}
        except Exception:
            log.exception("%s failed", tool)
            return {"error": {"code": "internal_error"}}

    def _ack(self, id: str) -> None:
        try:
            self.replies.call("endpoint_inbox_ack", {"message_id": id}, timedelta(seconds=10))
        except (CallFailed, Refused) as error:
            log.info("ack failed: %s", error)  # then it comes again, and gets the same answer

    def _reply(self, id: str, reply: dict, deadline: float) -> str:
        """Try until it arrives or is too late: on the open connection first, then on new ones, and early enough to try
        again. A second arrival changes nothing."""
        client = self.replies
        while True:
            patience = timedelta(seconds=min(TRY_S, max(1.5, (deadline - time.time()) / 2)))
            try:
                return client.call("endpoint_reply", {"message_id": id, **reply}, patience)["status"]
            except CallFailed as error:
                if time.time() >= deadline:
                    return f"too late: {error}"
                time.sleep(0.1)
            except Refused as error:
                return f"refused: {error}"
            finally:
                if client is not self.replies:
                    client.close()
            client = self.connect()
