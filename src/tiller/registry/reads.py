"""Reads of live registry entries, for the code that the registry loader itself depends on."""

from sqlalchemy import Connection, Row, select

from ..db.tables import registry_versions as versions
from ..schemas import ENTRIES, Entry, Owner, Product


def live(conn: Connection, kind: str, id: str) -> Entry | None:
    body = conn.scalar(select(versions.c.body).where(versions.c.kind == kind, versions.c.id == id, versions.c.live))
    return ENTRIES[kind].model_validate(body) if body else None


def live_all(conn: Connection, kind: str) -> list[Entry]:
    bodies = conn.scalars(
        select(versions.c.body).where(versions.c.kind == kind, versions.c.live).order_by(versions.c.id)
    )
    return [ENTRIES[kind].model_validate(body) for body in bodies]


def the_owner(conn: Connection) -> Owner | None:
    return next(iter(live_all(conn, "owner")), None)


def owner_decides_first(conn: Connection, who: Row) -> bool:
    """Whether this prospect's company is too small for us to start or sell anything there without the owner."""
    owner = the_owner(conn)
    return (
        owner is not None and who.company_size is not None and who.company_size < owner.approval_limits.ask_below_people
    )


def live_products(conn: Connection) -> list[Product]:
    return [product for product in live_all(conn, "product") if product.status == "live"]


def live_product(conn: Connection, id: str) -> Product | None:
    """The product, if it may be sold now: its live version also has the status `live`."""
    product = live(conn, "product", id)
    return product if product and product.status == "live" else None
