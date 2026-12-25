"""Settings from .env, and the real parts put together."""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import Engine

from ..adapters.factory_v1 import Harness
from ..adapters.mcp import McpClient
from ..adapters.simhours.bindings import read_bindings
from ..adapters.simhours.world import World
from ..agents import AGENTS, Conversation
from ..agents.outreach import Outreach
from ..clock import Clock, MarketClock, SystemClock
from ..market_week.adapter import MarketWeek
from ..market_week.agents import MarketConversation, MarketOutreach
from ..models import connect_models
from ..ports import DeliveryStatus, Sources
from ..registry.loader import load
from ..registry.reads import the_owner
from .contract import StartSession
from .session import Market, Session

ROOT = Path(__file__).parents[3]
LOCAL_DB = "postgresql+psycopg://tiller:tiller@127.0.0.1:55432/tiller"


@dataclass(frozen=True)
class Settings:
    db: str = LOCAL_DB
    relay_url: str = ""
    relay_key: str = ""
    harness_url: str = ""
    harness_secret: str = ""
    harness_world: str = ""
    """A JSON file with the world the harness builds a pilot against: mcp_url, factory_token, app_token."""
    bindings: Path = ROOT / "config" / "simhours.yaml"
    registry: Path = ROOT / "registry"
    sellers: Path = ROOT / "sellers"


def read_settings(file: Path = ROOT / ".env") -> Settings:
    values = {**dotenv_values(file), **os.environ}
    names = {
        "db": "TILLER_DB",
        "relay_url": "SIMHOURS_RELAY_URL",
        "relay_key": "SIMHOURS_RELAY_KEY",
        "harness_url": "HARNESS_URL",
        "harness_secret": "HARNESS_SIGNING_SECRET",
        "harness_world": "HARNESS_WORLD_FILE",
    }
    return Settings(**{field: values[name] for field, name in names.items() if values.get(name)})


class NoHarness:
    def status(self, contract_id: str) -> DeliveryStatus:
        raise LookupError("no harness is configured")


def connect_harness(settings: Settings, clock: Clock, namespace: str) -> Harness | None:
    if not (settings.harness_url and settings.harness_secret and settings.harness_world):
        return None
    return Harness(
        settings.harness_url,
        settings.harness_secret,
        clock=clock,
        namespace=namespace,
        world=json.loads(Path(settings.harness_world).read_text()),
    )


def open_market_week(client: McpClient, bindings, tools: list[dict], engine: Engine, clock: Clock) -> Market:
    if problems := MarketWeek.problems(tools):
        client.close()
        return Market(bindings, tools, problems)

    def day_zero():
        with engine.connect() as conn:
            return the_owner(conn).goal.starts

    week = MarketWeek(client, day_zero=day_zero, now=clock.now)
    week.open()
    return Market(
        bindings,
        tools,
        [],
        Sources(calendar=week, companies=week, delivery=week, owner=week),
        week.ports(),
        week,
        week,
        tuple({Conversation: MarketConversation, Outreach: MarketOutreach}.get(agent, agent) for agent in AGENTS),
        timedelta(seconds=120),
    )


def open_market(
    settings: Settings, call: StartSession, engine: Engine, clock: Clock, connect: Callable[..., McpClient] = McpClient
) -> Market:
    """Reach the run's world and hold the bindings against what it offers."""
    token = call.world.token
    client = connect(call.world.mcp_url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        tools = client.tools(timedelta(seconds=45))
        bindings = read_bindings(settings.bindings)
        if bindings.world:
            return open_market_week(client, bindings, tools, engine, clock)
    except Exception:
        client.close()
        raise
    if problems := bindings.problems(tools):
        client.close()
        return Market(bindings, tools, problems)
    world, harness = World(client, bindings), connect_harness(settings, clock, call.run_id)
    ports = world.actions() | ({"order_pilot": harness} if harness else {})
    return Market(
        bindings, tools, [], Sources(calendar=world, companies=world, delivery=harness or NoHarness()), ports, harness
    )


def new_session(settings: Settings, connect: Callable[..., McpClient] = McpClient, **models) -> Callable[..., Session]:
    def make(
        call: StartSession, engine: Engine, clock: MarketClock, own: Engine, seen: Callable[[Market], None]
    ) -> Session:
        product = {"product": "product-a"} if read_bindings(settings.bindings).seller else {}
        return Session(
            call.run_id,
            engine,
            clock,
            on_market=seen,
            brief=call.brief,
            **product,
            open_market=lambda clock: open_market(settings, call, engine, clock, connect),
            # One ledger, in real time, for all runs. Four market weeks in an hour are still one week of budget.
            models=lambda: connect_models(own, SystemClock(), scope=f"{call.run_id}:", **models),
        )

    return make


def prepare(settings: Settings) -> Callable[[Engine, Clock], None]:
    def load_registry(engine: Engine, clock: Clock) -> None:
        with engine.begin() as conn:
            seller = read_bindings(settings.bindings).seller
            load(conn, clock, settings.registry, settings.sellers / seller if seller else None)

    return load_registry


def connect_relay(settings: Settings) -> Callable[[], McpClient]:
    return lambda: McpClient(settings.relay_url, headers={"Authorization": f"Bearer {settings.relay_key}"})
