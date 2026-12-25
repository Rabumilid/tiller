"""The people Tiller sells to, and where each of them stands."""

from sqlalchemy import Connection, Row, select, update

from .brief import keep_away
from .clock import Clock
from .db.tables import commitments, prospects
from .policy import opt_out
from .triggers import receive

# Anyone can have an address here, so a shared domain says nothing about the company.
SHARED_DOMAINS = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "me.com",
                  "proton.me", "protonmail.com", "gmx.com", "gmx.de", "aol.com", "mail.com", "zoho.com", "yandex.com"}

OPEN = ("new", "researched", "queued", "contacted", "in_conversation")  # Tiller may still start something here
TALKING = ("contacted", "in_conversation", "call_booked", "pilot_ordered")  # a promise to them is ours to keep


def add_prospect(conn: Connection, clock: Clock, *, id: str, product: str, company: str, company_name: str,
                 first_name: str, role: str, email: str) -> None:
    """Record a prospect and ask the research agent to look at the company, unless the brief says to stay away."""
    now, email = clock.now(), email.strip().lower()
    conn.execute(prospects.insert().values(
        id=id, product=product, company=company, company_name=company_name, first_name=first_name, role=role, email=email,
        domain=email.rpartition("@")[2], state="new", created_at=now, updated_at=now))
    if keep_away(conn, clock, find(conn, id)):
        return
    receive(conn, clock, "pipeline", f"added:{id}", "prospect_added", id, {"prospect": id})


def find(conn: Connection, id: str) -> Row | None:
    return conn.execute(select(prospects).where(prospects.c.id == id)).one_or_none()


def at_the_same_company(address: str):
    """The condition for prospects at the company that this address belongs to."""
    domain = address.strip().lower().rpartition("@")[2]
    return (prospects.c.domain == domain) & prospects.c.domain.not_in(SHARED_DOMAINS)


def set_state(conn: Connection, clock: Clock, id: str, state: str, reason: str | None = None, *,
              fit: int | None = None, only_from: tuple[str, ...] | None = None) -> None:
    """Move a prospect on. Nothing moves a prospect out of `opted_out`."""
    allowed = prospects.c.state.in_(only_from) if only_from else prospects.c.state != "opted_out"
    values = {"state": state, "reason": reason, "updated_at": clock.now()} | ({} if fit is None else {"fit": fit})
    conn.execute(update(prospects).where(prospects.c.id == id, allowed).values(values))


def hold_company(conn: Connection, clock: Clock, company: str, reason: str) -> None:
    """A person looks first. Until then no agent starts anything with anybody there."""
    conn.execute(update(prospects).where(prospects.c.company == company, prospects.c.state.in_(OPEN))
                 .values(state="with_owner", reason=reason, updated_at=clock.now()))


def stop_contact(conn: Connection, clock: Clock, *, person: str, source: str) -> None:
    """One person's "stop" covers the whole company, whichever address it came from."""
    companies = set(conn.scalars(select(prospects.c.company).where(
        at_the_same_company(person) | (prospects.c.email == person.strip().lower()))))
    opt_out(conn, clock, person=person, source=source)
    for company in companies:
        opt_out(conn, clock, company=company, source=source)
    conn.execute(update(prospects).where(prospects.c.company.in_(companies))
                 .values(state="opted_out", reason=source, updated_at=clock.now()))
    conn.execute(update(commitments).where(  # they asked for silence, and that comes before anything we promised
        commitments.c.state == "open", commitments.c.thread_key.in_(select(prospects.c.id).where(prospects.c.company.in_(companies))))
        .values(state="cancelled"))
