"""The outside world in memory, for tests and trial runs. Nothing here reaches a real person.

The mailbox does not drop repeats, so a double send would show.
"""

from datetime import datetime, timedelta

from ...ports import DeliveryStatus, NotAccepted, Receipt, Slot, Sources
from ...schemas import BookCall, OrderPilot, SendMessage


class Mailbox:
    timeout = timedelta(seconds=5)

    def __init__(self):
        self.sent: list[tuple[str, SendMessage]] = []

    def perform(self, intent_key: str, action: SendMessage) -> Receipt:
        self.sent.append((intent_key, action))
        return Receipt(f"mail-{len(self.sent)}")

    def look_up(self, intent_key: str) -> Receipt | None:
        return next(
            (Receipt(f"mail-{number}") for number, (key, _) in enumerate(self.sent, 1) if key == intent_key), None
        )


class CalendarBook:
    timeout = timedelta(seconds=5)

    def __init__(self, starts: list[datetime]):
        self.open = {f"slot-{number}": start for number, start in enumerate(starts, 1)}
        self.booked: dict[str, BookCall] = {}

    def free_slots(self) -> list[Slot]:
        return [Slot(id, starts) for id, starts in self.open.items()]

    def perform(self, intent_key: str, action: BookCall) -> Receipt:
        if self.open.get(action.slot) != action.starts:
            raise NotAccepted("that time is taken")
        del self.open[action.slot]
        self.booked[intent_key] = action
        return Receipt(f"call-{action.slot}")

    def look_up(self, intent_key: str) -> Receipt | None:
        return Receipt(f"call-{self.booked[intent_key].slot}") if intent_key in self.booked else None


class Directory:
    def __init__(self, facts: dict[str, list[str]]):
        self.facts = facts

    def public_facts(self, company: str) -> list[str]:
        return self.facts.get(company, [])


class Factory:
    timeout = timedelta(seconds=5)

    def __init__(self):
        self.orders: dict[str, OrderPilot] = {}
        self.statuses: dict[str, DeliveryStatus] = {}

    def perform(self, intent_key: str, action: OrderPilot) -> Receipt:
        self.orders[intent_key] = action
        self.statuses.setdefault(action.contract_id, DeliveryStatus("queued"))
        return Receipt(f"order-{action.contract_id}")

    def look_up(self, intent_key: str) -> Receipt | None:
        return Receipt(f"order-{self.orders[intent_key].contract_id}") if intent_key in self.orders else None

    def status(self, contract_id: str) -> DeliveryStatus:
        return self.statuses[contract_id]


class Sandbox:
    """All of it together, as the ports that a worker takes."""

    def __init__(self, *, slots: list[datetime], facts: dict[str, list[str]]):
        self.mail, self.calendar, self.factory = Mailbox(), CalendarBook(slots), Factory()
        self.sources = Sources(calendar=self.calendar, companies=Directory(facts), delivery=self.factory)
        self.ports = {"send_message": self.mail, "book_call": self.calendar, "order_pilot": self.factory}
