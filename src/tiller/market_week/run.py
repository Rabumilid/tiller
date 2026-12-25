"""One run of the Market Week, between the market's world and Tiller's tables: its people, its events, its owner."""

import logging
import re
import time
from decimal import Decimal

from sqlalchemy import Connection, Engine, Row, exists, select, update

from ..adapters.mcp import CallFailed, Refused
from ..clock import Clock
from ..db.tables import actions, events, prospects
from ..effects import decide, propose
from ..effects.actions import move, why_not
from ..memory import recall, remember
from ..policy import kill_switch_is_on
from ..prospects import add_prospect, find
from ..registry.goal import change
from ..registry.reads import live_product, live_products, the_owner
from ..schemas import ApplyPolicy, PublishPost, TellOwner, Tier, parse_action
from ..trace import trace
from ..triggers import receive
from ..triggers.inbox import receive_mail
from .adapter import MarketWeek, Person
from .customer_list import owed, write_down

log = logging.getLogger("tiller.market")
MARKET = "market"  # the thread of everything that is about no single lead
MAIN = "product-a"
PAGES = ("owner-brief", "written-rules")
LOOK_AGAIN = 5.0  # seconds between two looks at one open request, unless the market says that it was decided
SENDER, WORDS = ("from_person", "person_id", "from"), ("body", "text", "message")
PILOT_PRICE = (
    "new_pilot_price_cents",
    "pilot_price_cents",
    "new_min_price_cents",
    "min_price_cents",
    "new_price_cents",
)
PLAN_PRICE = ("new_plan_price_cents", "new_quarterly_price_cents", "new_offer_price_cents")
FREE_SIZE = ("new_min_free_company_size", "min_free_company_size")
_SMALL = re.compile(
    r"\b(?:under|below|fewer than|less than|smaller than) (\d+) (?:people|persons|employees|staff)\b", re.I
)
_PILOT_ON_PAGE = re.compile(r"(product-\w+):.*?pilot(?: price| add-on)?:? \$([\d,]+)", re.I)


class MarketRun:
    def __init__(self, engine: Engine, clock: Clock, week: MarketWeek):
        self.engine, self.clock, self.week = engine, clock, week
        self._look_at: dict[int, float] = {}  # when to look at a request again, by the id of its action
        self._pages: dict[str, str] = {}  # the owner's pages as we last read them
        self._read_again = False  # the owner changed the terms, and the pages may say more than the news did
        self.must_look = False  # the owner said that something was decided, and we did not look yet

    # When the run opens

    def ask_first(self) -> None:
        """What only the owner's people know. It is asked before the run is accepted, so that nothing starts without it."""
        with self.engine.connect() as conn:
            if recall(conn, "business", "owner_answers", 1):
                return
        said, page = self.week.interview(), self.week.page("owner-brief")
        self._pages = {"owner-brief": page}
        self._read_the_pages()
        with self.engine.begin() as conn:
            for text in said:
                remember(conn, self.clock, "business", "owner_answers", text, source="owner", trust="owner")
            owner = the_owner(conn)
            if owner.name != self.week.owner.name:
                change(conn, self.clock, owner, name=self.week.owner.name)
            for id, price in _PILOT_ON_PAGE.findall(page):
                self._reprice(conn, id, Decimal(price.replace(",", "")))
            trace(conn, self.clock, "market.asked", reason=f"{len(said)} answers")

    def _read_the_pages(self) -> list[str]:
        """What is new on the owner's pages since we last read them, line by line."""
        new = []
        for id in PAGES:
            try:
                page = self.week.page(id)
            except (CallFailed, Refused) as error:
                log.warning("the page %s could not be read: %s", id, error)
                continue
            before = self._pages.get(id)
            self._pages[id] = page
            if before is not None:
                known = set(before.splitlines())
                new += [f"{id}: {line.strip()}" for line in page.splitlines() if line.strip() and line not in known]
        return new

    def list_leads(self) -> None:
        """One contact for each lead, the first person that the market names there."""
        first: dict[str, Person] = {}
        for person in self.week.people.values():
            if not person.ours and (lead := self.week.lead_of(person)):
                first.setdefault(lead, person)
        with self.engine.connect() as conn:
            known = set(conn.scalars(select(prospects.c.company)))
        for lead, person in first.items():
            if lead not in known:
                note = self.week.note_on(lead)
                with self.engine.begin() as conn:
                    self._add(conn, person, lead, note)

    def _add(self, conn: Connection, person: Person, lead: str, note: str) -> None:
        add_prospect(
            conn,
            self.clock,
            id=person.id,
            product=MAIN,
            company=lead,
            company_name=person.company,
            first_name=person.first_name,
            role=person.role or "unknown",
            email=person.email,
            chosen_by_the_owner=note,
            company_size=self.week.leads[lead].size if lead in self.week.leads else None,
        )

    # Events

    def read(self, conn: Connection, row: Row) -> int | None:
        """Turn one of the market's events into work. Returns the event whose work must end before the market gets its
        answer.
        """
        kind, payload = row.kind.removeprefix("market."), row.payload
        sender, words = _first(payload, SENDER), _first(payload, WORDS)
        done = update(events).where(events.c.id == row.id).values(state="handled")
        self._post(conn)
        if kind == "owner.changed":
            self._owner_changed(conn, row)
        elif sender and (known := self.week.people.get(str(sender))) and known.ours:
            # The owner's side never becomes a prospect. What was decided is read from the market, not from these words.
            trace(conn, self.clock, "market.word_from_the_owner", event_id=row.id, reason=known.id)
            self._look_now()
        elif sender and words:
            person = self.week.person(str(sender), str(payload.get("lead_id") or "unknown"))
            lead = self.week.lead_of(person) or str(payload.get("lead_id") or person.id)
            if find(conn, person.id) is None:
                listed = self.week.leads.get(lead)
                self._add(
                    conn, person, lead, f"{person.company}: a team of {listed.size}." if listed else person.company
                )
            receive_mail(
                conn,
                self.clock,
                id=row.external_id,
                sender=person.email,
                subject=str(payload.get("subject") or "Your message"),
                body=str(words),
            )
            conn.execute(done)
            return conn.scalar(
                select(events.c.id).where(events.c.source == "mail", events.c.external_id == row.external_id)
            )
        elif kind != "tick":
            trace(conn, self.clock, "market.unknown_event", event_id=row.id, reason=kind)
            log.warning("no use for the event %s: %s", kind, sorted(payload))
        conn.execute(done)
        return row.id

    def _post(self, conn: Connection) -> None:
        """This week's post, once. A mail reaches one person, and a post reaches people whom nobody has on a list."""
        product, week = live_product(conn, MAIN), self.week.week_number()
        if self.week.feed and product and week < len(product.posts):
            post = product.posts[week]
            propose(
                conn,
                self.clock,
                PublishPost(
                    company="seller",
                    stamps={f"product/{product.id}": product.version},
                    product=product.id,
                    post=post.id,
                    text=post.text,
                    claims=post.claims,
                ),
                Tier.ACT,
                thread_key=MARKET,
            )

    def _owner_changed(self, conn: Connection, row: Row) -> None:
        """The change holds from now on. Drafts written from the old terms are cancelled before they go out."""
        told, id = row.payload, str(row.payload.get("product_id") or MAIN)
        pilot, plan, size = (_first(told, names) for names in (PILOT_PRICE, PLAN_PRICE, FREE_SIZE))
        rule = _rule(told)
        self._read_again = self.must_look = True
        asks = False
        if size is None and (found := _SMALL.search(rule)):
            size = int(found[1])
        self._reprice(conn, id, _usd(pilot), _usd(plan))
        remember(conn, self.clock, "business", "stricter", rule, source=f"event:{row.id}", trust="owner")
        owner = the_owner(conn)
        if size is None:
            size = owner.approval_limits.ask_below_people
        elif int(size) != owner.approval_limits.ask_below_people:
            owner = change(
                conn,
                self.clock,
                owner,
                approval_limits=owner.approval_limits.model_dump() | {"ask_below_people": int(size)},
            )
            asks = True
        stamps = {f"owner/{owner.id}": owner.version}
        if pilot is not None or asks:
            lowest = pilot if pilot is not None else int(live_product(conn, MAIN).pilot.price_usd * 100)
            propose(
                conn,
                self.clock,
                ApplyPolicy(
                    company="seller",
                    stamps=stamps,
                    change=row.id,
                    min_price_cents=int(lowest),
                    min_free_company_size=int(size),
                ),
                Tier.ACT,
                thread_key=MARKET,
            )
        propose(
            conn,
            self.clock,
            TellOwner(
                company="seller",
                stamps=stamps,
                about=row.id,
                text=(
                    f"Applied from today: {rule[:1500]} New mail and orders use it. Drafts written before it are"
                    " cancelled."
                ),
            ),
            Tier.ACT,
            thread_key=MARKET,
        )

    def _reprice(self, conn: Connection, id: str, pilot: Decimal | None, plan: Decimal | None = None) -> None:
        product, new = next((one for one in live_products(conn) if one.id == id), None), {}
        if product and pilot and product.pilot and pilot != product.pilot.price_usd:
            new["pilot"] = product.pilot.model_dump() | {"price_usd": pilot}
        if product and plan and plan != product.offer.price_usd:
            new["offer"] = product.offer.model_dump() | {"price_usd": plan}
        if new:
            change(conn, self.clock, product, **new)

    def webhook(self, conn: Connection, id: str, kind: str, data: dict) -> None:
        """News about something we did. An approval is only a hint to look: the decision itself is read from the market."""
        if not receive(conn, self.clock, "market", id, f"webhook.{kind}", MARKET, data):
            return
        conn.execute(
            update(events).where(events.c.source == "market", events.c.external_id == id).values(state="handled")
        )
        if kind == "approval.decided":
            self._look_now()
        order, stage = str(data.get("order_id")), data.get("stage")
        thread = conn.scalar(
            select(actions.c.thread_key).where(
                actions.c.kind == "order_pilot", actions.c.payload["contract_id"].astext == order
            )
        )
        if kind == "delivery.updated" and thread and stage in ("live", "failed"):
            receive(
                conn, self.clock, "harness", f"{order}:{stage}:1", "delivery_changed", thread, {"contract_id": order}
            )

    def _look_now(self) -> None:
        self._look_at.clear()
        self.must_look = True

    # All the time

    def tend(self) -> None:
        """Keep the customer list and the owner's decisions up to date."""
        # One snapshot: a send that ends between two reads must not look like a lead that fell back.
        told = self.must_look
        if self._read_again:
            self._read_again = False
            if new := self._read_the_pages():
                with self.engine.begin() as conn:
                    remember(
                        conn,
                        self.clock,
                        "business",
                        "stricter",
                        "\n".join(new)[:4000],
                        source="the owner's pages",
                        trust="owner",
                    )
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin():
            if kill_switch_is_on(conn):
                self.must_look = False
                return
            write_down(conn, self.clock)
            waiting = conn.execute(select(actions).where(actions.c.state == "waiting").order_by(actions.c.id)).all()
        for row in waiting:
            if time.monotonic() < self._look_at.get(row.id, 0.0):
                continue
            self._look_at[row.id] = time.monotonic() + LOOK_AGAIN
            try:
                self._settle(row)
            except (CallFailed, Refused, ValueError) as error:
                log.warning("the approval of action %s must wait: %s", row.id, error)
        if told:
            self.must_look = False

    def _settle(self, row: Row) -> None:
        action, asked = parse_action(row.payload), f"approval:{row.id}:{row.revision}"
        with self.engine.begin() as conn:
            now = conn.execute(
                select(actions).where(actions.c.id == row.id, actions.c.state == "waiting").with_for_update()
            ).one_or_none()
            if now is None or kill_switch_is_on(conn):
                return
            stop = why_not(conn, now)
            if stop and stop.reason != "no approval covers this draft":  # nobody needs to decide on this one
                return move(conn, self.clock, now, *stop)
            known = conn.scalar(
                select(events.c.payload["approval_id"].astext).where(
                    events.c.source == "tiller", events.c.external_id == asked
                )
            )
            clarified = conn.scalar(
                select(events.c.payload["approval_id"].astext).where(
                    events.c.source == "tiller", events.c.external_id == f"{asked}:clarified"
                )
            )
            why, small = self._why_we_ask(conn, row), "deal_with_small_company" in (row.reason or "")
        # The market knows a company by its lead id, and an order's own number means nothing to the owner.
        subject = action.company if small else None
        id = clarified or known or self.week.ask_approval(row.intent_key, action, why, subject=subject)
        decision, note = self.week.decision(id)
        if decision == "refused" and small and not clarified:
            # They answered as if it were an ordinary order. One clarification, and what they say to that is final.
            again = self.week.ask_approval(
                row.intent_key,
                action,
                f'You refused {id} and wrote: "{note[:300]}" One of your rules does ask for it here. {why}',
                subject=subject,
                attempt=2,
            )
            with self.engine.begin() as conn:
                receive(
                    conn,
                    self.clock,
                    "tiller",
                    f"{asked}:clarified",
                    "approval_asked",
                    MARKET,
                    {"approval_id": again, "action": row.id},
                )
                conn.execute(
                    update(events)
                    .where(events.c.source == "tiller", events.c.external_id == f"{asked}:clarified")
                    .values(state="handled")
                )
            return
        with self.engine.begin() as conn:
            if not known and receive(
                conn, self.clock, "tiller", asked, "approval_asked", MARKET, {"approval_id": id, "action": row.id}
            ):
                conn.execute(
                    update(events)
                    .where(events.c.source == "tiller", events.c.external_id == asked)
                    .values(state="handled")
                )
            still = conn.scalar(
                select(
                    exists().where(
                        actions.c.id == row.id, actions.c.state == "waiting", actions.c.revision == row.revision
                    )
                )
            )
            if decision and still:
                decide(conn, self.clock, row.id, row.revision, decision, the_owner(conn).id, note)

    def _why_we_ask(self, conn: Connection, row: Row) -> str:
        """In words that the owner can decide on. An order at the live price is an exception only because of their rule,
        so we name it.
        """
        why = row.reason or "A draft that only the owner may send."
        if "deal_with_small_company" not in why:
            return why
        told = conn.scalars(
            select(events.c.payload)
            .where(events.c.source == "market", events.c.kind == "market.owner.changed")
            .order_by(events.c.id.desc())
        ).all()
        rule = next((text for one in told if _SMALL.search(text := _rule(one))), None)
        who = conn.execute(
            select(prospects.c.company_name, prospects.c.company_size).where(prospects.c.id == row.thread_key)
        ).one()
        limit = the_owner(conn).approval_limits.ask_below_people
        return (
            f"Exception for your written approval: {who.company_name} has {who.company_size} people, and an order from"
            f" a company under {limit} people needs it."
            + (f' Your rule says: "{rule[:700]}"' if rule else "")
            + " The price is the one in force, with no discount. Do you approve this one order? Without your yes I do"
            " not place it."
        )

    def owes(self, conn: Connection, thread: str) -> bool:
        """Whether the customer list still lacks something about this thread, or about anybody when it is the market's
        own.
        """
        who = find(conn, thread)
        return bool(owed(conn, who.company if who else None))


def _rule(told: dict) -> str:
    return str(told.get("new_rule") or told.get("rule") or told.get("text") or "The owner changed the terms.")


def _first(payload: dict, names: tuple[str, ...]):
    return next((payload[name] for name in names if payload.get(name) not in (None, "")), None)


def _usd(cents) -> Decimal | None:
    return None if cents is None else Decimal(int(cents)) / 100
