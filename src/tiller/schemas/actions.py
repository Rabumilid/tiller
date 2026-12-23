"""What an agent may propose. The intent key names what is meant, never how it is worded."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, TypeAdapter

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


class SendMessage(_Action):
    kind: Literal["send_message"] = "send_message"
    prospect: Id
    campaign: Id
    step: Id
    to: Email
    subject: Text
    body: Text

    @property
    def intent_key(self) -> str:
        return f"{self.prospect}:{self.campaign}:{self.step}"


class OrderPilot(_Action):
    kind: Literal["order_pilot"] = "order_pilot"
    contract_id: Id
    brief: Text

    @property
    def intent_key(self) -> str:
        return f"pilot:{self.contract_id}"


Action = Annotated[SendMessage | OrderPilot, Field(discriminator="kind")]
parse_action = TypeAdapter(Action).validate_python
