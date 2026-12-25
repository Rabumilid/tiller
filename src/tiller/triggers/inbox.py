"""Mail that arrives. A clear "stop" takes effect here, before any agent or model reads the message."""

import hashlib
import re

from sqlalchemy import Connection, select

from ..clock import Clock
from ..db.tables import prospects
from ..prospects import at_the_same_company, set_state, stop_contact
from ..registry.reads import the_owner
from .events import receive

# "Rachel opted out" is about somebody else, so only a stop of the writer counts here.
# "Our desk must stop sending refunds twice" is about their work. The agent reads what is not clear here, and can record
# a stop.
_THEIR_CUSTOMERS = (
    r"(?! (?:(?:our|the|a|all|any) )?(?:customers?|clients?|members?|subscribers?|buyers?|users?|people)\b)"
)
_TO_US = (
    r"(?=\s*(?:$|[.,;:!?)]|(?:to )?(?:me|us|my|our)\b|(?:this|these|those|here|now|please|and|or|any"
    r" ?(?:more|thing|one|body)?|e-?mails?"
    r"|mails?|messages?|letters?|newsletters?|offers?|so many|all of|them\s*(?:$|[.!]))))"
)
_STOP = re.compile(
    r"\bunsubscribe\b|\bopt(?:ing)?[- ]?(?:me |us )?out\b|\b(?:i|we)(?:['’]ve| have| had)?(?: \w+)? opted[- ]out\b"
    r"|\b(?:me|us|myself|ourselves|my team|our team)(?: as| to be)? opted[- ]out\b|^\s*opted[- ]out\s*[.!]*\s*$|"
    r"\bremove (?:me|us|my|our)\b|\btake (?:me|us) off\b"
    rf"|\bstop (?:e-?mailing|mailing|contacting|messaging)\b{_THEIR_CUSTOMERS}|\bstop"
    rf" (?:writing|sending)\b{_TO_US}{_THEIR_CUSTOMERS}"
    r"|\bleave (?:me|us) alone\b"
    r"|\b(?:do not|don['’]?t|never) (?:contact|e-?mail|mail|write(?: to)?|message) (?:me|us|anyone|anybody)\b"
    r"|\bno(?: one|body)\b.{0,60}\b(?:contacted|written to|e-?mailed)\b|^\s*stop\s*[.!]*\s*$",
    re.I | re.M,
)
_QUOTE = re.compile(r"^(?:On .{0,200}wrote:|-{2,} ?(?:Original|Forwarded) message ?-{2,}|From: .+)\s*$", re.I | re.M)


def new_text(body: str) -> str:
    """The message without what it quotes, so that our own words do not count as theirs."""
    if quote := _QUOTE.search(body):
        body = body[: quote.start()]
    return "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">")).strip()


def asks_to_stop(text: str) -> bool:
    return _STOP.search(text) is not None


def receive_mail(conn: Connection, clock: Clock, *, id: str, sender: str, subject: str, body: str) -> bool:
    """Save one message. Returns False when it arrived before."""
    sender, text = sender.strip().lower(), new_text(body)
    prospect = conn.execute(select(prospects.c.id).where(prospects.c.email == sender)).scalar()
    colleague = (
        None
        if prospect
        else conn.execute(
            select(prospects.c.id).where(at_the_same_company(sender)).order_by(prospects.c.id).limit(1)
        ).scalar()
    )
    if prospect:
        kind, thread = "message_received", prospect
    elif colleague:  # it may be a "stop" in words that no pattern knows, so an agent reads it, and never answers it
        kind, thread = "message_from_colleague", colleague
    else:  # nobody we wrote to: it stays in the table for a person, and no agent answers it
        kind, thread = "message_from_stranger", f"stranger:{hashlib.sha256(sender.encode()).hexdigest()[:16]}"
    if not receive(conn, clock, "mail", id, kind, thread, {"from": sender, "subject": subject, "text": text}):
        return False
    if asks_to_stop(f"{subject}\n{text}" if not subject.lower().startswith("re:") else text):
        stop_contact(conn, clock, person=sender, source=f"mail:{id}")
    elif prospect:
        owner = the_owner(conn)
        again = ("with_owner",) if owner and owner.answers_after_handoff else ()
        set_state(
            conn,
            clock,
            prospect,
            "in_conversation",
            only_from=(
                "new",
                "researched",
                "queued",
                "contacted",
                "declined",
                "no_answer",
                "colleague_opted_out",
                *again,
            ),
        )
    return True
