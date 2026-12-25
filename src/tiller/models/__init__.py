"""One question to a model, one checked answer. The shared router picks the model and keeps the budgets."""

import asyncio
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from model_router import ModelRouter, default_providers, load_registry, load_routing, use_dotenv
from sqlalchemy import Engine

from ..clock import Clock
from ..schemas import Strict
from .ledger import PostgresLedger

ROOT = Path(__file__).parents[3]
CONFIG = ROOT / "config"


@dataclass(frozen=True)
class Answer[T]:
    value: T
    model: str
    tokens: int
    cost_usd: Decimal


class Models:
    def __init__(self, router: ModelRouter, scope: str = ""):
        """`scope` keeps run 7 of one market apart from run 7 of another when they share a ledger."""
        self.router, self.scope = router, scope

    def ask[T: Strict](
        self, route: str, messages: list[dict[str, str]], schema: type[T], *, run_id: int, who: str
    ) -> Answer[T]:
        """Raises StageFallback when no model gives an answer that fits the schema."""
        router = self.router
        router.run_id = f"{self.scope}{run_id}"
        usd, tokens = router.spent_usd(), router.spent_tokens()
        result = asyncio.run(router.call(route, messages, validate=schema.model_validate, stage_run_id=who))
        return Answer(
            schema.model_validate(result.data),
            result.model_id,
            router.spent_tokens() - tokens,
            Decimal(str(round(router.spent_usd() - usd, 6))),
        )  # with the tries that failed


def connect_models(
    engine: Engine,
    clock: Clock,
    providers: dict[str, Any] | None = None,
    router_options: dict[str, Any] | None = None,
    scope: str = "",
) -> Models:
    use_dotenv(lambda: ROOT / ".env")
    return Models(
        ModelRouter(
            load_registry(CONFIG / "models.yaml", include_gateway=False),
            load_routing(CONFIG / "routing.yaml", root=ROOT),
            providers or default_providers(),
            ledger=PostgresLedger(engine, clock),
            **router_options or {},
        ),
        scope,
    )
