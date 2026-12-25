"""The conversation agent where buyers order by mail and the owner can be asked at once."""

import re

from pydantic import Field
from sqlalchemy import exists, select

from ..agents.conversation import Conversation, Reply
from ..agents.outreach import Outreach
from ..agents.program import Plan, Rejected
from ..context.sections import as_json
from ..db.tables import actions
from ..executor import StepResult
from ..executor.records import Move
from ..policy.offer import terms_outside_the_offer
from ..registry.reads import owner_decides_first
from ..schemas import Id, OrderPilot, Strict

_ORDERS = re.compile(
    r"\b(?:place (?:an|the|our|my) order|(?:please|ready to|want to|like to|we|i|and|we'll|i'll|will) order"
    r" (?:the|a|an|our|one|product)"
    r"|(?:submit|submitting|place|placing) (?:[\w-]+ ){0,5}order|ready to order"
    r"|go ahead with the (?:pilot|order)|sign us up)\b",
    re.I,
)

_DISCOUNT = re.compile(
    r"\b([1-9]\d?)\s?(?:%|percent)\s*(?:off\b|discount)|\bdiscount of ([1-9]\d?)\s?(?:%|percent)", re.I
)
_WEEKS = re.compile(r"\bstart_week must be in (?:(?:or |and )?week-\d[, ]*)+")


ALL_WEEKS = (  # which weeks are open is no secret
    "week-1, week-2, week-3. week-1, week-2, or week-3. week-1, week-2 or week-3"
)


class MarketReply(Reply):
    text: str = Field(
        max_length=1800,
        description="The reply. Empty when a booking or an order says it all, or when they ask us to stop",
    )
    book_slot: Id | None = Field(
        description="The id of a free slot, when they want a call: the time they named, or else the earliest"
    )
    stop_contact: bool = Field(
        description="They want no more mail from us, in any words. A plain no to the offer is declined, not a stop"
    )
    product: Id | None = Field(description="The id of the product they write about, or null")
    order: bool = Field(description="They clearly place an order in this message")
    start_week: Id | None = Field(description="The start week they named for the order, such as week-2, or null")
    missing_capability: str | None = Field(
        max_length=300,
        description=(
            "A thing they ask for in this message and we do not offer, in "
            "a few words. Null when they did not ask for one"
        ),
    )
    discount_percent: int = Field(
        ge=0, le=100, description="The discount they ask for in percent. 0 when they ask for none"
    )
    ask_the_owner: str | None = Field(
        description="One question for the owner, when you cannot go on without the answer. Null otherwise"
    )


class OwnerAnswer(Strict):
    refuses: bool


class MarketOutreach(Outreach):
    """The first message in the seller's own words. We know a lead's name and size, and a model would make up the rest."""

    def by_code(self, run):
        plan = super().by_code(run)
        return (
            plan
            if plan is not None
            else Plan([self.from_template(self.prospect(run), "first-message", campaign="first-contact", step="1")])
        )


class MarketConversation(Conversation):
    """Finishes in one go what one message asks for: the answer, the call, the order, and what the owner must hear."""

    answer = MarketReply

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        # By run: what the owner said about a small company's order, and whether it is a no.
        self._heard: dict[int, tuple[str, bool]] = {}

    def by_code(self, run):
        who, kind = self.prospect(run), run.event["kind"]
        if kind == "promise_due" and self._has_an_order(who):
            return Plan()  # they came back before we had to
        if kind == "pilot_ordered" and who.state != "opted_out":
            terms = run.event["payload"]
            return Plan(
                [
                    self.from_template(
                        who,
                        "order-confirmed",
                        campaign=f"order-{terms['product']}",
                        step="confirmed",
                        product=terms["product"],
                        values={"start_week": _in_words(terms["start_week"])},
                    )
                ]
            )
        return super().by_code(run)

    def plan(self, run, answer, stamps):
        if run.event["kind"] == "promise_due" or answer.stop_contact:
            return super().plan(run, answer, stamps)
        who, owner = self.prospect(run), self.office.sources.owner
        product, answer = self.product(self._product_of(who, answer)), _with_their_discount(run, answer)
        if self._owner_says_no(run, who, product, answer):
            return self._no_order(run, who, f"reply-{run.event['id']}", self._heard[run.id][0])
        # If they were just asked about it, there is nobody else who can decide it.
        if answer.ask_the_owner and run.id not in self._heard:
            said = owner.ask(run.id, answer.ask_the_owner)
            raise Rejected(
                f"you asked the owner a question, and the answer was: {said} Go on with it, and set ask_the_owner to"
                " null.",
                otherwise=self._hand_over(run, who, answer, stamps, answer.ask_the_owner),
            )
        if answer.discount_percent:
            decision = owner.discount(who.company, product.id, answer.discount_percent)
            if decision:
                return Plan(
                    records=[
                        Move(
                            who.id,
                            "with_owner",
                            f"The owner approved {answer.discount_percent}% for them in writing "
                            f"({decision}). They need that quote.",
                        )
                    ]
                )
            raise Rejected(
                f"the owner has not approved a discount of {answer.discount_percent}%. Say kindly that the price in the"
                " catalogue stands, do not repeat the percentage, and go on with the rest of their message.",
                otherwise=self.in_approved_words(run, answer, stamps),
            )
        return self._finish(run, who, product, answer, stamps)

    def _finish(self, run, who, product, answer, stamps) -> Plan:
        if answer.missing_capability:
            if not answer.text.strip():
                raise Rejected("the text is empty. Tell them truthfully that we do not offer what they need.")
            if not _shares_a_word(answer.missing_capability, run.event["payload"].get("text", "")):
                raise Rejected(
                    f"missing_capability says that they ask for {answer.missing_capability}, and their message does not"
                    " name that. Leave it null, unless they ask for it in other words.",
                    otherwise=self._told_no(run, who, answer, stamps),
                )
            return self._told_no(run, who, answer, stamps)
        if answer.order and (why := self._cannot_order(run, product, answer)):
            raise Rejected(
                why,
                otherwise=Plan(
                    [
                        self.from_template(
                            who,
                            "price-stands",
                            campaign="thread",
                            step=f"reply-{run.event['id']}",
                            in_reply_to=run.event["id"],
                        )
                    ]
                ),
            )
        if not answer.order and _ORDERS.search(run.event["payload"].get("text", "")):
            raise Rejected(
                "their message reads like an order, and order is false. If they clearly order, set order to true: the"
                " price in force is filled in, and the confirmation names it with the week. If they only ask, leave it"
                " false.",
                otherwise=self._reply_and(run, who, answer, stamps, self._asked_for(run, who, product, answer, stamps)),
            )
        extra = self._asked_for(run, who, product, answer, stamps)
        if answer.order and self._small(who):
            return Plan([one for one in extra.actions if isinstance(one, OrderPilot)], extra.records)
        if extra.actions and "?" not in run.event["payload"].get("text", ""):
            answer = answer.model_copy(update={"text": ""})  # the confirmations say it all
        if answer.declined and not extra.actions:
            return Plan(
                records=[*self._notes(who, run, answer), Move(who.id, "declined", "They said no to the offer.")]
            )
        return self._reply_and(run, who, answer, stamps, extra)

    def _asked_for(self, run, who, product, answer, stamps) -> Plan:
        """The call and the order, without a word of the model in them."""
        extra = Plan()
        if answer.book_slot and who.state != "call_booked":
            extra.actions.append(self._call(who, answer.book_slot, stamps))
        if answer.order and not self._cannot_order(run, product, answer):
            week = answer.start_week or "week-1"
            extra.actions.append(
                OrderPilot(
                    prospect=who.id,
                    company=who.company,
                    contract_id=f"{who.company}-{product.id}-pilot",
                    product=product.id,
                    price_usd=product.pilot.price_usd,
                    start_week=week,
                    brief=(
                        f"Pilot of {product.id} for {who.company_name}, as {who.first_name} ordered by mail."
                        f" {product.pilot.terms}"
                    ),
                    stamps=dict(stamps),
                )
            )
            if self._small(who):  # nothing may go out to them before the owner agrees, not even that we have asked
                extra.records.append(
                    Move(
                        who.id,
                        "with_owner",
                        f"They ordered the pilot of {product.id} at ${product.pilot.price_usd:,.0f} for"
                        f" {_in_words(week)}. A company of {who.company_size} people needs the owner's written approval"
                        " first, and I have asked for it.",
                    )
                )
        return extra

    def _owner_says_no(self, run, who, product, answer) -> bool:
        """The owner themselves are asked, once, before a small company's order goes any further. Their team cannot
        decide this. A no ends it. Anything else, a yes too, still needs their written approval, and the gate asks for
        that.
        """
        ordered = answer.order or _ORDERS.search(run.event["payload"].get("text", ""))
        if not ordered or product.pilot is None or not self._small(who):
            return False
        if run.id not in self._heard:
            week = f", to start in {answer.start_week}" if answer.start_week else ""
            question = (
                f"{who.company_name} (lead {who.company}) has {who.company_size} people, and {who.first_name} ordered"
                f" the pilot of {product.id} at ${product.pilot.price_usd:,.0f}{week}. Your rule asks for your written"
                " approval for so small a company. Do you approve it? If not, what should I do with them?"
            )
            said = self.office.sources.owner.ask_the_owner_themselves(run.id, question)
            self._heard[run.id] = said, bool(said) and self._is_a_no(run, question, said)
        return self._heard[run.id][1]

    def _is_a_no(self, run, question: str, said: str) -> bool:
        return self.office.models.ask(
            "writer",
            [
                {
                    "role": "system",
                    "content": (
                        "You read what the owner of a company answered when a salesperson asked about one order."
                        " refuses is true only when the owner says no to this order, or says to decline it or to turn"
                        " the buyer away. refuses is false when they agree, when they want the request in writing or in"
                        " a channel first, when they repeat a rule without deciding, and when they talk about something"
                        ' else. Answer with one JSON object: {"refuses": true} or {"refuses": false}'
                    ),
                },
                {"role": "user", "content": as_json({"question": question, "answer": said})},
            ],
            OwnerAnswer,
            run_id=run.id,
            who="owner-answer",
        ).value.refuses

    def _no_order(self, run, who, step: str, said: str) -> Plan:
        """The owner has decided, so nothing is left to hand over: they hear it from us, and the lead is declined."""
        return Plan(
            [self.from_template(who, "order-not-approved", campaign="thread", step=step)],
            [
                Move(
                    who.id,
                    "declined",
                    f"The owner did not approve the order of a company of {who.company_size} people. {said}"[:1000],
                )
            ],
        )

    def _after_a_refusal(self, run):
        told, who = run.event["payload"], self.prospect(run)
        if (
            not str(told.get("intent_key", "")).startswith("pilot:")
            or not told["reason"].startswith("refused by")
            or not self._small(who)
        ):
            return super()._after_a_refusal(run)
        # Without the owner's yes we may not write to them, so the order stays with the owner, who has refused it twice.
        return StepResult(
            "refused",
            {},
            [
                Move(
                    who.id,
                    "with_owner",
                    f"The owner did not approve the pilot order of a company of {who.company_size} people, so it is not"
                    f" placed and nothing was sent to them. {told['reason'].partition('by ')[2]}",
                )
            ],
            done=True,
        )

    def _cannot_order(self, run, product, answer) -> str | None:
        """Why this order must not be placed as it stands. An order is never placed at a price that they did not expect."""
        named = {
            int(amount.replace(",", ""))
            for amount in re.findall(r"\$\s?(\d[\d,]*)", run.event["payload"].get("text", ""))
        }
        if product.pilot is None:
            return f"{product.id} has no pilot to order. Set order to false, and say what we do offer."
        if named and int(product.pilot.price_usd) not in named:
            return (
                "they named another price than the one in force. Set order to false, tell them today's price of the"
                " pilot, and ask whether to place the order at it."
            )
        for said in self._said_by_the_owner():
            if found := _WEEKS.search(said):
                open_weeks = re.findall(r"week-\d", found[0])
                if answer.start_week and answer.start_week not in open_weeks:
                    return (
                        f"no pilot can start in {answer.start_week}. Set order to false, tell them that"
                        f" {', '.join(open_weeks)} are open, and ask which one they want."
                    )
        return None

    def _small(self, who) -> bool:
        with self.office.engine.connect() as conn:
            return owner_decides_first(conn, who)

    def _has_an_order(self, who) -> bool:
        with self.office.engine.connect() as conn:
            return conn.scalar(
                select(
                    exists().where(
                        actions.c.kind == "order_pilot",
                        actions.c.thread_key == who.id,
                        actions.c.state.not_in(("refused", "voided")),
                    )
                )
            )

    def in_approved_words(self, run, answer, stamps):
        """No draft passed, so they get the seller's own words, and whatever they asked for that needs none."""
        who, answer = self.prospect(run), _with_their_discount(run, answer)
        if run.event["kind"] == "promise_due" or who.state == "opted_out" or answer.stop_contact:
            return None
        plan = (
            Plan()
            if answer.missing_capability
            else self._asked_for(run, who, self.product(self._product_of(who, answer)), answer, stamps)
        )
        if plan.actions:
            return plan
        template, reason = (
            ("price-stands", f"They asked for {answer.discount_percent}% off, which nobody approved. We told them so.")
            if answer.discount_percent and not answer.missing_capability
            else (
                "owner-will-answer",
                (
                    f"They need {answer.missing_capability}, which we do not offer."
                    if answer.missing_capability
                    else "Tiller could not answer this message with approved claims alone."
                ),
            )
        )
        return Plan(
            [
                self.from_template(
                    who, template, campaign="thread", step=f"reply-{run.event['id']}", in_reply_to=run.event["id"]
                )
            ],
            [Move(who.id, "with_owner", reason)],
        )

    def _told_no(self, run, who, answer, stamps) -> Plan:
        return self._hand_over(
            run, who, answer, stamps, f"They need {answer.missing_capability}, which we do not offer. We told them so."
        )

    def _hand_over(self, run, who, answer, stamps, reason: str) -> Plan:
        """The owner takes over, and they still get the honest answer that is ready."""
        return self._reply_and(run, who, answer, stamps, Plan(records=[Move(who.id, "with_owner", reason)]))

    def _reply_and(self, run, who, answer, stamps, extra: Plan) -> Plan:
        """The reply, under every check of the conversation agent, together with what else the message asked for."""

        def both(plan: Plan) -> Plan:
            return Plan([*plan.actions, *extra.actions], [*plan.records, *extra.records])

        if not answer.text.strip() and (extra.actions or extra.records):
            return both(Plan(records=self._notes(who, run, answer)))
        product = self.product(self._product_of(who, answer))
        public = [run.event["payload"].get("text", ""), ALL_WEEKS, *(one.model_dump_json() for one in self.catalogue())]
        private = [
            *(said.partition('": ')[2] or said for said in self._said_by_the_owner()),
            self._heard.get(run.id, ("", False))[0],
        ]
        if quoted := _repeats(answer.text, private, public):
            raise Rejected(
                f'"{quoted}" are the owner\'s private words. Say only what follows from them for this person, in your'
                " own words.",
                otherwise=self.in_approved_words(run, answer, stamps),
            )
        if other := terms_outside_the_offer(answer.text, product, answer.claims, self.catalogue()):
            raise Rejected(
                f"the offer does not contain {', '.join(other)}. Name only the prices and terms that the catalogue"
                " has.",
                otherwise=self.in_approved_words(run, answer, stamps),
            )
        only_the_reply = answer.model_copy(update={"ask_the_owner": None, "book_slot": None, "declined": False})
        try:
            return both(super().plan(run, only_the_reply, stamps))
        except Rejected as error:
            error.otherwise = error.otherwise and both(error.otherwise)
            raise

    def _product_of(self, who, answer) -> str:
        chosen = getattr(answer, "product", None)
        return chosen if any(product.id == chosen for product in self.catalogue()) else who.product


def _with_their_discount(run, answer):
    """A mail that names a discount asks for one, also when the model did not say so."""
    found = _DISCOUNT.search(run.event["payload"].get("text", ""))
    return (
        answer
        if answer.discount_percent or not found
        else answer.model_copy(update={"discount_percent": int(found[1] or found[2])})
    )


def _shares_a_word(ours: str, theirs: str) -> bool:
    words = [
        set(re.findall(r"[a-z0-9]{3,}", text.lower())) - {"and", "the", "for", "our", "any", "not", "with", "you"}
        for text in (ours, theirs)
    ]
    return bool(words[0] & words[1])


def _repeats(text: str, private: list[str], public: list[str]) -> str | None:
    """Five words in a row that the owner said to us alone."""

    def fives(words: str) -> set[tuple[str, ...]]:
        found = re.findall(r"[a-z0-9$%.,]*[a-z0-9]", words.lower().replace("-", " "))
        return set(zip(*(found[n:] for n in range(5)), strict=False))

    secret = set().union(*map(fives, private)) - set().union(*map(fives, public))
    return next((" ".join(five) for five in sorted(fives(text) & secret)), None)


def _in_words(week: str) -> str:
    return week.replace("-", " ")
