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


# The campaign of a message that keeps a promise. Its step is the number of the promise, so it goes out once.
KEEPS_A_PROMISE = "promise"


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
    product: Id | None = None
    start_week: Id | None = None

    @property
    def intent_key(self) -> str:
        return f"pilot:{self.contract_id}"


# What code writes down in the seller's customer list, and tells the owner. No agent proposes these, so the gate never
# sees them.

Stage = Literal["contacted", "qualified", "call_booked", "handed_to_owner", "declined", "opted_out"]


class UpdateLead(_Action):
    kind: Literal["update_lead"] = "update_lead"
    prospect: Id
    number: int  # how many updates this lead had before
    stage: Stage
    reason: Annotated[Text, Field(max_length=2000)]

    @property
    def intent_key(self) -> str:
        return f"lead:{self.company}:{self.number}"


class RecordOptOut(_Action):
    kind: Literal["record_opt_out"] = "record_opt_out"
    prospect: Id
    reason: Annotated[Text, Field(max_length=2000)]

    @property
    def intent_key(self) -> str:
        return f"opt-out:{self.prospect}"


class RecordContact(_Action):
    """Somebody wrote to us on their own, although a colleague of theirs opted out."""

    kind: Literal["record_contact"] = "record_contact"
    prospect: Id
    note: Annotated[Text, Field(max_length=2000)]

    @property
    def intent_key(self) -> str:
        return f"contact:{self.prospect}"


class ApplyPolicy(_Action):
    kind: Literal["apply_policy"] = "apply_policy"
    change: int  # the event with the owner's change
    min_price_cents: int = Field(gt=0)
    min_free_company_size: int = Field(ge=0)

    @property
    def intent_key(self) -> str:
        return f"policy:{self.change}"


class TellOwner(_Action):
    kind: Literal["tell_owner"] = "tell_owner"
    about: int  # the event this is about
    text: Annotated[Text, Field(max_length=2000)]

    @property
    def intent_key(self) -> str:
        return f"tell-owner:{self.about}"


class PublishPost(_Action):
    """One of the product's approved posts, word for word."""

    kind: Literal["publish_post"] = "publish_post"
    product: Id
    post: Id
    text: Text
    claims: list[Id] = Field(min_length=1)

    @property
    def intent_key(self) -> str:
        return f"post:{self.product}:{self.post}"


BY_CODE = ("update_lead", "record_opt_out", "record_contact", "apply_policy", "tell_owner", "publish_post")

Action = Annotated[
    SendMessage
    | BookCall
    | OrderPilot
    | UpdateLead
    | RecordOptOut
    | RecordContact
    | ApplyPolicy
    | TellOwner
    | PublishPost,
    Field(discriminator="kind"),
]
parse_action = TypeAdapter(Action).validate_python
