"""Asks the harness how the ordered pilots stand, and leaves an event when one is live or has failed."""

from sqlalchemy import Engine, select

from ..clock import Clock
from ..db.tables import actions
from ..ports import Delivery
from .events import receive


def watch_deliveries(engine: Engine, clock: Clock, delivery: Delivery) -> None:
    with engine.connect() as conn:
        ordered = conn.execute(
            select(actions.c.thread_key, actions.c.payload["contract_id"].astext.label("contract")).where(
                actions.c.kind == "order_pilot", actions.c.state == "sent"
            )
        ).all()
    for thread, contract in ordered:
        status = delivery.status(contract)  # no transaction is open while the harness answers
        if status.state in ("live", "failed"):
            with engine.begin() as conn:
                receive(
                    conn,
                    clock,
                    "harness",
                    f"{contract}:{status.state}:{status.version}",
                    "delivery_changed",
                    thread,
                    {"contract_id": contract},
                )
