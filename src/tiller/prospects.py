"""The people Tiller sells to, and where each of them stands."""

from sqlalchemy import Connection, Row, exists, or_, select, update

from .brief import keep_away
from .clock import Clock
from .db.tables import commitments, prospects
from .memory import remember
from .policy import opt_out
from .registry.reads import the_owner
from .triggers import receive

# Anyone can have an address here, so a shared domain says nothing about the company.
SHARED_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "yahoo.com",
    "icloud.com",
    "me.com",
    "proton.me",
    "protonmail.com",
    "gmx.com",
    "gmx.de",
    "aol.com",
    "mail.com",
    "zoho.com",
    "yandex.com",
}

OPEN = ("new", "researched", "queued", "contacted", "in_conversation")  # Tiller may still start something here
TALKING = ("contacted", "in_conversation", "call_booked", "pilot_ordered")  # a promise to them is ours to keep


def add_prospect(
    conn: Connection,
    clock: Clock,
    *,
    id: str,
    product: str,
    company: str,
    company_name: str,
    first_name: str,
    role: str,
    email: str,
    chosen_by_the_owner: str | None = None,
    company_size: int | None = None,
) -> None:
    """Record a prospect and ask the research agent to look at the company, unless the brief says to stay away. A lead
    that the owner chose needs no research into whether it fits: `chosen_by_the_owner` is what the owner's list says
    about it.
    """
    now, email = clock.now(), email.strip().lower()
    conn.execute(
        prospects.insert().values(
            id=id,
            product=product,
            company=company,
            company_name=company_name,
            first_name=first_name,
            role=role,
            email=email,
            domain=email.rpartition("@")[2],
            state="new",
            company_size=company_size,
            created_at=now,
            updated_at=now,
        )
    )
    if keep_away(conn, clock, find(conn, id)):
        return
    # Under the rule that one stop covers one person. Otherwise the company is opted out as a whole.
    if somebody_left(conn, company):
        return set_state(conn, clock, id, "colleague_opted_out", "a colleague opted out")
    if chosen_by_the_owner is not None:
        remember(conn, clock, "prospect", id, chosen_by_the_owner, source="the owner's list", trust="untrusted")
        return set_state(conn, clock, id, "researched", "on the owner's list", fit=80)
    receive(conn, clock, "pipeline", f"added:{id}", "prospect_added", id, {"prospect": id})


def find(conn: Connection, id: str) -> Row | None:
    return conn.execute(select(prospects).where(prospects.c.id == id)).one_or_none()


def somebody_left(conn: Connection, company: str) -> bool:
    """Whether anybody at this company opted out. Then nobody there hears from us first, not even to follow up."""
    return conn.scalar(select(exists().where(prospects.c.company == company, prospects.c.state == "opted_out")))


def at_the_same_company(address: str):
    """The condition for prospects at the company that this address belongs to."""
    domain = address.strip().lower().rpartition("@")[2]
    return (prospects.c.domain == domain) & prospects.c.domain.not_in(SHARED_DOMAINS)


def set_state(
    conn: Connection,
    clock: Clock,
    id: str,
    state: str,
    reason: str | None = None,
    *,
    fit: int | None = None,
    only_from: tuple[str, ...] | None = None,
    not_from: tuple[str, ...] = (),
) -> None:
    """Move a prospect on. Nothing moves a prospect out of `opted_out`. The conditions are part of the update, so that
    two sends that end at the same moment cannot undo each other.
    """
    allowed = prospects.c.state.in_(only_from) if only_from else prospects.c.state.not_in(("opted_out", *not_from))
    values = {"state": state, "reason": reason, "updated_at": clock.now()} | ({} if fit is None else {"fit": fit})
    conn.execute(update(prospects).where(prospects.c.id == id, allowed).values(values))


def hold_company(conn: Connection, clock: Clock, company: str, reason: str) -> None:
    """A person looks first. Until then no agent starts anything with anybody there."""
    conn.execute(
        update(prospects)
        .where(prospects.c.company == company, prospects.c.state.in_(OPEN))
        .values(state="with_owner", reason=reason, updated_at=clock.now())
    )


def stop_contact(conn: Connection, clock: Clock, *, person: str, source: str) -> None:
    """One person's "stop" covers the whole company, whichever address it came from, unless the owner's entry says that
    it covers that person. Then nobody else there is written to first, and a colleague who writes to us is answered.
    """
    owner = the_owner(conn)
    if owner and owner.opt_out_covers == "person":
        return _stop_for_one(conn, clock, person.strip().lower(), source)
    companies = set(
        conn.scalars(
            select(prospects.c.company).where(
                at_the_same_company(person) | (prospects.c.email == person.strip().lower())
            )
        )
    )
    opt_out(conn, clock, person=person, source=source)
    for company in companies:
        opt_out(conn, clock, company=company, source=source)
    conn.execute(
        update(prospects)
        .where(prospects.c.company.in_(companies))
        .values(state="opted_out", reason=source, updated_at=clock.now())
    )
    conn.execute(
        update(commitments)
        .where(  # they asked for silence, and that comes before anything we promised
            commitments.c.state == "open",
            commitments.c.thread_key.in_(select(prospects.c.id).where(prospects.c.company.in_(companies))),
        )
        .values(state="cancelled")
    )


def _stop_for_one(conn: Connection, clock: Clock, person: str, source: str) -> None:
    opt_out(conn, clock, person=person, source=source)
    conn.execute(
        update(prospects)
        .where(prospects.c.email == person)
        .values(state="opted_out", reason=source, updated_at=clock.now())
    )
    companies = select(prospects.c.company).where(prospects.c.email == person).scalar_subquery()
    conn.execute(
        update(prospects)
        .where(
            or_(at_the_same_company(person), prospects.c.company.in_(companies)),
            prospects.c.state.in_(("new", "researched", "queued", "contacted")),
        )
        .values(state="colleague_opted_out", reason=source, updated_at=clock.now())
    )
    conn.execute(
        update(commitments)
        .where(
            commitments.c.state == "open",
            commitments.c.thread_key.in_(select(prospects.c.id).where(prospects.c.email == person)),
        )
        .values(state="cancelled")
    )
