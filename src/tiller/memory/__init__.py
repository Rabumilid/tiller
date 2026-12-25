"""Notes with a scope, a source and a trust level. Only the owner and the registries write to the business scope."""

from sqlalchemy import Connection, Row, select, update

from ..clock import Clock
from ..db.tables import commitments, memory_entries


def remember(conn: Connection, clock: Clock, scope: str, key: str, text: str, *, source: str, trust: str) -> None:
    conn.execute(
        memory_entries.insert().values(
            scope=scope, scope_key=key, text=text, source=source, trust=trust, created_at=clock.now()
        )
    )


def recall(conn: Connection, scope: str, key: str, limit: int = 20) -> list[Row]:
    """The newest notes, oldest first."""
    rows = conn.execute(
        select(memory_entries)
        .where(
            memory_entries.c.scope == scope,
            memory_entries.c.scope_key == key,
            memory_entries.c.replaced_by.is_(None),
        )
        .order_by(memory_entries.c.id.desc())
        .limit(limit)
    ).all()
    return rows[::-1]


def close_commitment(conn: Connection, number: int, state: str) -> bool:
    return (
        conn.execute(
            update(commitments).where(commitments.c.id == number, commitments.c.state == "open").values(state=state)
        ).rowcount
        == 1
    )


def open_commitments(conn: Connection, thread_key: str) -> list[Row]:
    return list(
        conn.execute(
            select(commitments)
            .where(commitments.c.thread_key == thread_key, commitments.c.state == "open")
            .order_by(commitments.c.id)
        )
    )
