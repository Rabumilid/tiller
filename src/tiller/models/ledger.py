"""The model router's ledger in Postgres. The router's money limits are only as good as these rows."""

from dataclasses import asdict

from model_router import ModelCall
from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert

from ..clock import Clock
from ..db.tables import model_cache, model_calls, model_values


class PostgresLedger:
    def __init__(self, engine: Engine, clock: Clock):
        self.engine, self.clock = engine, clock

    def _scalar(self, query):
        with self.engine.connect() as conn:
            return conn.scalar(query)

    def _upsert(self, table, values: dict) -> None:
        with self.engine.begin() as conn:
            conn.execute(insert(table).values(values).on_conflict_do_update(index_elements=["key"], set_=values))

    def record_call(self, call: ModelCall) -> None:
        with self.engine.begin() as conn:
            conn.execute(model_calls.insert().values(asdict(call)))

    def run_usd(self, run_id: str, product_id: str) -> float:
        column, value = (model_calls.c.run_id, run_id) if run_id else (model_calls.c.product_id, product_id)
        return (
            float(self._scalar(select(func.sum(model_calls.c.cost_usd)).where(column == value)) or 0) if value else 0.0
        )

    def usd_since(self, ts: float) -> float:
        return float(self._scalar(select(func.sum(model_calls.c.cost_usd)).where(model_calls.c.ts >= ts)) or 0)

    def run_tokens(self, run_id: str) -> int:
        return int(
            self._scalar(
                select(func.sum(model_calls.c.tokens_in + model_calls.c.tokens_out)).where(
                    model_calls.c.run_id == run_id
                )
            )
            or 0
        )

    def calls_since(self, model_id: str, ts: float) -> int:
        return self._scalar(
            select(func.count())
            .select_from(model_calls)
            .where(
                model_calls.c.model == model_id,
                model_calls.c.ts >= ts,
                ~model_calls.c.cache_hit,
                model_calls.c.outcome != "skipped",
            )
        )

    def get(self, key: str) -> str | None:
        return self._scalar(select(model_values.c.value).where(model_values.c.key == key))

    def put(self, key: str, value: str) -> None:
        self._upsert(model_values, {"key": key, "value": value})

    def cached(self, key: str) -> dict | None:
        return self._scalar(select(model_cache.c.payload).where(model_cache.c.key == key))

    def cache(self, key: str, stage: str, model: str, payload: dict) -> None:
        self._upsert(
            model_cache,
            {"key": key, "stage": stage, "model": model, "payload": payload, "created_at": self.clock.now()},
        )
