"""The routes in config/ serve every agent, cost nothing yet, and keep the checker independent of the writers."""

from model_router import MemoryLedger, ModelCall

from tiller.models.ledger import PostgresLedger
from tiller.registry import read


def test_the_checker_has_another_maker_than_every_writer(sales):
    from sales import REGISTRY
    router = sales.worker.programs["lead"].office.models.router

    def makers(route):
        return {model.maker for model in router.chain(route) + router.escalation_chain(route)}
    routes = {entry.model for entry in read(REGISTRY) if entry.kind == "agent"}
    assert routes and all(makers(route) for route in routes | {"checker", "summary"})
    assert not makers("checker") & set().union(*(makers(route) for route in routes))


def test_only_free_models_are_used_until_there_is_a_budget(sales):
    router = sales.worker.programs["lead"].office.models.router
    assert not [model.id for model in router.registry.models.values() if model.paid]


def test_both_ledgers_count_alike(engine, clock):
    def call(**changes):
        fields = {
            "ts": 100.0, "run_id": "r1", "product_id": "", "stage": "writer", "stage_run_id": "outreach", "gateway": "g",
            "maker": "m", "model": "a", "outcome": "ok", "latency_s": 1.0, "tokens_in": 10, "tokens_out": 5,
            "cost_usd": 0.25, "cost_estimated": False, "cache_hit": False, "escalated_from": None, "reason": "",
            "budget_state": {"run_usd": 0.0}}
        return ModelCall(**(fields | changes))

    def numbers(ledger):
        for each in (call(), call(ts=200.0, run_id="r2", cost_usd=0.5), call(cache_hit=True, cost_usd=0.0),
                     call(outcome="skipped", product_id="p"), call(model="b")):
            ledger.record_call(each)
        ledger.put("k", "1")
        ledger.put("k", "2")
        ledger.cache("c", "writer", "a", {"text": "old"})
        ledger.cache("c", "writer", "a", {"text": "new"})
        return [ledger.run_usd("r1", ""), ledger.run_usd("", "p"), ledger.run_usd("", ""), ledger.usd_since(150),
                ledger.run_tokens("r1"), ledger.run_tokens("none"), ledger.calls_since("a", 0), ledger.get("k"),
                ledger.get("none"), ledger.cached("c"), ledger.cached("none")]
    assert numbers(PostgresLedger(engine, clock)) == numbers(MemoryLedger())
