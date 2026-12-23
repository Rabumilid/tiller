"""What starts because time has passed.

Every timer event is named after what is due, never after the moment or the scheduler. Two schedulers, or one that starts
again, make one event and one run.
"""

from datetime import timedelta

from sqlalchemy import Connection, Engine, Row, exists, func, select

from ..clock import Clock
from ..db.tables import actions, events, prospects
from ..prospects import OPEN, set_state
from ..registry_reads import live_all
from .events import receive

FOLLOW_UP = "follow-up"  # the campaign of the one follow-up that a prospect gets, ever
QUIET_FOR = timedelta(days=5)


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
        for who in conn.execute(select(prospects).where(prospects.c.state.in_(("contacted", "in_conversation")))
                                .order_by(prospects.c.id)).all():
            if not is_quiet(conn, clock, who):
                continue
            if _followed_up(conn, who):
                set_state(conn, clock, who.id, "no_answer", "silent after the follow-up")
            else:
                receive(conn, clock, "timer", f"{FOLLOW_UP}:{who.id}", "follow_up_due", who.id, {"prospect": who.id})


def _close(conn: Connection, clock: Clock) -> None:
    """The period of the goal is over. Everyone who is still open gets an end that says so."""
    for who in conn.execute(select(prospects).where(prospects.c.state.in_(OPEN)).order_by(prospects.c.id)).all():
        if is_quiet(conn, clock, who, timedelta(0)):
            set_state(conn, clock, who.id, "no_answer", "silent when the period ended")
        else:
            set_state(conn, clock, who.id, "with_owner", f"still {who.state} when the period ended")


def is_quiet(conn: Connection, clock: Clock, who: Row, how_long: timedelta = QUIET_FOR) -> bool:
    """We wrote last, and that was a while ago. A market stands still while we answer, so both can carry the same time."""
    ours = conn.scalar(select(func.max(actions.c.updated_at)).where(
        actions.c.thread_key == who.id, actions.c.kind == "send_message", actions.c.state == "sent"))
    theirs = conn.scalar(select(func.max(events.c.received_at)).where(
        events.c.thread_key == who.id, events.c.kind == "message_received"))
    return ours is not None and (theirs is None or theirs <= ours) and clock.now() - ours >= how_long


def _followed_up(conn: Connection, who: Row) -> bool:
    return conn.scalar(select(exists().where(
        actions.c.thread_key == who.id, actions.c.payload["campaign"].astext == FOLLOW_UP, actions.c.state == "sent")))
