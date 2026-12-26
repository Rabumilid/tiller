"""Notes with a scope, a source and a trust level. Only the owner and the registries write to the business scope.

`forget` has a module of its own, because it reaches every table that can hold a person's words.
"""

from sqlalchemy import Connection, Row, select, update

from ..clock import Clock
from ..db.tables import commitments, memory_entries


def remember(conn: Connection, clock: Clock, scope: str, key: str, text: str, *, source: str, trust: str) -> None:
    conn.execute(
        memory_entries.insert().values(
            scope=scope, scope_key=key, text=text, source=source, trust=trust, created_at=clock.now()
        )
    )


def replace(conn: Connection, clock: Clock, id: int, text: str, *, source: str, trust: str) -> int:
    """Put a newer note in the place of this one. The old one stays on record, and no agent reads it again."""
    old = conn.execute(select(memory_entries).where(memory_entries.c.id == id).with_for_update()).one_or_none()
    if old is None or old.replaced_by is not None:
        raise ValueError(f"there is no current note {id}")
    new = conn.scalar(
        memory_entries.insert()
        .values(scope=old.scope, scope_key=old.scope_key, text=text, source=source, trust=trust, created_at=clock.now())
        .returning(memory_entries.c.id)
    )
    conn.execute(update(memory_entries).where(memory_entries.c.id == id).values(replaced_by=new))
    return new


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
