"""What starts because time has passed.

Every timer event is named after what is due, never after the moment or the scheduler. Two schedulers, or one that
starts again, make one event and one run.
"""

from datetime import UTC, date, timedelta

from sqlalchemy import Connection, Engine, Row, exists, func, select

from ..clock import Clock
from ..db.tables import actions, commitments, events, prospects
from ..memory import open_commitments
from ..prospects import OPEN, TALKING, set_state, somebody_left
from ..registry.reads import live_all, owner_decides_first
from .events import receive

FOLLOW_UP = "follow-up"  # the campaign of the one follow-up that a prospect gets, ever
QUIET_FOR = timedelta(days=5)
NO_DATE = timedelta(days=2)  # when a promise without a date is due


def run_timers(engine: Engine, clock: Clock) -> None:
    """Call this as often as you like. On a weekend nothing is due."""
    now = clock.now()
    with engine.begin() as conn:
        if any(now.date() >= owner.goal.ends for owner in live_all(conn, "owner")):
            return _close(conn, clock)
        if now.weekday() >= 5:
            return
        if conn.scalar(select(exists().where(prospects.c.id.is_not(None)))):
            receive(conn, clock, "timer", f"heartbeat:{now:%Y-%m-%d}", "heartbeat", "pipeline", {})
        _promises_due(conn, clock, now.date())
        for who in conn.execute(
            select(prospects).where(prospects.c.state.in_(("contacted", "in_conversation"))).order_by(prospects.c.id)
        ).all():
            # What we promised comes first, on its day.
            if not is_quiet(conn, clock, who) or open_commitments(conn, who.id):
                continue
            if somebody_left(conn, who.company) or owner_decides_first(conn, who):
                continue
            if _followed_up(conn, who):
                set_state(conn, clock, who.id, "no_answer", "silent after the follow-up")
            else:
                receive(conn, clock, "timer", f"{FOLLOW_UP}:{who.id}", "follow_up_due", who.id, {"prospect": who.id})


def _promises_due(conn: Connection, clock: Clock, today: date) -> None:
    """Each promise becomes work once, on its day. What falls on a weekend is due on the Friday before."""
    until = today + timedelta(days=2 if today.weekday() == 4 else 0)
    for row in conn.execute(
        select(commitments, events.c.payload["subject"].astext.label("subject"))
        .join(prospects, prospects.c.id == commitments.c.thread_key)
        .outerjoin(events, events.c.id == commitments.c.event_id)
        .where(commitments.c.state == "open", prospects.c.state.in_(TALKING))
        .order_by(commitments.c.id)
    ).all():
        due = (row.due_at or row.created_at + NO_DATE).astimezone(UTC).date()
        if due <= until:
            receive(
                conn,
                clock,
                "timer",
                f"promise:{row.id}",
                "promise_due",
                row.thread_key,
                {
                    "prospect": row.thread_key,
                    "promise": row.id,
                    "promised": row.text,
                    "subject": row.subject,
                    "message": row.event_id,
                },
            )


def _close(conn: Connection, clock: Clock) -> None:
    """The period of the goal is over. Everyone who is still open gets an end that says so."""
    for who in conn.execute(select(prospects).where(prospects.c.state.in_(OPEN)).order_by(prospects.c.id)).all():
        if is_quiet(conn, clock, who, timedelta(0)):
            set_state(conn, clock, who.id, "no_answer", "silent when the period ended")
        else:
            set_state(conn, clock, who.id, "with_owner", f"still {who.state} when the period ended")


def is_quiet(conn: Connection, clock: Clock, who: Row, how_long: timedelta = QUIET_FOR) -> bool:
    """We wrote last, and that was a while ago. A market stands still while we answer, so both can carry the same time."""
    ours = conn.scalar(
        select(func.max(actions.c.updated_at)).where(
            actions.c.thread_key == who.id, actions.c.kind == "send_message", actions.c.state == "sent"
        )
    )
    theirs = conn.scalar(
        select(func.max(events.c.received_at)).where(events.c.thread_key == who.id, events.c.kind == "message_received")
    )
    return ours is not None and (theirs is None or theirs <= ours) and clock.now() - ours >= how_long


def _followed_up(conn: Connection, who: Row) -> bool:
    return conn.scalar(
        select(
            exists().where(
                actions.c.thread_key == who.id,
                actions.c.payload["campaign"].astext == FOLLOW_UP,
                actions.c.state == "sent",
            )
        )
    )
