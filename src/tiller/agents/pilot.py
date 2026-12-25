from typing import Annotated

from pydantic import Field

from ..executor.records import Move
from ..schemas import OrderPilot, Strict, Text
from .program import AgentProgram, Plan


class Brief(Strict):
    brief: Annotated[Text, Field(max_length=2000, description="What to build, from the signed scope and nothing else")]


class Pilot(AgentProgram):
    """Orders the signed pilot, and tells the customer how it ended in words that code picks from the verdict."""

    id, answer = "pilot", Brief

    def by_code(self, run):
        if run.event["kind"] != "delivery_changed":
            return None
        contract, who = run.event["payload"]["contract_id"], self.prospect(run)
        status = self.office.sources.delivery.status(contract)
        if status.state == "live":
            template = "pilot-passed" if status.passed_its_checks else "pilot-fallback"
            return Plan(
                [self.from_template(who, template, campaign=f"pilot-{contract}", step=f"live-{status.version}")]
            )
        if status.state == "failed":
            return Plan(records=[Move(who.id, "with_owner", f"pilot {contract} failed")])
        return Plan()

    def plan(self, run, answer, stamps):
        who, terms = self.prospect(run), run.event["payload"]
        return Plan(
            [
                OrderPilot(
                    prospect=who.id,
                    company=who.company,
                    contract_id=terms["contract_id"],
                    price_usd=terms["price_usd"],
                    brief=answer.brief,
                    stamps=dict(stamps),
                )
            ]
        )
