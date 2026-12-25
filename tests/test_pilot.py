"""The pilot agent orders what was signed, and never calls a fallback a pass."""

import pytest

from tiller.effects import decide
from tiller.ports import DeliveryStatus

SIGNED = {"contract_id": "c-7", "price_usd": "1500", "scope": "Refund and skip requests. One change."}


@pytest.fixture
def ordered(sales):
    sales.meet()
    sales.event("contract_signed", **SIGNED)
    return sales


def approve(sales):
    [(id,)] = sales.rows("SELECT id FROM actions WHERE state = 'waiting'")
    with sales.engine.begin() as conn:
        decide(conn, sales.clock, id, 1, "approved", "meron")
    sales.work()


def test_an_order_waits_for_the_owner(ordered):
    assert ordered.outside.factory.orders == {}
    assert ordered.rows("SELECT reason FROM actions WHERE state = 'waiting'") == [("order_pilot: pilot c-7 at $1,500",)]
    approve(ordered)
    assert list(ordered.outside.factory.orders) == ["pilot:c-7"]
    assert ordered.state() == "pilot_ordered"


@pytest.mark.parametrize(
    "status, template",
    [
        (DeliveryStatus("live", "1.0.0", "gated", "green"), "pilot-passed"),
        (DeliveryStatus("live", "1.0.0", "safe_pack", "red"), "pilot-fallback"),
        (DeliveryStatus("live", "1.0.0", "best_generated", "green"), "pilot-fallback"),
        (DeliveryStatus("live", "1.0.0"), "pilot-fallback"),  # the harness said nothing about its checks
        (DeliveryStatus("building"), None),
    ],
)
def test_only_a_green_gated_release_is_called_passed(ordered, status, template):
    approve(ordered)
    ordered.outside.factory.statuses["c-7"] = status
    ordered.event("delivery_changed", contract_id="c-7")
    assert [message.template for message in ordered.sent[1:]] == ([template] if template else [])


def test_a_failed_pilot_goes_to_the_owner(ordered):
    approve(ordered)
    ordered.outside.factory.statuses["c-7"] = DeliveryStatus("failed")
    ordered.event("delivery_changed", contract_id="c-7")
    assert (len(ordered.sent), ordered.state()) == (1, "with_owner")
