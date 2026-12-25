"""What the router needs its service to keep: every call with its cost, the response cache, and a few small values.

The harness keeps them in SQLite and Tiller in Postgres. The money limits are only as good as this record, so
`record_call` must have saved the call when it returns.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ModelCall:
    ts: float
    run_id: str
    product_id: str
    stage: str
    stage_run_id: str | None
    gateway: str
    maker: str
    model: str
    outcome: str
    latency_s: float
    tokens_in: int
    tokens_out: int
    cost_usd: float
    cost_estimated: bool
    cache_hit: bool
    escalated_from: str | None
    reason: str
    budget_state: dict[str, Any] | None


class Ledger(Protocol):
    def record_call(self, call: ModelCall) -> None: ...

    def run_usd(self, run_id: str, product_id: str) -> float:
        """Spent by this run; by this product when there is no run id; 0 when there is neither."""

    def usd_since(self, ts: float) -> float:
        """Spent by all runs since `ts`."""

    def run_tokens(self, run_id: str) -> int: ...

    def calls_since(self, model_id: str, ts: float) -> int:
        """Real requests to one model (no cache hits, nothing skipped)."""

    def get(self, key: str) -> str | None: ...

    def put(self, key: str, value: str) -> None: ...

    def cached(self, key: str) -> dict[str, Any] | None: ...

    def cache(self, key: str, stage: str, model: str, payload: dict[str, Any]) -> None: ...


class MemoryLedger:
    """For tests and scripts. It forgets everything when the process ends, so do not spend money on it."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.calls: list[ModelCall] = []
        self.values: dict[str, str] = {}
        self.responses: dict[str, str] = {}

    def record_call(self, call: ModelCall) -> None:
        self.calls.append(call)

    def run_usd(self, run_id: str, product_id: str) -> float:
        if run_id:
            return sum(c.cost_usd for c in self.calls if c.run_id == run_id)
        return sum(c.cost_usd for c in self.calls if product_id and c.product_id == product_id)

    def usd_since(self, ts: float) -> float:
        return sum(c.cost_usd for c in self.calls if c.ts >= ts)

    def run_tokens(self, run_id: str) -> int:
        return sum(c.tokens_in + c.tokens_out for c in self.calls if run_id and c.run_id == run_id)

    def calls_since(self, model_id: str, ts: float) -> int:
        return sum(
            1 for c in self.calls if c.model == model_id and c.ts >= ts and not c.cache_hit and c.outcome != "skipped"
        )

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def put(self, key: str, value: str) -> None:
        self.values[key] = value

    def cached(self, key: str) -> dict[str, Any] | None:
        hit = self.responses.get(key)
        return json.loads(hit) if hit else None

    def cache(self, key: str, stage: str, model: str, payload: dict[str, Any]) -> None:
        self.responses[key] = json.dumps(payload)
