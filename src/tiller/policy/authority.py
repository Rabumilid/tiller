from sqlalchemy import Connection, select

from ..db.tables import registry_versions as versions


def require_owner(conn: Connection, who: str) -> None:
    """Only a live owner entry, or a stand-in it names, may decide."""
    owners = conn.scalars(select(versions.c.body).where(versions.c.kind == "owner", versions.c.live)).all()
    if not any(who == owner["id"] or who in owner["stand_ins"] for owner in owners):
        raise PermissionError(f"{who or 'nobody'} may not decide for the owner")
