"""What the seller's customer list must say, worked out from Tiller's own records.

Nobody writes to the list directly. Whatever moves a prospect, this compares both and writes down what is missing, once.
After a crash it finds the same difference again.
"""

from sqlalchemy import Connection, Row, exists, select

from ..clock import Clock
from ..db.tables import actions, events, prospects, runs
from ..effects import propose
from ..registry.reads import live
from ..schemas import RecordContact, RecordOptOut, Tier, UpdateLead

STAGES = {
    "contacted": "contacted",
    "in_conversation": "qualified",
    "call_booked": "call_booked",
    "with_owner": "handed_to_owner",
    "declined": "declined",
    "opted_out": "opted_out",
}
REASONS = {
    "contacted": "We wrote to them first, by mail.",
    "qualified": "They wrote to us and we answered.",
    "call_booked": "They asked for a call, and it is in the calendar.",
    "opted_out": "They asked us not to write to them again.",
}
EARLY = ("contacted", "qualified")  # a lead that got further, or has an end, never goes back to these


def write_down(conn: Connection, clock: Clock) -> bool:
    """Propose what is missing on the list. Returns False when nothing is."""
    found = owed(conn)
    for action in found:
        propose(conn, clock, action, Tier.ACT, thread_key=action.prospect)
    return bool(found)


def owed(conn: Connection, company: str | None = None) -> list[RecordOptOut | RecordContact | UpdateLead]:
    rows = conn.execute(
        select(prospects)
        .where(prospects.c.company == company if company else True)
        .order_by(prospects.c.company, prospects.c.updated_at, prospects.c.id)
    ).all()
    rule = live(conn, "rule", "opt-outs")
    stamps = {"rule/opt-outs": rule.version} if rule else {"rule/none": "0.0.0"}
    leads: dict[str, list[Row]] = {}
    for row in rows:
        leads.setdefault(row.company, []).append(row)
    found = []
    for lead, people in leads.items():
        gone = [who for who in people if who.state == "opted_out"]
        found += [
            RecordOptOut(company=lead, stamps=stamps, prospect=who.id, reason=REASONS["opted_out"])
            for who in gone
            if not _done(conn, "record_opt_out", who.id)
        ]
        if gone:
            found += [
                RecordContact(
                    company=lead,
                    stamps=stamps,
                    prospect=who.id,
                    note=(
                        f"{who.first_name} wrote to us on their own. A colleague there opted out, so only"
                        f" {who.first_name} is answered."
                    ),
                )
                for who in people
                if who.state != "opted_out" and _wrote(conn, who.id) and not _done(conn, "record_contact", who.id)
            ]
        if update := _stage(conn, lead, people, stamps):
            found.append(update)
    return found


def _stage(conn: Connection, lead: str, people: list[Row], stamps: dict[str, str]) -> UpdateLead | None:
    if any(who.state == "pilot_ordered" for who in people) or conn.scalar(
        select(
            exists().where(
                actions.c.kind == "order_pilot",
                actions.c.payload["company"].astext == lead,
                actions.c.state.in_(("approved", "sending", "sent")),
            )
        )
    ):
        return None  # the order itself moves the lead, and nothing moves it back
    rows = conn.execute(
        select(actions.c.payload["stage"].astext.label("stage"), actions.c.state)
        .where(
            actions.c.kind == "update_lead", actions.c.payload["company"].astext == lead, actions.c.state != "voided"
        )
        .order_by(actions.c.id)
    ).all()
    if any(row.state in ("approved", "sending") for row in rows):
        return None  # one after the other, for the list checks the order of the stages
    before = [row.stage for row in rows]
    last = before[-1] if before else None
    settled = [who for who in people if who.state in STAGES and (who.state == "opted_out" or not _busy(conn, who.id))]
    if not settled:
        return None
    # Somebody who still talks to us says more about the lead than a colleague who left.
    who = next((one for one in reversed(settled) if one.state != "opted_out"), settled[-1])
    stage = STAGES[who.state]
    if stage == last:
        return None
    if stage in EARLY and last not in (None, "contacted"):
        return None
    if stage == "call_booked" and last is None:
        stage = "qualified"  # the list takes no booking from a lead that nobody was in touch with
    reason = (
        who.reason
        if stage in ("handed_to_owner", "declined") and who.reason
        else REASONS.get(stage, "They said no to the offer.")
    )
    return UpdateLead(
        company=lead, stamps=stamps, prospect=who.id, number=len(before) + 1, stage=stage, reason=reason[:2000]
    )


def _done(conn: Connection, kind: str, prospect: str) -> bool:
    return conn.scalar(select(exists().where(actions.c.kind == kind, actions.c.payload["prospect"].astext == prospect)))


def _wrote(conn: Connection, prospect: str) -> bool:
    return conn.scalar(select(exists().where(events.c.thread_key == prospect, events.c.kind == "message_received")))


def _busy(conn: Connection, thread: str) -> bool:
    """An agent is still on it, so the stage may change in a moment."""
    return (
        conn.scalar(select(exists().where(runs.c.thread_key == thread, runs.c.state.in_(("queued", "running")))))
        or conn.scalar(select(exists().where(events.c.thread_key == thread, events.c.state == "new")))
        or conn.scalar(
            select(
                exists().where(
                    actions.c.thread_key == thread,
                    actions.c.state.in_(("approved", "sending")),  # what waits for the owner may wait for days
                    actions.c.kind.in_(("send_message", "book_call", "order_pilot")),
                )
            )
        )
    )
