"""The parts a recipe can name. Each one reads live, every time: there is no cache to go stale.

A section is trusted when its words come from the registry or from Tiller's own code. Everything that repeats words from
outside, including notes a model wrote about them, is data.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Row, func, select

from ..brief import limits_for
from ..db.tables import actions, commitments, events, prospects, runs
from ..memory import open_commitments, recall
from ..ports import Sources
from ..registry.reads import live, live_all, live_product, live_products, owner_decides_first
from ..schemas import Agent, Entry, Owner, Product


class NoProspect(LookupError):
    pass


@dataclass
class Desk:
    """What the sections of one step may read, and a record of what they did read."""

    conn: Connection | None
    agent: Agent
    event: dict
    now: datetime
    prospect: Row | None = None
    product: Product | None = None
    owner: Owner | None = None
    stamps: dict[str, str] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)  # ids for the trace, never text

    def stamped[E: Entry](self, entry: E) -> E:
        self.stamps[f"{entry.kind}/{entry.id}"] = entry.version
        return entry

    def the_product(self) -> Product:
        if self.product is None:
            raise NoProspect(f"{self.agent.id} needs a prospect whose product is live")
        return self.stamped(self.product)

    def the_prospect(self) -> Row:
        if self.prospect is None:
            raise NoProspect(f"{self.agent.id} needs a prospect")
        self.seen.append(f"prospect:{self.prospect.id}")
        return self.prospect


def open_desk(conn: Connection, agent: Agent, event: dict, now: datetime) -> Desk:
    desk = Desk(conn, agent, event, now)
    desk.stamped(agent)
    id = event["payload"].get("prospect") or event.get("thread_key")
    desk.prospect = conn.execute(select(prospects).where(prospects.c.id == id)).one_or_none()
    if desk.prospect:
        desk.product = live_product(conn, desk.prospect.product)
        desk.owner = live(conn, "owner", desk.product.owner) if desk.product else None
    desk.owner = desk.owner or next(iter(live_all(conn, "owner")), None)
    return desk


# Trusted


def _owner(desk: Desk):
    owner = desk.stamped(desk.owner)
    return {"name": owner.name}


def _tone(desk: Desk):
    return desk.stamped(desk.owner).tone


def _goal(desk: Desk):
    return desk.stamped(desk.owner).goal.model_dump(mode="json")


def _rules(desk: Desk):
    return [
        f"{rule.number}. {desk.stamped(rule).text}"
        for rule in sorted(live_all(desk.conn, "rule"), key=lambda r: r.number)
        if rule.id in desk.agent.rules
    ]


def _fit_signs(desk: Desk):
    return desk.the_product().fit_signs


def _offer(desk: Desk):
    product = desk.the_product()
    return {
        "offer": product.offer.model_dump(mode="json"),
        "pilot": product.pilot.model_dump(mode="json") if product.pilot else None,
    }


def _claims(desk: Desk):
    return {claim.id: claim.text for claim in desk.the_product().claims}


def _limits(desk: Desk):
    return desk.the_product().limits


def _catalogue(desk: Desk):
    """Everything this seller sells today, for an agent whose reader may ask for any of it."""
    desk.the_prospect()
    return {
        product.id: {
            "price": product.offer.model_dump(mode="json"),
            "pilot": product.pilot.model_dump(mode="json") if product.pilot else None,
            "claims": {claim.id: claim.text for claim in product.claims},
            "limits": product.limits,
        }
        for product in map(desk.stamped, live_products(desk.conn))
    }


def _owner_answers(desk: Desk):
    """What the owner's side told us when we asked."""
    return [note.text for note in recall(desk.conn, "business", "owner_answers", 50)]


def _orders(desk: Desk):
    return [
        {
            "product": row.payload["product"],
            "start_week": row.payload["start_week"],
            "status": "placed" if row.state == "sent" else "not placed yet",
        }
        for row in desk.conn.execute(
            select(actions)
            .where(
                actions.c.thread_key == desk.the_prospect().id,
                actions.c.kind == "order_pilot",
                actions.c.state.not_in(("refused", "voided")),
            )
            .order_by(actions.c.id)
        )
    ]


def _objections(desk: Desk):
    return [objection.model_dump() for objection in desk.the_product().objections]


def _first_template(desk: Desk):
    return desk.the_product().template("first-message").model_dump(include={"subject", "body"})


def _pipeline(desk: Desk):
    return {
        state: count
        for state, count in desk.conn.execute(
            select(prospects.c.state, func.count()).group_by(prospects.c.state).order_by(prospects.c.state)
        )
    }


def _risks(desk: Desk):
    def count(table, *where):
        return desk.conn.scalar(select(func.count()).select_from(table).where(*where))

    return {
        "failed_runs": count(runs, runs.c.state == "failed"),
        "sends_nobody_can_explain": count(actions, actions.c.state == "unknown"),
        "events_without_an_agent": count(events, events.c.state == "unrouted"),
        "open_promises": count(commitments, commitments.c.state == "open"),
    }


def _open_approvals(desk: Desk):
    return [
        {"action": row.id, "kind": row.kind, "since": row.updated_at.isoformat(timespec="minutes")}
        for row in desk.conn.execute(
            select(actions).where(actions.c.state == "waiting").order_by(actions.c.id).limit(20)
        )
    ]


def _brief(desk: Desk):
    return limits_for(desk.conn, desk.prospect)


def _promises(desk: Desk):
    return [
        {"promise": row.text, "due": row.due_at.date().isoformat() if row.due_at else None}
        for row in open_commitments(desk.conn, desk.the_prospect().id)
    ]


def _promise_due(desk: Desk):
    """Why the agent was woken, when nobody has just written."""
    return desk.event["payload"]["promised"] if desk.event["kind"] == "promise_due" else None


def _booked_call(desk: Desk):
    """Whether it is over is worked out here: told only the date, a model still wrote "raise it in your call" two days
    after.
    """
    starts = desk.conn.scalar(
        select(actions.c.payload["starts"].astext).where(
            actions.c.thread_key == desk.the_prospect().id, actions.c.kind == "book_call", actions.c.state == "sent"
        )
    )
    if starts is None:
        return None
    starts = datetime.fromisoformat(starts)
    return {
        "time": f"{starts:%A %d %B, %H:%M} (UTC{starts:%z})",
        "status": "still to come" if starts > desk.now else "over. Nothing can be raised in it any more",
    }


# Data


def _company(desk: Desk):
    who = desk.the_prospect()
    return {"company": who.company_name}


def _prospect(desk: Desk):
    who = desk.the_prospect()
    return {"first_name": who.first_name, "role": who.role, "company": who.company_name}


def _notes(desk: Desk):
    if "prospect" not in desk.agent.memory_scopes:
        raise PermissionError(f"{desk.agent.id} may not read prospect notes")
    notes = recall(desk.conn, "prospect", desk.the_prospect().id)
    desk.seen += [f"note:{note.id}" for note in notes]
    return [{"note": note.text, "source": note.source} for note in notes]


def _own_notes(desk: Desk):
    notes = recall(desk.conn, "own_work", desk.agent.id, limit=3)
    desk.seen += [f"note:{note.id}" for note in notes]
    return [note.text for note in notes]


def _ready(desk: Desk):
    """Who can be written to next. Only ids, scores and fit: the lead does not read messages."""
    rows = desk.conn.execute(
        select(prospects)
        .where(prospects.c.state == "researched")
        .order_by(prospects.c.fit.desc().nulls_last(), prospects.c.id)
        .limit(20)
    ).all()
    rows = [row for row in rows if not owner_decides_first(desk.conn, row)]
    desk.seen += [f"prospect:{row.id}" for row in rows]
    return [{"id": row.id, "fit": row.fit, "why": row.reason} for row in rows]


def _everyone(desk: Desk):
    """The whole pipeline with its notes. No agent of the registry has this; the single agent of the comparison does."""
    return [
        {
            "id": row.id,
            "first_name": row.first_name,
            "company": row.company_name,
            "state": row.state,
            "notes": [note.text for note in recall(desk.conn, "prospect", row.id, limit=5)],
        }
        for row in desk.conn.execute(select(prospects).order_by(prospects.c.id)).all()
    ]


def _signed_terms(desk: Desk):
    payload = desk.event["payload"]
    return {key: payload[key] for key in ("contract_id", "price_usd", "scope") if key in payload}


@dataclass(frozen=True)
class Section:
    read: Callable[..., Any]
    trusted: bool = True


FROM_RECORDS: dict[str, Section] = {
    "owner": Section(_owner),
    "tone": Section(_tone),
    "goal": Section(_goal),
    "rules": Section(_rules),
    "fit_signs": Section(_fit_signs),
    "offer": Section(_offer),
    "claims": Section(_claims),
    "limits": Section(_limits),
    "objections": Section(_objections),
    "first_template": Section(_first_template),
    "pipeline": Section(_pipeline),
    "risks": Section(_risks),
    "open_approvals": Section(_open_approvals),
    "promises_we_made": Section(_promises, trusted=False),
    "promise_due": Section(_promise_due, trusted=False),
    "booked_call": Section(_booked_call),
    "limits_of_this_market": Section(_brief),
    "company": Section(_company, trusted=False),
    "prospect": Section(_prospect, trusted=False),
    "prospect_notes": Section(_notes, trusted=False),
    "own_notes": Section(_own_notes, trusted=False),
    "ready_prospects": Section(_ready, trusted=False),
    "signed_terms": Section(_signed_terms, trusted=False),
    "everyone": Section(_everyone, trusted=False),
    "catalogue": Section(_catalogue),
    "owner_answers": Section(_owner_answers),
    "placed_orders": Section(_orders),
}


# From outside. These calls take time, so no database transaction is open while they run.


def _company_facts(desk: Desk, sources: Sources):
    return sources.companies.public_facts(desk.the_prospect().company)


def _free_slots(desk: Desk, sources: Sources):
    return {slot.id: f"{slot.starts:%A %d %B %H:%M} (UTC{slot.starts:%z})" for slot in sources.calendar.free_slots()}


FROM_OUTSIDE: dict[str, Section] = {
    "company_facts": Section(_company_facts, trusted=False),
    "free_slots": Section(_free_slots),
}
THREAD = "thread"  # the assembler builds this one last, from what is left of the budget
SECTIONS = {*FROM_RECORDS, *FROM_OUTSIDE, THREAD}


def messages(conn: Connection, prospect: str) -> list[dict]:
    """The thread as it really went: what arrived, and what was sent."""
    senders = {"message_received": "them", "message_from_colleague": "somebody else at their company"}
    theirs = [
        (row.received_at, {"id": row.id, "from": senders[row.kind], "text": row.payload["text"]})
        for row in conn.execute(select(events).where(events.c.thread_key == prospect, events.c.kind.in_(senders)))
    ]
    ours = [
        (row.updated_at, {"from": "us", "text": row.payload["body"]})
        for row in conn.execute(
            select(actions).where(
                actions.c.thread_key == prospect, actions.c.kind == "send_message", actions.c.state == "sent"
            )
        )
    ]
    ordered = sorted(theirs + ours, key=lambda item: item[0])
    return [{**message, "at": at.isoformat(timespec="minutes")} for at, message in ordered]


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
