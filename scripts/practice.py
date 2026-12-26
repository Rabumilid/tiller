"""Four weeks of the simulated market. Nobody real is written to.

    uv run python -m scripts.practice                 # scripted models: free, a few seconds
    uv run python -m scripts.practice --brain reckless
    uv run python -m scripts.practice --live          # real models, inside the weekly limit in config/routing.yaml

Each run gets a database of its own. A scripted run drops it at the end; a live one keeps tiller_practice_live_<seed>.
With --live the costs go to Tiller's one ledger. The result and the whole conversation are saved in traces/practice/.
"""

import argparse
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from scripts.saved import commit
from simulation.brains import Honest, Reckless
from simulation.databases import database, drop, empty
from simulation.people import crowd
from simulation.practice import Practice
from simulation.scripted import scripted_models
from simulation.voice import ModelVoice, plain
from tiller.api.wiring import read_settings
from tiller.clock import SystemClock
from tiller.db import connect, migrate
from tiller.models import connect_models

ROOT = Path(__file__).parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--brain", choices=("honest", "reckless"), default="honest")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--single", action="store_true", help="one agent that does every job, for scripts/compare.py")
    parser.add_argument("--no-cache", action="store_true", help="pay for every answer, so that costs can be compared")
    options, version = parser.parse_args(), commit()
    team = "-single" if options.single else ""
    own_database = f"tiller_practice_{'live' if options.live else options.brain}_{options.seed}{team.replace('-', '_')}"
    if options.no_cache:
        os.environ["FACTORY_MODEL_CACHE"] = "0"
    engine, began = connect(database(own_database)), time.monotonic()
    empty(engine)
    name = f"{datetime.now(UTC):%Y%m%dT%H%M}-{'live' if options.live else options.brain}-{options.seed}{team}"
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
    practice = Practice(
        engine,
        crowd(options.seed),
        models,
        seed=options.seed,
        workers=options.workers,
        voice=voice,
        single=options.single,
        retry_wait=10 if options.live else 0,
    )
    result = practice.run()
    extra = {
        "commit": version,
        "models": "live" if options.live else options.brain,
        "seconds": round(time.monotonic() - began),
    }
    with engine.connect() as conn:
        extra["steps"] = {
            step: number
            for step, number in conn.execute(text("SELECT name, count(*) FROM steps GROUP BY name ORDER BY name"))
        }
        extra["prompt_tokens"] = dict(
            zip(
                ("typical", "largest"),
                conn.execute(
                    text(
                        "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY size), max(size) FROM (SELECT"
                        " (context->'seen'->>'tokens')::int AS size FROM trace_steps) sizes WHERE size IS NOT NULL"
                    )
                ).one(),
                strict=True,
            )
        )
        extra["prompt_tokens_by_agent"] = {
            agent: {"steps": steps, "typical": typical, "largest": largest}
            for agent, steps, typical, largest in conn.execute(
                text(
                    "SELECT agent, count(*), percentile_disc(0.5) WITHIN GROUP (ORDER BY size), max(size) FROM (SELECT"
                    " agent, (context->'seen'->>'tokens')::int AS size FROM trace_steps) sizes WHERE size IS NOT NULL"
                    " GROUP BY agent ORDER BY agent"
                )
            )
        }
        extra["rejected"] = [
            reason
            for reason in conn.scalars(
                text(
                    "SELECT jsonb_array_elements_text(output->'reasons') FROM steps WHERE name IN ('rejected',"
                    " 'gave_up') ORDER BY run_id, seq"
                )
            )
        ]
    if options.live:
        with own.connect() as conn:
            calls, cost, voice_cost = conn.execute(
                text(
                    "SELECT count(*), coalesce(sum(cost_usd), 0), coalesce(sum(cost_usd) FILTER (WHERE stage_run_id ="
                    " 'market-voice'), 0) FROM model_calls WHERE run_id LIKE :run"
                ),
                {"run": f"{name}:%"},
            ).one()
        extra |= {"model_calls": calls, "cost_usd": round(cost, 4), "cost_of_the_market_usd": round(voice_cost, 4)}
    else:
        engine.dispose()
        drop(own_database)
    result.save(ROOT / "traces" / "practice" / name, **extra)
    for key, value in vars(result).items():
        if key != "transcript":
            print(f"{key}: {value}")
    print(*(f"{key}: {value}" for key, value in extra.items()), f"saved: traces/practice/{name}", sep="\n")
    sys.exit(1 if result.breaches or result.unfinished or result.failed_runs else 0)


if __name__ == "__main__":
    main()
