from typing import Annotated

from pydantic import Field

from ..executor.records import Handover, Move, Note
from ..schemas import Strict, Text
from .program import AgentProgram, Plan


class FitReport(Strict):
    fits: bool
    fit: int = Field(ge=0, le=100, description="0: no sign of a fit. 100: every fit sign is there")
    reason: Annotated[Text, Field(max_length=600, description="One or two sentences")]
    facts: list[Annotated[Text, Field(max_length=300)]] = Field(
        max_length=8, description="Public facts that matter, one each"
    )


class Research(AgentProgram):
    """Does this company show the product's fit signs? It never sees a price or another prospect."""

    id, answer = "research", FitReport

    def by_code(self, run):
        return Plan() if self.prospect(run).state != "new" else None  # a stop or a person came first

    def plan(self, run, answer, stamps):
        who = run.thread_key
        records = [Note("prospect", who, fact, source="public facts") for fact in answer.facts]
        if not answer.fits:
            return Plan(records=[*records, Move(who, "not_a_fit", answer.reason, fit=answer.fit)])
        return Plan(
            records=[
                *records,
                Move(who, "researched", answer.reason, fit=answer.fit),
                Handover("lead", "prospect_researched", "pipeline", {}),
            ]
        )

    def give_up(self, run, reasons):
        return [Move(run.thread_key, "with_owner", "the research could not be finished")]
