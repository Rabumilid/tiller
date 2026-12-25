"""Opt-outs are kept as hashes, so that forgetting a person does not forget their wish."""

import hashlib

from sqlalchemy import Connection, or_, select
from sqlalchemy.dialects.postgresql import insert

from ..clock import Clock
from ..db.tables import suppressions


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _person(email: str) -> str:
    """The same mailbox, whatever the capitals or the +tag."""
    name, _, domain = email.strip().lower().rpartition("@")
    return _hash(f"{name.split('+')[0]}@{domain}")


def _company(company: str) -> str:
    return _hash(company.strip().lower())


def opt_out(
    conn: Connection, clock: Clock, *, person: str | None = None, company: str | None = None, source: str
) -> None:
    if not (person or company):
        raise ValueError("an opt-out names a person or a company")
    rows = [("person", _person(person))] if person else []
    rows += [("company", _company(company))] if company else []
    for kind, key in rows:
        conn.execute(
            insert(suppressions)
            .values(kind=kind, key_hash=key, source=source, created_at=clock.now())
            .on_conflict_do_nothing()
        )


def opted_out(conn: Connection, *, person: str | None, company: str) -> bool:
    match = (suppressions.c.kind == "company") & (suppressions.c.key_hash == _company(company))
    if person:
        match = or_(match, (suppressions.c.kind == "person") & (suppressions.c.key_hash == _person(person)))
    return conn.scalar(select(suppressions.c.kind).where(match).limit(1)) is not None
