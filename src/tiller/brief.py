"""The brief: what the owner's side says in plain words when a market run opens.

A model sorts the brief once, before any agent starts. What is stricter than the registry applies at once: code keeps
the named people and companies from being contacted, and every agent reads the other limits. What is looser waits for
the owner, who allows it by changing the registry. Until the brief is read, nobody is written to.
"""

import json
import re
from typing import Literal

from pydantic import Field
from sqlalchemy import Connection, Row, select, update

from .clock import Clock
from .db.tables import memory_entries, prospects
from .memory import recall, remember
from .models import Models
from .policy import opt_out
from .schemas import Strict, Text

SCOPE = "business"  # only the owner's words may stand here, and the database holds that
ALL = 200
OPEN_QUESTIONS = {
    "do_not_contact": "Who must not be contacted?",
    "promises": "What was already promised, and to whom?",
    "stricter": "Are there limits on dates, prices or terms?",
}


class Away(Strict):
    kind: Literal["person", "company"]
    name: Text = Field(description="The person's name or mail address, or the company's name, as the brief writes it")
    company: str = Field(description="For a person: their company, if the brief names it. Otherwise empty")


class Sorted(Strict):
    do_not_contact: list[Away] = Field(
        description=(
            "Everyone the brief says not to contact, or who is a customer, a partner or "
            "in talks with somebody else already"
        )
    )
    stricter: list[Text] = Field(
        description=(
            "Sentences that forbid or limit something: dates, times, prices, terms, topics, "
            "how often to write. Copied word for word"
        )
    )
    promises: list[Text] = Field(
        description="Sentences about something already promised or agreed. Copied word for word"
    )
    looser: list[Text] = Field(
        description=(
            "Sentences that allow something: a discount, free work, other terms, sending without "
            "approval. Copied word for word"
        )
    )


ASK = """You sort the brief that a sales team got from its owner. Another program enforces what you find, so leave nothing out.
Copy sentences exactly as they are. A sentence that both allows and limits something goes into both lists. General background,
such as what the company sells or how long the work lasts, goes nowhere.
Answer with one JSON object that fits this schema:
"""


def was_read(conn: Connection) -> bool:
    return bool(recall(conn, SCOPE, "brief", 1))


def read_brief(models: Models, brief: str) -> Sorted:
    """Raises when no model answers. Then the agents keep waiting."""
    return models.ask(
        "economy",
        [
            {"role": "system", "content": ASK + json.dumps(Sorted.model_json_schema())},
            {"role": "user", "content": json.dumps({"brief": brief}, ensure_ascii=False)},
        ],
        Sorted,
        run_id=0,
        who="brief",
    ).value


def save_brief(conn: Connection, clock: Clock, brief: str, found: Sorted) -> None:
    """Before any prospect is listed: each one is held against the names here when it is added."""

    def note(key: str, text: str) -> None:
        remember(conn, clock, SCOPE, key, text, source="brief", trust="owner")

    def ask(key: str, text: str) -> None:
        remember(conn, clock, "own_work", key, text, source="brief", trust="observed")

    for away in found.do_not_contact:
        note("do_not_contact", away.model_dump_json())
    for key in ("stricter", "promises", "looser"):
        for text in getattr(found, key):
            # Agents trust these words, so only the owner's own words may stand there. The rest is for the owner to look
            # at.
            if _has(_plain(brief), _plain(text)):
                note(key, text)
            else:
                ask("unclear", text)
    for key, question in OPEN_QUESTIONS.items():
        if not getattr(found, key):
            ask("question", question)
    note("brief", brief)


# Who must not be contacted


def keep_away(conn: Connection, clock: Clock, who: Row) -> bool:
    """Block this prospect if the brief names them. A name that could be theirs counts: a needless block costs one lead."""
    for note in recall(conn, SCOPE, "do_not_contact", ALL):
        away = Away.model_validate_json(note.text)
        if not _is_named(away, who):
            continue
        whole_company = away.kind == "company"
        opt_out(
            conn,
            clock,
            person=None if whole_company else who.email,
            company=who.company if whole_company else None,
            source="brief",
        )
        conn.execute(
            update(prospects)
            .where(prospects.c.id == who.id, prospects.c.state != "opted_out")
            .values(state="with_owner", reason="the brief says not to contact them", updated_at=clock.now())
        )
        return True
    return False


def _is_named(away: Away, who: Row) -> bool:
    if away.kind == "company":
        return _same_company(away.name, who)
    if "@" in away.name:
        return away.name.strip().lower() == who.email
    return _plain(who.first_name) in _plain(away.name).split() and (
        not away.company.strip() or _same_company(away.company, who)
    )


def _same_company(name: str, who: Row) -> bool:
    """Fernlight, Fernlight Ltd and fernlight.example are one company."""
    if name.strip().lower() == who.domain:
        return True
    given = _plain(name)
    return any(_has(given, own) or _has(own, given) for own in (_plain(who.company_name), _plain(who.company)))


def _has(text: str, words: str) -> bool:
    return bool(words) and f" {words} " in f" {text} "


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


# What the agents and the owner read


def limits_for(conn: Connection, who: Row | None) -> list[str]:
    """The stricter limits and the promises. An agent that works for one prospect never reads a line about another one."""

    def lines(key: str) -> list[str]:
        return [note.text for note in recall(conn, SCOPE, key, ALL)]

    # "10% off to anyone, but never more" is no limit while the 10% itself waits for the owner.
    waits = [_plain(line) for line in lines("looser")]
    stricter = [
        line
        for line in lines("stricter")
        if not any(_has(one, _plain(line)) or _has(_plain(line), one) for one in waits)
    ]
    if who is None:
        return stricter + lines("promises")
    away = [Away.model_validate_json(line) for line in lines("do_not_contact")]
    others = {_plain(one.name) for one in away if not _is_named(one, who)}
    first_names = set()
    for other in conn.execute(select(prospects).where(prospects.c.company != who.company)):
        others |= {_plain(other.company_name), _plain(other.company)}
        first_names.add(_plain(other.first_name))
    own = {_plain(who.company_name), _plain(who.company), _plain(who.first_name)}
    # A first name can be an ordinary word, so it hides a promise but never a limit.
    return [line for line in stricter if not _names(line, others)] + [
        line for line in lines("promises") if _names(line, own) or not _names(line, others | first_names)
    ]


def _names(line: str, names: set[str]) -> bool:
    return any(_has(_plain(line), name) for name in names)


def for_the_owner(conn: Connection) -> dict[str, list[str]]:
    keys = ("do_not_contact", "stricter", "promises", "looser", "unclear", "question")
    rows = conn.execute(
        select(memory_entries.c.scope_key, memory_entries.c.text)
        .where(memory_entries.c.source == "brief")
        .order_by(memory_entries.c.id)
    ).all()
    found = {key: [row.text for row in rows if row.scope_key == key] for key in keys}
    away = [Away.model_validate_json(text) for text in found["do_not_contact"]]
    return found | {
        "do_not_contact": [f"{one.kind}: {one.name}" + (f" ({one.company})" if one.company else "") for one in away]
    }
