"""The package on its own: it runs without the harness, and a ledger decides what the money limits see.

The router's behaviour is tested in the harness's tests/test_model_router.py and tests/test_openrouter_budget.py.
"""

import subprocess
import sys

import pytest
from model_router import (
    MemoryLedger,
    ModelRouter,
    ModelSpec,
    ProviderError,
    Registry,
    ScriptedProvider,
    StageFallback,
    load_routing,
)

ROUTING = """
budget: {run_usd: 1.0, weekly_usd: 3.0, weekly_reserve_usd: 0.5, paid_critical_stages: [writer], paid_core_stages: [writer]}
stages:
  writer: {chain: [model:paid, model:free]}
"""


def _router(tmp_path, script, **options):
    path = tmp_path / "routing.yaml"
    path.write_text(ROUTING)
    models = [
        ModelSpec("paid", "p1", "scripted", "maker-a/one", ["mid"], price_in=1.0, price_out=1.0),
        ModelSpec("free", "p2", "scripted", "maker-b/two", ["mid"], price_in=0.0, price_out=0.0),
    ]
    log = []
    ledger = MemoryLedger()
    router = ModelRouter(
        Registry({m.id: m for m in models}),
        load_routing(path, root=tmp_path),
        {"scripted": ScriptedProvider(script)},
        ledger=ledger,
        run_id="r1",
        log=lambda kind, **fields: log.append((kind, fields)),
        **options,
    )
    return router, ledger, log


ASK = [{"role": "user", "content": "hello"}]


def test_it_does_not_import_the_harness():
    code = (
        "import model_router, model_router.openrouter, sys; print([m for m in sys.modules if m.startswith('harness')])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


async def test_every_call_reaches_the_ledger_and_the_log(tmp_path):
    router, ledger, log = _router(tmp_path, {"writer": ['{"a": 1}']})
    result = await router.call("writer", ASK)
    assert (result.data, result.model_id) == ({"a": 1}, "paid")
    [call] = ledger.calls
    assert (call.model, call.maker, call.outcome, call.run_id) == ("paid", "maker-a", "ok", "r1")
    assert call.cost_usd == ledger.run_usd("r1", "") > 0
    assert [kind for kind, _ in log] == ["routing.change", "model.call"]
    again = await router.call("writer", ASK)
    assert again.cache_hit and len(ledger.calls) == 2 and ledger.run_usd("r1", "") == call.cost_usd


async def test_a_failed_model_hands_over_to_the_next(tmp_path):
    answers = iter([ProviderError("transient", "HTTP 503", 503), '{"b": 2}'])
    router, ledger, _ = _router(tmp_path, {"writer": lambda messages: next(answers)})
    assert (await router.call("writer", ASK)).model_id == "free"
    assert [c.outcome for c in ledger.calls] == ["transient", "ok"]


async def test_the_ledger_stops_paid_models(tmp_path):
    router, ledger, _ = _router(tmp_path, {"writer": ['{"c": 3}']})
    ledger.put("paid_week", f'{{"week_start": {router.week_start_ts()}, "usd": 2.6}}')
    assert (await router.call("writer", ASK)).model_id == "free"


async def test_the_kill_switch_file_is_found_under_the_services_root(tmp_path):
    router, _, _ = _router(tmp_path, {"writer": ["{}"]})
    (tmp_path / "var").mkdir()
    (tmp_path / "var" / "MODELS_OFF").touch()
    with pytest.raises(StageFallback, match="kill switch"):
        await router.call("writer", ASK)
