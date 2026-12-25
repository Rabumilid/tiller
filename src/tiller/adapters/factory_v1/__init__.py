"""Orders pilots from the delivery harness, over Factory contract v1, and reads how they ended.

Every request is signed with Tiller's own key. The harness answers a repeated order id with the first order, so an order
can always be looked up and safely repeated.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from standardwebhooks.webhooks import Webhook

from ...clock import Clock
from ...ports import DeliveryStatus, NotAccepted, Receipt
from ...schemas import OrderPilot
from ..mcp import CallFailed, McpClient, Refused


class Signed(httpx.Auth):
    """Standard Webhooks: the signature covers an id, the time and the body."""

    requires_request_body = True

    def __init__(self, secret: str):
        self.webhook = Webhook(secret)

    def auth_flow(self, request: httpx.Request):
        id, now = f"msg_{uuid.uuid4().hex}", datetime.now(UTC)  # real time: the harness checks it against its own clock
        request.headers.update(
            {
                "webhook-id": id,
                "webhook-timestamp": str(int(now.timestamp())),
                "webhook-signature": self.webhook.sign(id, now, request.content.decode()),
            }
        )
        yield request


class Harness:
    timeout = timedelta(seconds=20)

    def __init__(
        self,
        url: str,
        secret: str,
        *,
        world: dict,
        clock: Clock,
        namespace: str,
        transport: httpx.BaseTransport | None = None,
    ):
        """`url` is the harness itself, without /mcp. `world` is what it builds the product against. `namespace` keeps
        contract c-1 of one market apart from c-1 of another, because the harness remembers every order id."""
        self.url, self.world, self.clock, self.namespace = url.rstrip("/"), world, clock, namespace
        self.mcp = McpClient(f"{self.url}/mcp", auth=Signed(secret), transport=transport)
        self.http = httpx.Client(auth=Signed(secret), timeout=self.timeout.total_seconds() / 2, transport=transport)

    def order_id(self, contract_id: str) -> str:
        whole = f"{self.namespace}\n{contract_id}"
        return f"tiller-{contract_id[:30]}-{hashlib.sha256(whole.encode()).hexdigest()[:12]}"

    def perform(self, intent_key: str, action: OrderPilot) -> Receipt:
        id = self.order_id(action.contract_id)
        try:
            answer = self.mcp.call(
                "submit_order",
                {
                    "order_id": id,
                    "run_id": self.namespace,
                    "kind": "new_product",
                    "client_name": action.company,
                    "request_text": action.brief,
                    "world": self.world,
                    "virtual_now": self.clock.now().isoformat(),
                },
                self.timeout,
            )
        except Refused as error:
            if error.code in ("401", "403"):
                raise NotAccepted(str(error)) from error
            raise CallFailed(str(error)) from error  # it may have saved the order before it failed; `look_up` can tell
        if not isinstance(answer, dict) or answer.get("accepted") is not True:
            raise NotAccepted(str(answer.get("message") if isinstance(answer, dict) else answer)[:300])
        return Receipt(id)

    def look_up(self, intent_key: str) -> Receipt | None:
        id = self.order_id(intent_key.removeprefix("pilot:"))
        return Receipt(id) if self._release(id) else None

    def status(self, contract_id: str) -> DeliveryStatus:
        found = self._release(self.order_id(contract_id))
        if found is None:
            raise LookupError(f"the harness has no order for contract {contract_id}")
        # Green only when the harness itself says that this release passed. Its state only says that something is live.
        verdict = {"pass": "green", "fail": "red"}.get(found["gate_verdict"])
        if verdict == "green" and found["checks_passed"] is not True:
            verdict = "red"
        return DeliveryStatus(found["state"], found["version"], found["release_kind"], verdict)

    def _release(self, order_id: str) -> dict | None:
        try:
            response = self.http.post(f"{self.url}/release-info", content=json.dumps({"order_id": order_id}))
        except httpx.HTTPError as error:
            raise CallFailed(type(error).__name__) from error
        if response.status_code == 404 and response.json().get("error") == "no such order":
            return None
        if response.status_code != 200:
            raise CallFailed(f"HTTP {response.status_code} from the harness")
        return response.json()
