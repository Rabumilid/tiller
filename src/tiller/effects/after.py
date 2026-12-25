"""What becomes true once an action really went out. Nothing here happens for a draft."""

from datetime import UTC, datetime, time

from sqlalchemy import Connection, Row, select

from ..clock import Clock
from ..db.tables import commitments, events, runs
from ..memory import close_commitment
from ..prospects import set_state
from ..registry.reads import live_product
from ..schemas import KEEPS_A_PROMISE, BookCall, OrderPilot, SendMessage, parse_action
from ..triggers import receive


def whose(conn: Connection, row: Row) -> dict:
    """The agent behind an action, and the event it first answered, so that a new draft starts from the same place."""
    found = conn.execute(
        select(runs.c.agent, events.c.id, events.c.source, events.c.payload)
        .join_from(runs, events, runs.c.event_id == events.c.id)
        .where(runs.c.id == row.run_id)
    ).one_or_none()
    if found is None:
        return {}
    origin = found.payload.get("origin") if found.source == "tiller" else None
    return {"for_agent": found.agent, "origin": origin or found.id}


def after_sending(conn: Connection, clock: Clock, row: Row) -> None:
    match parse_action(row.payload):
        case SendMessage() as message:
            set_state(conn, clock, message.prospect, "contacted", only_from=("new", "researched", "queued"))
            if message.campaign == KEEPS_A_PROMISE:
                close_commitment(conn, int(message.step), "kept")
            for promise in message.promises:
                due = datetime.combine(promise.due, time(23, 59), UTC) if promise.due else None
                conn.execute(
                    commitments.insert().values(
                        thread_key=message.prospect,
                        text=promise.text,
                        due_at=due,
                        state="open",
                        event_id=message.in_reply_to,
                        created_at=clock.now(),
                    )
                )
        case BookCall() as call:
            set_state(conn, clock, call.prospect, "call_booked", not_from=("pilot_ordered",))  # an order is further on
            receive(
                conn,
                clock,
                "tiller",
                f"booked:{row.id}:{row.revision}",
                "call_booked",
                call.prospect,
                {**whose(conn, row), "starts": call.starts.isoformat()},
            )
        case OrderPilot() as order:
            set_state(conn, clock, order.prospect, "pilot_ordered")
            product = live_product(conn, order.product) if order.product else None
            if product and any(template.id == "order-confirmed" for template in product.templates):
                receive(
                    conn,
                    clock,
                    "tiller",
                    f"ordered:{row.id}:{row.revision}",
                    "pilot_ordered",
                    order.prospect,
                    {**whose(conn, row), "product": order.product, "start_week": order.start_week},
                )
