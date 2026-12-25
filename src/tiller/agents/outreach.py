from typing import Annotated

from pydantic import Field
from sqlalchemy import exists, select

from ..db.tables import events
from ..schemas import Id, Strict, Text
from ..triggers.timers import FOLLOW_UP
from .program import AgentProgram, Plan, Rejected


class Opener(Strict):
    opener: Annotated[
        Text, Field(max_length=350, description="One or two sentences on why this product may suit this company")
    ]
    claims: list[Id] = Field(description="The ids of the approved claims that the opener uses. Empty when it uses none")


class Outreach(AgentProgram):
    """The first message, in which the model writes only the opener, and one follow-up that code sends word for word."""

    id, answer = "outreach", Opener

    def by_code(self, run):
        if run.event["kind"] == "follow_up_due":
            who = self.prospect(run)
            if who.state not in ("contacted", "in_conversation") or self._has_written_since(run):
                return Plan()
            return Plan([self.from_template(who, "follow-up", campaign=FOLLOW_UP, step="1")])
        return Plan() if self.prospect(run).state not in ("researched", "queued") else None

    def plan(self, run, answer, stamps):
        if "\n" in answer.opener or "http" in answer.opener.lower():
            raise Rejected("the opener is one paragraph without links")
        return Plan(
            [
                self.from_template(
                    self.prospect(run),
                    "first-message",
                    campaign="first-contact",
                    step="1",
                    values={"opener": answer.opener},
                    claims=answer.claims,
                    stamps=stamps,
                )
            ]
        )

    def _has_written_since(self, run) -> bool:
        """Their mail can arrive while this run waits its turn. Then the conversation agent answers it."""
        with self.office.engine.connect() as conn:
            return conn.scalar(
                select(
                    exists().where(
                        events.c.thread_key == run.thread_key,
                        events.c.kind == "message_received",
                        events.c.id > run.event["id"],
                    )
                )
            )
