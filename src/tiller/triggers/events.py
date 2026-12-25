"""Everything that arrives goes through `receive`, once."""

from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql import insert

from ..clock import Clock
from ..db.tables import events


def receive(
    conn: Connection, clock: Clock, source: str, external_id: str, kind: str, thread_key: str, payload: dict
) -> bool:
    """Save an event. Returns False when it arrived before; a repeat changes nothing."""
    saved = conn.scalar(
        insert(events)
        .values(
            source=source,
            external_id=external_id,
            kind=kind,
            thread_key=thread_key,
            payload=payload,
            state="new",
            received_at=clock.now(),
        )
        .on_conflict_do_nothing(constraint="one_row_per_event")
        .returning(events.c.id)
    )
    return saved is not None
