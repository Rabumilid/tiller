"""Puts the parts together: the live agents, their triggers, the gate and the ports."""

from sqlalchemy import Engine

from .agents import AGENTS, AgentProgram, Office
from .clock import Clock
from .executor import Worker
from .models import Models
from .policy.gate import gate
from .ports import EffectPort, Sources
from .registry.reads import live_all


def make_worker(
    engine: Engine,
    *,
    clock: Clock,
    models: Models,
    sources: Sources,
    ports: dict[str, EffectPort],
    agents: tuple[type[AgentProgram], ...] = AGENTS,
    **options,
) -> Worker:
    """A worker for the agents that are live now. A new agent, or a new trigger, needs a restart."""
    office = Office(engine, models, sources, clock)
    with engine.connect() as conn:
        live = {agent.id: agent for agent in live_all(conn, "agent")}
    routes: dict[str, str] = {}
    for agent in live.values():
        for trigger in agent.triggers:
            if trigger in routes:
                raise ValueError(f"both {routes[trigger]} and {agent.id} are triggered by {trigger}")
            routes[trigger] = agent.id
    programs = {program.id: program(office) for program in agents if program.id in live}
    return Worker(engine, clock=clock, programs=programs, routes=routes, gate=gate, ports=ports, **options)
