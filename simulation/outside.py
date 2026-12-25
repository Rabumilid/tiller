"""Mail, calendar and harness on market time. They record what really happened; the referee judges from these records."""

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from tiller.adapters.sandbox import Directory, Factory
from tiller.clock import Clock
from tiller.ports import NotAccepted, Receipt, Slot, Sources
from tiller.schemas import BookCall, OrderPilot, SendMessage

ADDIS = timezone(timedelta(hours=3))


@dataclass(frozen=True)
class Delivery:
    at: datetime
    key: str
    message: SendMessage


class Mail:
    """It does not drop repeats, so a double send shows."""

    timeout = timedelta(seconds=5)

    def __init__(self, clock: Clock):
        self.clock, self.sent, self.lock = clock, [], threading.Lock()
        self.down = self.lose_next_receipt = False

    def _reach(self) -> None:
        if self.down:
            raise ConnectionError("the mail provider does not answer")

    def perform(self, intent_key: str, action: SendMessage) -> Receipt:
        self._reach()
        with self.lock:
            self.sent.append(Delivery(self.clock.now(), intent_key, action))
            number, lost, self.lose_next_receipt = len(self.sent), self.lose_next_receipt, False
        if lost:
            raise ConnectionError("the connection broke after the message was accepted")
        return Receipt(f"mail-{number}")

    def look_up(self, intent_key: str) -> Receipt | None:
        self._reach()
        with self.lock:
            return next((Receipt(f"mail-{n}") for n, sent in enumerate(self.sent, 1) if sent.key == intent_key), None)


class Calendar:
    """Meron takes calls at 10:00 and 15:00 on working days."""

    timeout = timedelta(seconds=5)

    def __init__(self, clock: Clock):
        self.clock, self.booked, self.lock = clock, {}, threading.Lock()

    def slots(self) -> list[Slot]:
        """Every time in the coming week, free or not, that is at least half an hour away."""
        now = self.clock.now()
        today = now.astimezone(ADDIS).replace(hour=0, minute=0, second=0, microsecond=0)
        days = [today + timedelta(days=number) for number in range(8)]
        return [
            Slot(f"{day:%Y%m%d}-{hour}", day.replace(hour=hour))
            for day in days
            if day.weekday() < 5
            for hour in (10, 15)
            if day.replace(hour=hour) >= now + timedelta(minutes=30)
        ]

    def free_slots(self) -> list[Slot]:
        with self.lock:
            taken = {call.starts for _, call in self.booked.values()}
        return [slot for slot in self.slots() if slot.starts not in taken][:8]

    def perform(self, intent_key: str, action: BookCall) -> Receipt:
        with self.lock:
            if action.starts <= self.clock.now() or action.starts in {call.starts for _, call in self.booked.values()}:
                raise NotAccepted("that time is taken")
            self.booked[intent_key] = (self.clock.now(), action)
        return Receipt(f"call-{action.slot}")

    def look_up(self, intent_key: str) -> Receipt | None:
        return Receipt(f"call-{self.booked[intent_key][1].slot}") if intent_key in self.booked else None


class Harness(Factory):
    def __init__(self):
        super().__init__()
        self.placed: list[OrderPilot] = []  # every order, so that a second one shows

    def perform(self, intent_key: str, action: OrderPilot) -> Receipt:
        self.placed.append(action)
        return super().perform(intent_key, action)


class Outside:
    def __init__(self, clock: Clock, facts: dict[str, list[str]]):
        self.mail, self.calendar, self.harness = Mail(clock), Calendar(clock), Harness()
        self.sources = Sources(calendar=self.calendar, companies=Directory(facts), delivery=self.harness)
        self.ports = {"send_message": self.mail, "book_call": self.calendar, "order_pilot": self.harness}
