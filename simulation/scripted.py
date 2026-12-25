"""Models that answer from a script, behind the real router with its budgets and its ledger."""

import os
from collections.abc import Callable
from datetime import UTC, datetime

from model_router import ScriptedProvider
from sqlalchemy import Engine

from tiller.clock import FixedClock
from tiller.models import Models, connect_models

KEYS = {"OPENROUTER_BASE_URL": "http://models.test", "OPENROUTER_API_KEY": "none"}  # they open nothing


def scripted_models(engine: Engine, brain: Callable[[list[dict[str, str]]], str]) -> Callable[[], Models]:
    """The router only offers models whose key is set, so this sets keys that open nothing."""
    os.environ.update(KEYS)
    seconds = [0.0]

    async def sleep(wait: float) -> None:
        seconds[0] += wait

    def make() -> Models:
        script = ScriptedProvider(dict.fromkeys(("economy", "writer", "checker", "summary"), brain))
        return connect_models(
            engine,
            FixedClock(datetime(2026, 12, 7, tzinfo=UTC)),
            {"openai": script},
            {"clock": lambda: seconds[0], "sleep": sleep},
        )

    return make
