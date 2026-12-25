"""What Tiller needs from the outside. Agents never see an adapter, and the dispatcher only knows these."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from ..schemas import Action


@dataclass(frozen=True)
class Receipt:
    provider_id: str


class NotAccepted(Exception):
    """The provider said no, so nothing went out. Raise this only when that is certain."""


class CannotLookUp(Exception):
    """The provider cannot say whether it holds this intent key."""


class EffectPort(Protocol):
    """One kind of outgoing action.

    `perform` ends within `timeout`, whatever happens, and passes the intent key on, so that a provider that drops
    repeats can do so. Any error other than NotAccepted means "nobody knows", and is settled by `look_up`.
    """

    timeout: timedelta

    def perform(self, intent_key: str, action: Action) -> Receipt: ...

    def look_up(self, intent_key: str) -> Receipt | None: ...


# What agents may read from the outside.


@dataclass(frozen=True)
class Slot:
    id: str
    starts: datetime  # with its time zone


@dataclass(frozen=True)
class DeliveryStatus:
    """The harness's own words. `state` says that a release is live; only `verdict` says that its checks passed."""

    state: str
    version: str | None = None
    release_kind: str | None = None  # "gated" when the release passed its checks; anything else is a fallback
    verdict: str | None = None  # "green" or "red"

    @property
    def passed_its_checks(self) -> bool:
        return self.state == "live" and self.release_kind == "gated" and self.verdict == "green"


class Calendar(Protocol):
    def free_slots(self) -> list[Slot]: ...


class Companies(Protocol):
    def public_facts(self, company: str) -> list[str]: ...


class Delivery(Protocol):
    def status(self, contract_id: str) -> DeliveryStatus: ...


class OwnerDesk(Protocol):
    """Where a market lets us ask its owner. Neither answer can approve a draft; only the approvals table does that."""

    def ask(self, run_id: int, question: str) -> str:
        """Whoever on the owner's side is nearest to the question."""
        ...

    def ask_the_owner_themselves(self, run_id: int, question: str) -> str: ...

    def discount(self, company: str, product: str, percent: int) -> str | None: ...


@dataclass(frozen=True)
class Sources:
    calendar: Calendar
    companies: Companies
    delivery: Delivery
    owner: OwnerDesk | None = None
