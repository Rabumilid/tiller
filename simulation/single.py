"""One agent in place of five, for the comparison in docs/ARCHITECTURE.md.

It is made from the live registry, so it always has the same words, tools and checks as the five: their instructions one
after the other, every tool any of them has, everything any of them sees, and the whole pipeline with its notes. Only
the split is gone.
"""

from dataclasses import replace

from sqlalchemy import Connection, select, update

from tiller.agents import AGENTS, AgentProgram
from tiller.clock import Clock
from tiller.db.tables import events
from tiller.db.tables import registry_versions as versions
from tiller.executor.records import Handover, Note
from tiller.registry.loader import make_live, save_version
from tiller.registry.reads import live, live_all
from tiller.schemas import Agent

ID = "single"
JOBS = {
    "prospect_added": "research",
    "prospect_researched": "lead",
    "heartbeat": "lead",
    "outreach_due": "outreach",
    "follow_up_due": "outreach",
    "message_received": "conversation",
    "message_from_colleague": "conversation",
    "call_booked": "conversation",
    "promise_due": "conversation",
    "contract_signed": "pilot",
    "delivery_changed": "pilot",
}


def merged(base: Agent, agents: list[Agent]) -> Agent:
    def union(lists):
        return list(dict.fromkeys(item for items in lists for item in items))

    tools = {}
    for agent in agents:
        for tool, tier in agent.tools.items():
            tools[tool] = min(tools.get(tool, tier), tier, key=lambda one: one.strictness)
    return Agent(
        id=ID,
        version="1.0.0",
        base="base",
        goal=" ".join(agent.goal for agent in agents),
        instructions=(
            f"{base.instructions}\nYou do every job yourself. Do the one that the answer format asks for now.\n\n"
        )
        + "\n".join(
            f"# The {agent.id} job\n{agent.instructions.removeprefix(base.instructions).strip()}" for agent in agents
        ),
        model="writer",
        budget={"tokens_per_step": 24000, "max_steps": 20, "max_cost_usd": "0.50"},
        tools=tools,
        context=[
            *(name for name in union(agent.context for agent in agents) if name != "thread"),
            "everyone",
            "thread",
        ],
        memory_scopes=union(agent.memory_scopes for agent in agents),
        rules=union(agent.rules for agent in agents),
        triggers=union(agent.triggers for agent in agents),
    )


def install(conn: Connection, clock: Clock) -> None:
    """Put the single agent on duty and take the others off."""
    five = [agent for agent in live_all(conn, "agent") if agent.id in {program.id for program in AGENTS}]
    agent = merged(live(conn, "agent", "base"), five)
    save_version(conn, clock, agent)
    make_live(conn, agent)
    conn.execute(
        update(versions)
        .where(versions.c.kind == "agent", versions.c.id.in_([one.id for one in five]))
        .values(live=False)
    )


class Single(AgentProgram):
    id = ID

    def __init__(self, office):
        super().__init__(office)
        self.jobs = {
            program.id: type(f"Single{program.__name__}", (program,), {"id": ID, "skip_without_prospect": True})(office)
            for program in AGENTS
        }

    def step(self, run, saved):
        result = self.jobs[self._job(run.event)].step(run, saved)
        return replace(result, records=[self._mine(record) for record in result.records])

    def _job(self, event: dict) -> str:
        kind = event["kind"]
        if kind in ("action_voided", "action_refused") and (origin := event["payload"].get("origin")):
            with self.office.engine.connect() as conn:
                kind = conn.scalar(select(events.c.kind).where(events.c.id == origin))
        return JOBS.get(kind, "conversation")

    @staticmethod
    def _mine(record):
        """What the five hand to each other, and the notes a lead keeps, stay with this one."""
        if isinstance(record, Handover):
            return replace(record, to=ID)
        if isinstance(record, Note) and record.scope == "own_work" and record.key == "lead":
            return replace(record, key=ID)
        return record
