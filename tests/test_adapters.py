"""The adapters on their own: what each answer from outside means for a send."""

import base64
import json
from datetime import timedelta

import httpx
import pytest
import yaml
from standardwebhooks.webhooks import Webhook

from simulation.crashes import T0, message
from simulation.fake_simhours import BINDINGS, McpServer, ToolError, World, needs
from tiller.adapters.factory_v1 import Harness
from tiller.adapters.mcp import CallFailed, McpClient, Refused
from tiller.adapters.simhours.bindings import Bindings
from tiller.adapters.simhours.world import World as WorldAdapter
from tiller.clock import FixedClock
from tiller.db.tables import events
from tiller.effects.actions import propose
from tiller.ports import CannotLookUp, DeliveryStatus, NotAccepted
from tiller.schemas import OrderPilot, Tier
from tiller.triggers.deliveries import watch_deliveries

SECOND = timedelta(seconds=1)
KEY = "whsec_" + base64.b64encode(b"the-operators-own-signing-key-32b").decode()  # made up, for these tests only


@pytest.mark.parametrize("stream", [False, True])
def test_the_client_reads_json_and_event_streams(stream):
    server = McpServer({"add": (needs("a"), lambda a: {"sum": a + 1})})
    server.stream = stream
    client = server.client()
    assert client.call("add", {"a": 1}, SECOND) == {"sum": 2}
    assert [tool["name"] for tool in client.tools(SECOND)] == ["add"]


@pytest.mark.parametrize(
    "response, error",
    [
        (httpx.Response(500, text="oops"), CallFailed),
        (httpx.Response(200, text="<html>"), CallFailed),
        (httpx.Response(401), Refused),
        (httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -1}}), Refused),
    ],
)
def test_an_answer_that_is_not_one_never_counts_as_done(response, error):
    with pytest.raises(error):
        McpClient("https://x.test", transport=httpx.MockTransport(lambda request: response)).call("t", {}, SECOND)


def adapter(answer, **changes):
    binding = yaml.safe_load(BINDINGS)
    binding["actions"]["send_message"] |= changes
    server = McpServer({"mail_send": (needs(), lambda **args: answer)})
    return WorldAdapter(server.client(), Bindings.model_validate(binding)).actions()["send_message"]


def test_what_the_world_answers_decides_what_happens_next():
    assert adapter({"message_id": 7}).perform("k", message()).provider_id == "7"
    assert adapter({"ok": True}).perform("k", message()).provider_id == "k"  # done, without an id: never do it again
    with pytest.raises(NotAccepted, match="mailbox_unknown"):
        adapter({"error": "mailbox_unknown", "status": 422}).perform("k", message())
    for unsure in (
        {"error": "service_unavailable", "status": 503},
        {"error": {"code": "internal_error"}},
        {"error": "odd", "status": 500},
    ):
        with pytest.raises(CallFailed):  # it may have been sent
            adapter(unsure).perform("k", message())


def test_only_a_world_that_drops_repeats_may_be_asked_twice():
    assert adapter({}).look_up("k") is None
    with pytest.raises(CannotLookUp):
        adapter({}, repeats_are_safe=False).look_up("k")


@pytest.mark.parametrize(
    "change, problem",
    [
        (lambda b: b["actions"].pop("book_call"), "action book_call is not bound"),
        (lambda b: b["events"].pop("mail.received"), "no event is bound to message_received"),
        (lambda b: b["actions"]["send_message"].update(tool="post"), "send_message: the world has no tool post"),
        (lambda b: b["actions"]["send_message"]["args"].pop("to"), "send_message: mail_send needs to"),
        (lambda b: b["actions"]["send_message"]["args"].update(cc="x"), "send_message: mail_send takes no cc"),
        (
            lambda b: b["actions"]["send_message"]["args"].update(idempotency_key="fixed"),
            "send_message: no argument carries $key, so a repeat could act twice",
        ),
        (lambda b: b["reads"]["free_slots"]["fields"].pop("starts"), "free_slots: no field for starts"),
        (lambda b: b["events"]["lead.listed"]["fields"].pop("email"), "event lead.listed: no field for email"),
    ],
)
def test_wrong_bindings_are_named_before_any_agent_works(change, problem):
    binding = yaml.safe_load(BINDINGS)
    tools = World({}, {}).client().tools(SECOND)
    assert Bindings.model_validate(binding).problems(tools) == []
    change(binding)
    assert Bindings.model_validate(binding).problems(tools) == [problem]


class FakeHarness:
    """The harness's two doors, with the rules of the real ones."""

    def __init__(self):
        self.orders, self.fail_after_saving, self.release = {}, None, {}
        self.mcp = McpServer({"submit_order": (needs(), self.submit)})
        self.transport = httpx.MockTransport(self.handle)

    def submit(self, order_id, **order):
        self.orders.setdefault(order_id, order)
        if self.fail_after_saving:
            raise self.fail_after_saving
        return {"accepted": order_id.startswith("tiller-"), "message": "no"}

    def handle(self, request):
        Webhook(KEY).verify(request.content, dict(request.headers))
        if request.url.path == "/mcp":
            return self.mcp.handle(request)
        id = json.loads(request.content)["order_id"]
        if id not in self.orders:
            return httpx.Response(404, json={"error": "no such order"})
        return httpx.Response(
            200,
            json={
                "order_id": id,
                "state": "queued",
                "version": None,
                "release_kind": None,
                "gate_verdict": None,
                "checks_passed": False,
            }
            | self.release,
        )

    def port(self, namespace="run-1"):
        return Harness(
            "https://harness.test",
            KEY,
            world={"mcp_url": "https://w"},
            clock=FixedClock(T0),
            namespace=namespace,
            transport=self.transport,
        )


ORDER = OrderPilot(
    prospect="priya",
    company="fernlight",
    contract_id="c-7",
    price_usd=1500,
    brief="A desk",
    stamps={"product/delivery-harness": "1.0.0"},
)


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("lost"), ToolError("database is locked")])
def test_an_order_is_placed_once_and_can_be_looked_up(failure):
    harness = FakeHarness()
    assert harness.port().look_up("pilot:c-7") is None
    harness.fail_after_saving = failure
    with pytest.raises(CallFailed):
        harness.port().perform("pilot:c-7", ORDER)
    found = harness.port().look_up("pilot:c-7")
    harness.fail_after_saving = None
    assert harness.port().perform("pilot:c-7", ORDER) == found
    assert list(harness.orders) == [found.provider_id]
    harness.port("run-2").perform("pilot:c-7", ORDER)  # contract c-7 of another market is another pilot
    assert len(harness.orders) == 2


@pytest.mark.parametrize(
    "release, passed",
    [
        ({"release_kind": "gated", "gate_verdict": "pass", "checks_passed": True}, True),
        ({"release_kind": "gated", "gate_verdict": "pass", "checks_passed": False}, False),
        ({"release_kind": "gated_trimmed", "gate_verdict": "pass", "checks_passed": False}, False),
        ({"release_kind": "best_safe", "gate_verdict": "pass", "checks_passed": False}, False),
        ({"release_kind": "best_generated", "gate_verdict": "fail", "checks_passed": False}, False),
        ({"release_kind": "safe_pack", "gate_verdict": "not_run", "checks_passed": False}, False),
    ],
)
def test_only_what_the_harness_calls_passed_is_passed(release, passed):
    harness = FakeHarness()
    harness.port().perform("pilot:c-7", ORDER)
    assert harness.port().status("c-7") == DeliveryStatus("queued")
    harness.release = {"state": "live", "version": "1.0.0"} | release
    assert harness.port().status("c-7").passed_its_checks is passed


def test_a_pilot_that_ends_is_reported_once(engine, clock):
    class Delivery:
        now = DeliveryStatus("building")

        def status(self, contract_id):
            return self.now

    with engine.begin() as conn:
        id = propose(conn, clock, ORDER, Tier.ACT, thread_key="priya")
        conn.exec_driver_sql("UPDATE actions SET state = 'sent', receipt = '{}' WHERE id = %s", (id,))
    delivery = Delivery()
    for state in ("building", "live", "live"):
        delivery.now = DeliveryStatus(state, "1.0.0", "safe_pack")
        watch_deliveries(engine, clock, delivery)
    with engine.connect() as conn:
        [event] = conn.execute(events.select()).all()
    assert (event.kind, event.thread_key, event.payload) == ("delivery_changed", "priya", {"contract_id": "c-7"})
