from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from ..schemas import Action


@dataclass(frozen=True)
class Run:
    id: int
    agent: str
    thread_key: str
    event: dict  # its kind and payload


@dataclass(frozen=True)
class SavedStep:
    seq: int
    name: str
    output: dict


@dataclass(frozen=True)
class StepResult:
    name: str
    output: dict
    actions: list[Action] = field(default_factory=list)
    done: bool = False
    model: str | None = None
    tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    context: dict | None = None  # the versions and ids the step saw, for the trace


class Program(Protocol):
    """What an agent does next, given what it has saved. It proposes; it never acts.

    A step runs again if its worker dies before saving it, so a step has no effect of its own.
    """

    def step(self, run: Run, saved: list[SavedStep]) -> StepResult: ...
