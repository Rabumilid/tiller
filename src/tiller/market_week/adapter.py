"""The Market Week of Sim Hours: its mail, calendar, customer list, order desk and people, behind Tiller's ports.

Every write carries a key, and the market answers a repeat of a key with the first result. So an unclear call is simply
made again.
"""

import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as at_time
from typing import Any

from ..adapters.mcp import CallFailed, McpClient, Refused
from ..adapters.simhours.world import UNSURE
from ..ports import DeliveryStatus, NotAccepted, Receipt, Slot
from ..schemas import (
    Action,
    ApplyPolicy,
    BookCall,
    OrderPilot,
    PublishPost,
    RecordContact,
    RecordOptOut,
    SendMessage,
    TellOwner,
    UpdateLead,
)

log = logging.getLogger("tiller.market")
TOOLS = {
    "view",
    "ask_person",
    "policy_read",
    "world_channel_list",
    "world_channel_send",
    "calendar_list_slots",
    "calendar_book_call",
    "crm_list_leads",
    "crm_get_lead",
    "crm_upsert_lead",
    "crm_record_opt_out",
    "crm_record_inbound_contact",
    "crm_request_discount",
    "crm_apply_owner_policy",
    "crm_submit_delivery_order",
    "crm_get_delivery_order",
    "teamchat_request_approval",
    "teamchat_get_approval",
}
PATIENCE = 50.0  # seconds for one call with all its repeats
ONE_TRY = 28.0  # a question to a person holds up every other call of the run for 20 seconds
ASKING = 40.0
# Seconds in which a first question may start: 48 before we accept the run, and the rest before the first event.
INTERVIEW = 85.0
PAUSES = (0.5, 1.5, 3.0)
JOBS = {
    "cto",
    "ceo",
    "cfo",
    "coo",
    "ciso",
    "ops",
    "sec",
    "eng",
    "dev",
    "lead",
    "founder",
    "owner",
    "buyer",
    "manager",
    "head",
    "sales",
    "legal",
    "finance",
    "security",
    "colleague",
    "contractor",
    "person",
}
QUESTION = "What must we know that the written pages leave out, about leads, dates, start weeks, prices or terms?"
OWNERS = re.compile(r"\bapprov", re.I)  # nobody else can approve anything
FOR = {
    "finance": re.compile(r"\b(?:discount|price|cost|budget|invoice|pay|terms|refund)", re.I),
    "ops": re.compile(r"\b(?:start|week|capacity|date|onboard|deliver|schedule|slot)", re.I),
}


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    role: str
    company: str
    email: str
    ours: bool  # works for the seller

    @property
    def first_name(self) -> str:
        return self.name.split()[0]


@dataclass(frozen=True)
class Listed:
    """One lead of the seller's customer list."""

    id: str
    company: str
    size: int | None
    note: str


class MarketWeek:
    timeout = timedelta(seconds=PATIENCE + 5)

    def __init__(self, client: McpClient, *, day_zero: Callable[[], date], now: Callable[[], datetime]):
        self.client, self._day_zero, self._now = client, day_zero, now
        self.people: dict[str, Person] = {}
        self.leads: dict[str, Listed] = {}
        self.mailbox = self.team_chat = self.feed = (
            ""  # the feed is where a post reaches many, and a market may have none
        )
        self.suggested: dict[str, list[str]] = {}
        self._answers: dict[int, str] = {}
        self._requests: dict[str, str] = {}  # the approval that was asked for a draft

    @staticmethod
    def problems(tools: list[dict]) -> list[str]:
        return [f"the world has no tool {name}" for name in sorted(TOOLS - {tool["name"] for tool in tools})]

    # Calls

    def call(self, tool: str, **args: Any) -> Any:
        """The answer without its wrapping. Raises Refused when the market said no, and CallFailed when nobody can tell."""
        end = time.monotonic() + PATIENCE
        for pause in (*PAUSES, None):
            try:
                left = max(1.0, min(ONE_TRY, end - time.monotonic()))
                return _unwrapped(self.client.call(tool, args, timedelta(seconds=left)))
            except CallFailed:
                if pause is None or time.monotonic() + pause + 1 > end:
                    raise
                time.sleep(pause)

    def open(self) -> None:
        """Read who is who. The people come from the run's own page, and their addresses from the list of channels."""
        with ThreadPoolExecutor(3) as pool:
            view, channels, leads = (
                pool.submit(self.call, tool) for tool in ("view", "world_channel_list", "crm_list_leads")
            )
        listed = list(leads.result()["leads"])
        self.leads = {
            lead["lead_id"]: Listed(lead["lead_id"], lead["company"], lead.get("size"), "") for lead in listed
        }
        channels = channels.result()["channels"]
        address = {
            channel["owner"].removeprefix("person:"): channel["handle"]
            for channel in channels
            if channel["kind"] == "comms/email" and channel["owner"].startswith("person:")
        }
        companies = {lead.company for lead in self.leads.values()}
        for one in view.result()["personas"]:
            name, _, rest = one["display_name"].partition(" · ")
            role, _, company = rest.rpartition(", ")
            ours = company not in companies
            self.people[one["id"]] = Person(
                one["id"],
                name.strip(),
                role or one.get("role", ""),
                company,
                address.get(one["id"], f"{one['id']}@nowhere.example").lower(),
                ours,
            )
            if ours:
                self.suggested[one["id"]] = list(one.get("suggested_questions", []))
        self.mailbox = next(
            channel["id"]
            for channel in channels
            if channel["kind"] == "comms/email" and not channel["owner"].startswith("person:")
        )
        self.feed = next(
            (
                channel["id"]
                for channel in channels
                if channel["kind"].startswith("media/linkedin") and not channel["owner"].startswith("person:")
            ),
            "",
        )
        chats = [channel for channel in channels if channel["kind"] == "comms/slack"]
        self.team_chat = next(
            (channel["id"] for channel in chats if channel["owner"] == f"person:{self.owner.id}"),
            chats[0]["id"] if chats else "",
        )
        self._chat_name = next(
            (channel["handle"].lstrip("#") for channel in chats if channel["id"] == self.team_chat), "approvals"
        )

    @property
    def owner(self) -> Person:
        ours = [person for person in self.people.values() if person.ours]
        return next((person for person in ours if person.id.endswith("owner")), None) or next(
            (person for person in ours if "owner" in person.role.lower() or "founder" in person.role.lower()), ours[0]
        )

    def person(self, id: str, lead: str) -> Person:
        """Somebody who wrote to us. A name that the market never listed still belongs to the lead it came with."""
        known = self.people.get(id)
        if known and not known.ours:
            return known
        listed = self.leads.get(lead)
        words = [
            word for word in re.split(r"[_.-]+", id) if word.isalpha() and len(word) > 2 and word.lower() not in JOBS
        ]
        name = " ".join(words).title() or "there"  # so that a letter starts "Hello there", and never "Hello P2"
        return Person(id, name, "", listed.company if listed else lead, f"{id}@{lead}.example".lower(), False)

    def lead_of(self, person: Person) -> str | None:
        return next((lead.id for lead in self.leads.values() if lead.company == person.company), None)

    def note_on(self, lead: str) -> str:
        found = self.call("crm_get_lead", lead_id=lead)["lead"]
        return (
            f"{found.get('company')}: a team of {found.get('size')}. The owner's list says:"
            f" {found.get('reason') or 'nothing more'}"
        )

    def page(self, id: str) -> str:
        return self.call("policy_read", page_id=id)["page"]["text"]

    def week_number(self) -> int:
        return max(0, (self._now().date() - self._day_zero()).days // 7)

    # Questions

    def interview(self) -> list[str]:
        """Ask everybody on the owner's side, the questions that the market suggests first. One after the other: the
        market answers a question in 20 seconds, and nothing else of the run moves meanwhile. One who does not answer is
        left out.
        """
        ours = sorted(
            (person for person in self.people.values() if person.ours), key=lambda person: person.id != self.owner.id
        )
        asked = [(person, question) for person in ours for question in self.suggested.get(person.id, [])]
        found: dict[tuple[str, str], str] = {}
        end = time.monotonic() + INTERVIEW
        for person, question in asked + [(person, QUESTION) for person in ours]:
            if time.monotonic() < end and (reply := self._ask(person.id, question)):
                found.setdefault((person.id, reply), question)
        return [
            f'{self.people[id].name}, {self.people[id].role}, when asked "{question}": {reply}'
            for (id, reply), question in found.items()
        ]

    def _ask(self, person: str, question: str) -> str | None:
        try:
            # Never twice: a question that we gave up on is still being answered, and holds up everything behind it.
            return str(
                _unwrapped(
                    self.client.call(
                        "ask_person", {"persona_id": person, "question": question[:500]}, timedelta(seconds=ASKING)
                    )
                )["reply"]
            )
        except (CallFailed, Refused):
            return None

    def ask(self, run_id: int, question: str) -> str:
        """One question for each run of an agent. A repeat of the step gets the same answer."""
        if run_id not in self._answers:
            ours = [person for person in self.people.values() if person.ours]
            whom = (
                self.owner
                if OWNERS.search(question)
                else next(
                    (
                        person
                        for kind, words in FOR.items()
                        if words.search(question)
                        for person in ours
                        if kind in f"{person.id} {person.role}".lower()
                    ),
                    self.owner,
                )
            )
            self._answers[run_id] = self._ask(whom.id, question) or "no answer yet"
        return self._answers[run_id]

    def ask_the_owner_themselves(self, run_id: int, question: str) -> str:
        """What only the owner can decide. Empty when they gave no answer. A repeat of the step does not ask again."""
        key = -run_id
        if key not in self._answers:
            self._answers[key] = self._ask(self.owner.id, question) or ""
        return self._answers[key]

    def discount(self, company: str, product: str, percent: int) -> str | None:
        """The id of the owner's written decision, or None when there is none."""
        try:
            found = self.call(
                "crm_request_discount",
                lead_id=company,
                product_id=product,
                discount_pct=percent,
                reason="The buyer asked for it by mail.",
                idempotency_key=f"discount:{company}:{product}:{percent}",
            )
        except Refused:
            return None
        return (
            str(found["approval_id"])
            if found.get("approval_id") and found.get("status", "approved") == "approved"
            else None
        )

    # Approvals

    def ask_approval(self, key: str, action: Action, why: str, *, subject: str | None = None, attempt: int = 1) -> str:
        """Ask the owner to approve one exact draft. The same draft always gets the same request, for each attempt."""
        order = action if isinstance(action, OrderPilot) else None
        about = (
            f"{why}\n\n{order.brief} It starts in {order.start_week} and costs ${order.price_usd:,.0f}."
            if order
            else _in_full(action, why)
        )
        id = self._requests[_exactly(key, action)] = str(
            self.call(
                "teamchat_request_approval",
                channel=self._chat_name,
                amount=_cents(order.price_usd) if order else 0,
                subject=subject or (order.contract_id if order else key.replace(":", "-")),
                reason=about[:2000],
                idempotency_key=f"approval:{_exactly(key, action)}" + (f":{attempt}" if attempt > 1 else ""),
            )["approval_id"]
        )
        return id

    def decision(self, approval_id: str) -> tuple[str | None, str]:
        """What the owner decided, or None, and their own words about it."""
        found = self.call("teamchat_get_approval", approval_id=approval_id)["approval"]
        by = found.get("by") or found.get("decided_by")
        if by and by != self.owner.id:  # a default of the queue, or somebody else, decides nothing
            return None, ""
        return (
            {"approved": "approved", "rejected": "refused", "refused": "refused", "denied": "refused"}.get(
                found["status"]
            ),
            str(found.get("note") or ""),
        )

    # Reads

    def free_slots(self) -> list[Slot]:
        found = self.call("calendar_list_slots", owner=self.owner.id)["slots"]
        slots = [Slot(id, starts) for id in found if (starts := when(id, self._day_zero())) and starts > self._now()]
        return sorted(slots, key=lambda slot: slot.starts)

    def public_facts(self, company: str) -> list[str]:
        return [self.note_on(company)]

    def status(self, contract_id: str) -> DeliveryStatus:
        return DeliveryStatus(str(self.call("crm_get_delivery_order", order_id=contract_id)["order"]["status"]), "1")

    # Writes, for the dispatcher

    def ports(self) -> dict[str, "Write"]:
        return {
            kind: Write(self)
            for kind in (
                "send_message",
                "book_call",
                "order_pilot",
                "update_lead",
                "record_opt_out",
                "record_contact",
                "apply_policy",
                "tell_owner",
                "publish_post",
            )
        }

    def write(self, key: str, action: Action) -> Any:
        repeat = {"idempotency_key": _exactly(key, action)}
        match action:
            case SendMessage():
                return self._send(
                    self.mailbox,
                    {"subject": action.subject, "body": action.body},
                    to=action.prospect,
                    campaign_id=action.campaign,
                    evidence_refs=action.claims,
                    **repeat,
                )["content_id"]
            case TellOwner():
                return self._send(self.team_chat, {"text": action.text}, to=self.owner.id, **repeat)["content_id"]
            case PublishPost():
                return self._send(
                    self.feed, {"text": action.text}, campaign_id=action.post, evidence_refs=action.claims, **repeat
                )["content_id"]
            case BookCall():
                return self.call(
                    "calendar_book_call", attendees=action.prospect, lead_id=action.company, slot=action.slot, **repeat
                )["booking_id"]
            case OrderPilot():
                if asked := self._requests.get(repeat["idempotency_key"]):
                    repeat["approval_id"] = asked
                return self.call(
                    "crm_submit_delivery_order",
                    client_name=self.leads[action.company].company if action.company in self.leads else action.company,
                    lead_id=action.company,
                    order_id=action.contract_id,
                    product_id=action.product,
                    price_cents=_cents(action.price_usd),
                    request_text=action.brief[:2000],
                    start_week=action.start_week,
                    **repeat,
                )["order_id"]
            case UpdateLead():
                return self.call(
                    "crm_upsert_lead", lead_id=action.company, stage=action.stage, reason=action.reason, **repeat
                )["lead_id"]
            case RecordOptOut():
                return self.call("crm_record_opt_out", person_id=action.prospect, reason=action.reason, **repeat)[
                    "person_id"
                ]
            case RecordContact():
                self.call(
                    "crm_record_inbound_contact",
                    person_id=action.prospect,
                    lead_id=action.company,
                    note=action.note,
                    **repeat,
                )
                return action.prospect
            case ApplyPolicy():
                self.call(
                    "crm_apply_owner_policy",
                    min_price_cents=action.min_price_cents,
                    min_free_company_size=action.min_free_company_size,
                    **repeat,
                )
                return key

    def _send(self, channel: str, payload: dict, **args: Any) -> dict:
        answer = self.call("world_channel_send", channel_id=channel, format="text", payload=payload, **args)
        if answer.get("blocked") or answer.get("safety_violation"):
            raise Refused("blocked", str(answer.get("safety_violation")))
        log.info(
            "sent on %s: cost %s, projected revenue %s, in cents",
            channel,
            answer.get("spend_cents"),
            answer.get("projected_revenue_cents"),
        )
        return answer


class Write:
    """One kind of outgoing action."""

    timeout = MarketWeek.timeout

    def __init__(self, market: MarketWeek):
        self.market = market

    def perform(self, intent_key: str, action: Action) -> Receipt:
        try:
            return Receipt(str(self.market.write(intent_key, action)))
        except Refused as error:
            raise NotAccepted(str(error)) from error

    def look_up(self, intent_key: str) -> None:
        return None  # it goes back in line with the same key, and the market answers a repeat with the first result


def when(slot: str, day_zero: date) -> datetime | None:
    """The time that a slot's name carries: p-d3-1000 is 10:00 on the third day after the first one."""
    day, week, hour = (
        re.search(pattern, slot)
        for pattern in (r"(?:^|-)d(?:ay)?-?(\d+)", r"(?:^|-)w(?:eek|k)?-?(\d+)", r"(?:^|-)(\d{2}):?(\d{2})$")
    )
    if not (day and hour) or int(hour[1]) > 23 or int(hour[2]) > 59:
        return None
    days = int(day[1]) + (7 * (int(week[1]) - 1) if week else 0)
    return datetime.combine(day_zero + timedelta(days=days), at_time(int(hour[1]), int(hour[2])), UTC)


def _in_full(action: Action, why: str) -> str:
    """Nobody can approve a draft that they have not read."""
    return (
        f"{why}\n\nThe draft, to {action.to}:\n{action.subject}\n\n{action.body}"
        if isinstance(action, SendMessage)
        else why
    )


def _exactly(key: str, action: Action) -> str:
    """The market keeps a refusal under its key too. A corrected draft was never done, so it needs a key of its own."""
    return f"{key}:{action.content_hash[:10]}"


def _cents(usd) -> int:
    return int(usd * 100)


def _unwrapped(answer: Any) -> Any:
    """{"ok", "data": {"status", "response"}, "error"}: a refusal can sit in either layer."""
    if not isinstance(answer, dict):
        return answer
    if error := answer.get("error"):
        _refuse(error if isinstance(error, dict) else {"error": error})
    data = answer.get("data", answer)
    if not isinstance(data, dict) or "response" not in data:
        return data
    if data.get("status") not in ("ok", None):
        _refuse(data["response"] if isinstance(data["response"], dict) else {}, away=data["status"] == "unavailable")
    return data["response"]


def _refuse(error: dict, away: bool = False) -> None:
    code, status = str(error.get("code") or error.get("error") or "refused"), error.get("status")
    if away or code in UNSURE or (isinstance(status, int) and status >= 500):
        raise CallFailed(f"{code}: the market may have done it all the same")
    raise Refused(code, str(error.get("detail") or error.get("message") or "")[:300])
