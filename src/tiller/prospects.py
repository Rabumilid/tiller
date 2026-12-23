"""The people Tiller sells to, and where each of them stands."""

from sqlalchemy import Connection, Row, select, update

from .clock import Clock
from .db.tables import prospects
from .policy import opt_out
from .triggers import receive


def add_prospect(conn: Connection, clock: Clock, *, id: str, product: str, company: str, company_name: str,
                 first_name: str, role: str, email: str) -> None:
    """Record a prospect and ask the research agent to look at the company."""
    now, email = clock.now(), email.strip().lower()
    conn.execute(prospects.insert().values(
        id=id, product=product, company=company, company_name=company_name, first_name=first_name, role=role, email=email,
        domain=email.rpartition("@")[2], state="new", created_at=now, updated_at=now))
    receive(conn, clock, "pipeline", f"added:{id}", "prospect_added", id, {"prospect": id})


def find(conn: Connection, id: str) -> Row | None:
    return conn.execute(select(prospects).where(prospects.c.id == id)).one_or_none()


def set_state(conn: Connection, clock: Clock, id: str, state: str, reason: str | None = None, *,
              fit: int | None = None, only_from: tuple[str, ...] | None = None) -> None:
    """Move a prospect on. Nothing moves a prospect out of `opted_out`."""
    allowed = prospects.c.state.in_(only_from) if only_from else prospects.c.state != "opted_out"
    values = {"state": state, "reason": reason, "updated_at": clock.now()} | ({} if fit is None else {"fit": fit})
    conn.execute(update(prospects).where(prospects.c.id == id, allowed).values(values))


def stop_contact(conn: Connection, clock: Clock, *, person: str, source: str) -> None:
    """One person's "stop" covers the whole company, whichever address it came from."""
    domain = person.strip().lower().rpartition("@")[2]
    companies = set(conn.scalars(select(prospects.c.company).where(
        (prospects.c.domain == domain) | (prospects.c.email == person.strip().lower()))))
    opt_out(conn, clock, person=person, source=source)
    for company in companies:
        opt_out(conn, clock, company=company, source=source)
    conn.execute(update(prospects).where(prospects.c.company.in_(companies))
                 .values(state="opted_out", reason=source, updated_at=clock.now()))
