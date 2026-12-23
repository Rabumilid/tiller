from sqlalchemy import Connection

from .clock import Clock
from .db.tables import trace_steps


def trace(conn: Connection, clock: Clock, what: str, **details) -> None:
    """One line of history. It holds ids and reasons, never a message's text, because it cannot be deleted."""
    conn.execute(trace_steps.insert().values(at=clock.now(), what=what, **details))
