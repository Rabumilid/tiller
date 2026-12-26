"""Forget a person: their notes, messages and address go, and only a hash of the address stays, so that nobody writes again.

A forgotten person is not a "stop" for their colleagues. Their row stays, without anything that names them, because the ids
of what was sent point to it.
"""

import hashlib
import re
from typing import Any

from sqlalchemy import Connection, Text, cast, delete, func, or_, select, update

from ..clock import Clock
from ..db.tables import actions, claim_checks, commitments, events, memory_entries, prospects, runs, steps
from ..policy.authority import require_owner
from ..policy.opt_outs import opt_out
from ..trace import trace

GONE = "[forgotten]"
UNSETTLED = ("proposed", "approved", "sending", "unknown")
# What code needs to read an old row again. None of these holds a person's words, name or address.
KEPT = {
    "kind", "company", "prospect", "product", "campaign", "step", "template", "claims", "stamps", "in_reply_to", "slot",
    "starts", "due", "contract_id", "price_usd", "start_week", "stage", "for_agent", "origin", "action_id", "intent_key",
    "lead_id", "product_id", "promise", "outcome", "state",
}  # fmt: skip


def _blank(value: Any, key: str | None = None) -> Any:
    if key in KEPT:
        return value
    if isinstance(value, dict):
        return {name: _blank(inner, name) for name, inner in value.items()}
    if isinstance(value, list):
        return [_blank(inner) for inner in value]
    if isinstance(value, str):
        return "forgotten@forgotten.invalid" if re.fullmatch(r"[^@\s]+@[^@\s]+", value) else GONE
    return value


def forget(conn: Connection, clock: Clock, prospect: str, *, by: str) -> dict[str, int]:
    """Returns how many rows of each kind were emptied. Refuses while a send to them is unsettled or an agent is at work."""
    require_owner(conn, by)
    who = conn.execute(select(prospects).where(prospects.c.id == prospect).with_for_update()).one_or_none()
    if who is None:
        raise ValueError(f"there is no prospect {prospect}")
    if who.first_name == GONE:
        raise ValueError(f"{prospect} was forgotten before")
    theirs = or_(actions.c.thread_key == prospect, actions.c.payload["prospect"].astext == prospect)
    if conn.scalar(select(func.count()).select_from(actions).where(theirs, actions.c.state.in_(UNSETTLED))):
        raise ValueError(f"a send to {prospect} is not settled yet; look at `waiting`, or try again in a minute")

    def names_them(column):
        text = cast(column, Text)
        return or_(func.strpos(func.lower(text), who.email) > 0, text.op("~*")(rf"\m{re.escape(who.first_name)}\M"))

    their_runs = select(runs.c.id).where(runs.c.thread_key == prospect)
    told_in = select(steps.c.run_id).where(names_them(steps.c.output))
    if conn.scalar(
        select(func.count())
        .select_from(runs)
        .where(runs.c.state.in_(("queued", "running")), or_(runs.c.id.in_(their_runs), runs.c.id.in_(told_in)))
    ):
        raise ValueError(f"an agent is at work on something about {prospect}; try again in a minute")

    opt_out(conn, clock, person=who.email, source="asked to be forgotten")
    conn.execute(
        update(actions)
        .where(theirs, actions.c.state == "waiting")
        .values(state="voided", reason="they asked to be forgotten", updated_at=clock.now())
    )
    emptied = {}
    for table, column, condition in (
        (events, events.c.payload, or_(events.c.thread_key == prospect, names_them(events.c.payload))),
        (actions, actions.c.payload, or_(theirs, names_them(actions.c.payload))),
        (steps, steps.c.output, or_(steps.c.run_id.in_(their_runs), names_them(steps.c.output))),
    ):
        rows = conn.execute(select(*table.primary_key.columns, column).where(condition)).all()
        for *key, value in rows:
            same_row = [part == found for part, found in zip(table.primary_key.columns, key, strict=True)]
            conn.execute(update(table).where(*same_row).values({column.name: _blank(value)}))
        emptied[table.name] = len(rows)
    checked = select(actions.c.content_hash).where(theirs)
    conn.execute(
        update(claim_checks)
        .where(or_(claim_checks.c.content_hash.in_(checked), names_them(claim_checks.c.findings)))
        .values(findings={"claims": [], "other_terms": [], "apology_or_correction": False})
    )
    conn.execute(update(actions).where(theirs, actions.c.reason.is_not(None)).values(reason=GONE))
    emptied["notes"] = conn.execute(
        delete(memory_entries).where(
            or_(
                (memory_entries.c.scope == "prospect") & (memory_entries.c.scope_key == prospect),
                (memory_entries.c.scope == "own_work") & names_them(memory_entries.c.text),
            )
        )
    ).rowcount
    emptied["promises"] = conn.execute(
        update(commitments).where(commitments.c.thread_key == prospect).values(text=GONE)
    ).rowcount
    conn.execute(
        update(commitments)
        .where(commitments.c.thread_key == prospect, commitments.c.state == "open")
        .values(state="cancelled")
    )
    conn.execute(
        update(prospects)
        .where(prospects.c.id == prospect)
        .values(
            first_name=GONE,
            role=GONE,
            email=f"{hashlib.sha256(who.email.encode()).hexdigest()[:16]}@forgotten.invalid",
            state="opted_out",
            reason="they asked to be forgotten",
            updated_at=clock.now(),
        )
    )
    trace(conn, clock, "person.forgotten", reason=f"{prospect}, by {by}")
    return emptied
