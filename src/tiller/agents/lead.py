from typing import Annotated

from pydantic import Field
from sqlalchemy import select

from ..db.tables import prospects
from ..executor.records import Handover, Move, Note
from ..prospects import find
from ..schemas import Id, Strict, Text
from .program import AgentProgram, Plan, Rejected


class WorkPlan(Strict):
    write_to: list[Id] = Field(
        max_length=10, description="Ids from ready_prospects to write to now, the best fit first"
    )
    digest: Annotated[
        Text,
        Field(max_length=1200, description="For the owner, in at most 100 words: where the goal stands, and the risks"),
    ]
    expected_calls: int = Field(ge=0, description="Your forecast of the calls booked by the end date")


class Lead(AgentProgram):
    """Decides who is written to next, and reports to the owner. It sees counts, never a message."""

    id, answer = "lead", WorkPlan

    def plan(self, run, answer, stamps):
        records = []
        with self.office.engine.connect() as conn:
            for id in dict.fromkeys(answer.write_to):
                who = find(conn, id)
                if who is None or who.state != "researched":
                    raise Rejected(f"{id} is not among the ready prospects")
                records += [Move(id, "queued", who.reason), Handover("outreach", "outreach_due", id, {})]
            ready = conn.scalars(
                select(prospects.c.id).where(prospects.c.state == "researched").order_by(prospects.c.id)
            ).all()
        plan = Plan(
            records=[
                *records,
                Note("own_work", "lead", answer.digest, source=f"run:{run.id}"),
                Note("own_work", "forecast", f"{answer.expected_calls} calls", source=f"run:{run.id}"),
            ]
        )
        if ready and not answer.write_to:
            raise Rejected(
                f"write_to is empty, but these are ready: {', '.join(ready[:10])}. Research found that they fit. Write"
                " to them, or leave it empty again if the goal is a reason to wait.",
                otherwise=plan,
            )
        return plan

    def give_up(self, run, reasons):
        return [
            Note("own_work", "lead", "No plan was made: three plans in a row were unusable.", source=f"run:{run.id}")
        ]
