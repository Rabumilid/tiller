"""What an agent may propose. The intent key names what is meant, never how it is worded."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints, TypeAdapter

from .base import Id, Strict, Text, content_hash

Stamp = Annotated[str, StringConstraints(pattern=r"^(owner|product|agent|rule)/[a-z0-9][a-z0-9_.-]*$")]
Email = Annotated[str, StringConstraints(pattern=r"^[^@\s]+@[^@\s]+$")]


class Tier(StrEnum):
    ACT = "act"
    ACT_AND_TELL = "act_and_tell"
    WAIT = "wait"
    NEVER = "never"

    @property
    def strictness(self) -> int:
        return list(Tier).index(self)


class _Action(Strict):
    company: Id
    stamps: dict[Stamp, str] = Field(min_length=1)
    """The registry versions this draft was written from, such as {"product/delivery-harness": "1.1.0"}."""

    @property
    def content_hash(self) -> str:
        return content_hash(self)


class Promise(Strict):
    text: Text
    due: date | None = None


KEEPS_A_PROMISE = "promise"  # the campaign of a message that keeps one. Its step is the number of the promise, so it goes out once


class SendMessage(_Action):
    kind: Literal["send_message"] = "send_message"
    prospect: Id
    product: Id
    campaign: Id
    step: Id
    to: Email
    subject: Text
    body: Text
    template: Id | None = None
    values: dict[Id, str] = {}
    """What fills the template, apart from the price and the names, which code reads from the registry."""
    claims: list[Id] = []
    promises: list[Promise] = []
    in_reply_to: int | None = None  # the event this answers

    @property
    def free_text(self) -> str:
        """The part that a model wrote, which must pass the claim check. Empty when code wrote it all."""
        return self.values.get("opener", "") if self.template else f"{self.subject}\n\n{self.body}"

    @property
    def intent_key(self) -> str:
        return f"{self.prospect}:{self.campaign}:{self.step}"


class BookCall(_Action):
    """A call in a free slot. The confirmation goes out after the calendar has accepted it, never before."""

    kind: Literal["book_call"] = "book_call"
    prospect: Id
    to: Email
    slot: Id
    starts: AwareDatetime

    @property
    def intent_key(self) -> str:
        return f"call:{self.prospect}"


class OrderPilot(_Action):
    kind: Literal["order_pilot"] = "order_pilot"
    prospect: Id
    contract_id: Id
    price_usd: Decimal
    brief: Text

    @property
    def intent_key(self) -> str:
        return f"pilot:{self.contract_id}"


Action = Annotated[SendMessage | BookCall | OrderPilot, Field(discriminator="kind")]
parse_action = TypeAdapter(Action).validate_python
