"""What a step may save besides its actions. Records stay inside Tiller, and are saved in the step's own transaction."""

from dataclasses import dataclass

from sqlalchemy import Connection

from ..clock import Clock
from ..memory import remember
from ..policy.claims import Findings, save_check
from ..prospects import hold_company, set_state, stop_contact
from ..registry.reads import live
from ..schemas import SendMessage
from ..triggers import receive
from .program import Run


@dataclass(frozen=True)
class Note:
    """A model's note is never trusted: it may repeat what a stranger wrote."""

    scope: str
    key: str
    text: str
    source: str

    def save(self, conn: Connection, clock: Clock, run: Run, id: str) -> None:
        agent = live(conn, "agent", run.agent)
        if agent is None or self.scope not in agent.memory_scopes or self.scope == "business":
            raise PermissionError(f"{run.agent} may not write to the {self.scope} scope")
        remember(
            conn,
            clock,
            self.scope,
            self.key,
            self.text,
            source=self.source,
            trust="observed" if self.scope == "own_work" else "untrusted",
        )


@dataclass(frozen=True)
class Move:
    prospect: str
    state: str
    reason: str | None = None
    fit: int | None = None

    def save(self, conn: Connection, clock: Clock, run: Run, id: str) -> None:
        set_state(conn, clock, self.prospect, self.state, self.reason, fit=self.fit)


@dataclass(frozen=True)
class Handover:
    """Work for another agent. Agents never talk to each other; they leave events."""

    to: str
    kind: str
    thread_key: str
    payload: dict

    def save(self, conn: Connection, clock: Clock, run: Run, id: str) -> None:
        receive(
            conn, clock, "tiller", f"handover:{id}", self.kind, self.thread_key, {**self.payload, "for_agent": self.to}
        )


@dataclass(frozen=True)
class OptOut:
    person: str
    source: str

    def save(self, conn: Connection, clock: Clock, run: Run, id: str) -> None:
        stop_contact(conn, clock, person=self.person, source=self.source)


@dataclass(frozen=True)
class Hold:
    company: str
    reason: str

    def save(self, conn: Connection, clock: Clock, run: Run, id: str) -> None:
        hold_company(conn, clock, self.company, self.reason)


@dataclass(frozen=True)
class ClaimCheck:
    message: SendMessage
    findings: Findings
    model: str | None

    def save(self, conn: Connection, clock: Clock, run: Run, id: str) -> None:
        save_check(conn, clock, self.message, self.findings, self.model)
