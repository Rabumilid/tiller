# model-router

Picks a model for each stage of work, fails over to the next one, keeps the money and token limits, and records every call
with its cost. The delivery harness and Tiller both use it.

```python
from model_router import ModelRouter, default_providers, load_registry, load_routing

router = ModelRouter(
    load_registry(models_yaml),
    load_routing(routing_yaml, root=project_root),
    default_providers(),
    ledger=my_ledger,
    log=my_log,
    run_id="run-1",
)
result = await router.call("writer", [{"role": "user", "content": "..."}], validate=check)
```

The service supplies:

- `models.yaml` and `routing.yaml`: its models and its rules for each stage (see the harness's `config/`);
- a `Ledger` (`ledger.py`): where calls, cached answers and small values are kept. `MemoryLedger` is for tests only;
- `log(kind, **fields)`: optional, for events such as a failover or a budget stop;
- `use_dotenv(...)`: optional, a `.env` file for keys that are not in the environment.

When no model gives a usable answer, `call` raises `StageFallback` and the service decides what to do.
