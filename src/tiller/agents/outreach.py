from typing import Annotated

from pydantic import Field

from ..schemas import Id, Strict, Text
from .program import AgentProgram, Plan, Rejected


class Opener(Strict):
    opener: Annotated[Text, Field(max_length=350, description="One or two sentences on why this product may suit this company")]
    claims: list[Id] = Field(description="The ids of the approved claims that the opener uses. Empty when it uses none")


class Outreach(AgentProgram):
    """The first message: an approved template, in which the model writes only the opener."""

    id, answer = "outreach", Opener

    def by_code(self, run):
        return Plan() if self.prospect(run).state not in ("researched", "queued") else None

    def plan(self, run, answer, stamps):
        if "\n" in answer.opener or "http" in answer.opener.lower():
            raise Rejected("the opener is one paragraph without links")
        return Plan([self.from_template(self.prospect(run), "first-message", campaign="first-contact", step="1",
                                        values={"opener": answer.opener}, claims=answer.claims, stamps=stamps)])
