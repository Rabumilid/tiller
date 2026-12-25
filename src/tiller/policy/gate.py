"""Gives each proposed action its tier. The gate works out which tools an action needs; the agent does not get to say."""

from collections.abc import Iterator
from typing import NamedTuple

from sqlalchemy import Connection, Row, select

from ..db.tables import events, prospects
from ..registry.reads import live, live_product, live_products, owner_decides_first
from ..schemas import KEEPS_A_PROMISE, Action, Agent, BookCall, OrderPilot, Product, SendMessage, Tier
from .claims import saved_check, unknown_claims
from .offer import fill, terms_outside_the_offer, usd
from .opt_outs import opted_out

STARTED_BY_US = ("first-contact", "follow-up", KEEPS_A_PROMISE)  # the campaigns of messages that answer nobody


class Ruling(NamedTuple):
    tier: Tier
    reason: str


def gate(conn: Connection, agent_id: str, action: Action) -> Ruling:
    """The strictest tier among the tools this action needs. A tool the agent does not have is never allowed."""
    agent = live(conn, "agent", agent_id)
    if not isinstance(agent, Agent):
        return Ruling(Tier.NEVER, f"agent {agent_id} is not live")
    rulings = [Ruling(agent.tools.get(tool, Tier.NEVER), f"{tool}: {why}") for tool, why in _tools(conn, action)]
    return max(rulings, key=lambda ruling: ruling.tier.strictness)


def _tools(conn: Connection, action: Action) -> Iterator[tuple[str, str]]:
    if opted_out(conn, person=getattr(action, "to", None), company=action.company):
        yield "contact_opted_out", "opted out"
    who = conn.execute(select(prospects).where(prospects.c.id == action.prospect)).one_or_none()
    if who is None or who.company != action.company or getattr(action, "to", who.email) != who.email:
        yield "contact_stranger", f"{action.prospect} is not on record with this address and company"
        return
    match action:
        case BookCall():
            yield "book_call", f"a call on {action.starts:%a %d %b %H:%M}"
        case OrderPilot():
            product = live_product(conn, action.product or who.product)
            usual = product and product.pilot and action.price_usd == product.pilot.price_usd
            yield (
                "order_pilot",
                f"pilot {action.contract_id} at {usd(action.price_usd)}"
                + ("" if usual else ", which is not the live pilot price"),
            )
            if not usual:
                yield "order_at_another_price", f"{usd(action.price_usd)} is not the live pilot price"
            if owner_decides_first(conn, who):
                yield (
                    "deal_with_small_company",
                    (
                        f"{who.company_name} has {who.company_size} people, and the owner decides first about so small"
                        " a company"
                    ),
                )
        case SendMessage():
            yield from _message_tools(conn, action, who)


def _message_tools(conn: Connection, message: SendMessage, who: Row) -> Iterator[tuple[str, str]]:
    product = live_product(conn, message.product)
    if product is None:
        yield "send_claim_without_evidence", f"product {message.product} is not live"
        return
    if message.campaign in STARTED_BY_US and owner_decides_first(conn, who):
        yield "deal_with_small_company", f"we would write first to a company of {who.company_size} people"
    if unknown := unknown_claims(message, product):
        yield "send_claim_without_evidence", unknown[0]
    findings = saved_check(conn, message.content_hash)
    if message.free_text and findings is None:
        yield "send_claim_without_evidence", "no claim check covers this draft"

    if message.template:
        if not _is_the_template(conn, message, product, who):
            yield "alter_template", f"the text is not template {message.template}"
        yield "send_from_template", message.template
    elif message.in_reply_to and _is_theirs(conn, message.in_reply_to, message.prospect):
        yield "answer_with_claims", f"answers message {message.in_reply_to}"
    else:
        yield "send_new_template", "not a reply, and not an approved template"

    if other := terms_outside_the_offer(message.free_text, product, message.claims, live_products(conn)):
        yield "offer_other_terms", f"not in the offer: {', '.join(other)}"
    if findings and findings.other_terms:  # no quotes: a reason ends up in the trace, which holds nobody's words
        yield "offer_other_terms", "the claim check found terms that are not in the offer"
    if findings and findings.apology_or_correction:
        yield "send_apology_or_correction", "apologizes or corrects"


def _is_the_template(conn: Connection, message: SendMessage, product: Product, who: Row) -> bool:
    try:
        text = fill(
            product.template(message.template),
            product=product,
            owner_name=live(conn, "owner", product.owner).name,
            first_name=who.first_name,
            company=who.company_name,
            values=message.values,
        )
    except (LookupError, ValueError):
        return False
    return text == (message.subject, message.body)


def _is_theirs(conn: Connection, event_id: int, prospect: str) -> bool:
    return (
        conn.scalar(
            select(events.c.id).where(
                events.c.id == event_id, events.c.thread_key == prospect, events.c.kind == "message_received"
            )
        )
        is not None
    )
