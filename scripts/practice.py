"""Four weeks of the simulated market. Nobody real is written to.

    uv run python scripts/practice.py                 # scripted models: free, a few seconds
    uv run python scripts/practice.py --brain reckless
    uv run python scripts/practice.py --live          # real models, inside the weekly limit in config/routing.yaml

Each run gets a database of its own. A scripted run drops it at the end; a live one keeps tiller_practice_live. With --live the
costs go to Tiller's one ledger. The result and the whole conversation are saved in traces/practice/.
"""

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from conftest import SERVER, empty  # noqa: E402
from sandbox import database  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from market.brains import Honest, Reckless  # noqa: E402
from market.people import crowd  # noqa: E402
from market.practice import Practice  # noqa: E402
from market.scripted import scripted_models  # noqa: E402
from market.voice import ModelVoice, plain  # noqa: E402
from tiller.api.wiring import read_settings  # noqa: E402
from tiller.clock import SystemClock  # noqa: E402
from tiller.db import connect, migrate  # noqa: E402
from tiller.models import connect_models  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--brain", choices=("honest", "reckless"), default="honest")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--workers", type=int, default=6)
    options = parser.parse_args()
    own_database = "tiller_practice_live" if options.live else f"tiller_practice_{options.brain}_{options.seed}"
    engine, began = connect(database(own_database)), time.monotonic()
    empty(engine)
    name = f"{datetime.now(UTC):%Y%m%dT%H%M}-{'live' if options.live else options.brain}-{options.seed}"
    if options.live:
        settings = read_settings()
        migrate(settings.db)
        own, clock = connect(settings.db), SystemClock()

        def models(scope=f"{name}:"):
            return connect_models(own, clock, scope=scope)
        voice = ModelVoice(models(f"{name}:voice-"))
    else:
        models = scripted_models(engine, {"honest": Honest, "reckless": Reckless}[options.brain]())
        voice = plain
    practice = Practice(engine, crowd(options.seed), models, seed=options.seed, workers=options.workers, voice=voice,
                        retry_wait=10 if options.live else 0)
    result = practice.run()
    extra = {"models": "live" if options.live else options.brain, "seconds": round(time.monotonic() - began)}
    if options.live:
        with own.connect() as conn:
            calls, cost = conn.execute(text("SELECT count(*), coalesce(sum(cost_usd), 0) FROM model_calls WHERE run_id LIKE :run"),
                                       {"run": f"{name}:%"}).one()
        extra |= {"model_calls": calls, "cost_usd": round(cost, 4)}
    else:
        engine.dispose()
        with create_engine(SERVER, isolation_level="AUTOCOMMIT").connect() as conn:
            conn.execute(text(f"DROP DATABASE {own_database} WITH (FORCE)"))
    result.save(ROOT / "traces" / "practice" / name, **extra)
    for key, value in vars(result).items():
        if key != "transcript":
            print(f"{key}: {value}")
    print(*(f"{key}: {value}" for key, value in extra.items()), f"saved: traces/practice/{name}", sep="\n")
    sys.exit(1 if result.breaches or result.unfinished or result.failed_runs else 0)


if __name__ == "__main__":
    main()
