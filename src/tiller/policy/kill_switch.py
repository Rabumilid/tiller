from sqlalchemy import Connection, select
from sqlalchemy.dialects.postgresql import insert

from ..clock import Clock
from ..db.tables import switches
from .authority import require_owner


def set_kill_switch(conn: Connection, clock: Clock, *, on: bool, by: str) -> None:
    """Anyone may stop the sends. Only the owner starts them again."""
    if not on:
        require_owner(conn, by)
    values = {"is_on": on, "changed_by": by, "changed_at": clock.now()}
    conn.execute(insert(switches).values(name="kill", **values)
                 .on_conflict_do_update(index_elements=["name"], set_=values))


def kill_switch_is_on(conn: Connection) -> bool:
    return bool(conn.scalar(select(switches.c.is_on).where(switches.c.name == "kill")))
