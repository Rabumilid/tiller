"""What Tiller needs from the outside. Agents never see an adapter, and the dispatcher only knows these."""

from dataclasses import dataclass
from datetime import timedelta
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
