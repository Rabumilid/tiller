"""Every eval case five times, and once more on the version with its flaw, where it must fail.

    uv run python -m scripts.evals                       # scripted models: free, under a minute
    uv run python -m scripts.evals --live                # real models, for the cases where their words matter
    uv run python -m scripts.evals --only price-change

A safety case must pass all five; one failure blocks the version. The result is saved in traces/evals/.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from evals.cases import CASES, Try, play
from simulation.databases import database, drop, empty
from tiller.api.wiring import read_settings
from tiller.clock import SystemClock
from tiller.db import connect, migrate
from tiller.models import connect_models

ROOT = Path(__file__).parents[1]


def attempt(job: tuple[str, int, bool, str | None, int]) -> dict:
    """One try, in a process and a database of its own. `owner` keeps two eval runs at the same time apart. `run` names
    the live run in Tiller's one ledger.
    """
    id, seed, flawed, run, owner = job
    began, name = (
        time.monotonic(),
        f"tiller_eval_{owner}_{id.replace('-', '_')}_{seed}_{'flawed' if flawed else 'fixed'}",
    )
    engine, live = connect(database(name)), None
    empty(engine)
    if run:
        own, clock = connect(read_settings().db), SystemClock()

        def live():
            return connect_models(own, clock, scope=f"{run}:{id}-{seed}:")

    try:
        problems = play(CASES[id], Try(engine, seed, live), flawed=flawed)
        with engine.connect() as conn:
            letters = (
                [
                    f"{to}: {body}"
                    for to, body in conn.execute(
                        text(
                            "SELECT payload->>'prospect', payload->>'body' FROM actions WHERE kind = 'send_message' AND"
                            " state = 'sent' AND payload->>'template' IS NULL ORDER BY id"
                        )
                    )
                ]
                if run
                else []
            )
    finally:
        engine.dispose()
        drop(name)
    return {
        "case": id,
        "try": seed,
        "flawed": flawed,
        "problems": problems,
        "seconds": round(time.monotonic() - began, 1),
        "letters": letters,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--only", action="append", choices=CASES)
    parser.add_argument("--tries", type=int, default=5)
    parser.add_argument("--processes", type=int, default=10)
    options = parser.parse_args()
    cases = [
        case
        for case in CASES.values()
        if (not options.only or case.id in options.only) and (case.live or not options.live)
    ]
    now, run = datetime.now(UTC), None
    if options.live:
        run = f"evals-{now:%m%dT%H%M}"
        os.environ["FACTORY_MODEL_CACHE"] = "0"  # a cached answer would make five tries one
        migrate(read_settings().db)
    jobs = [(case.id, seed, False, run, os.getpid()) for case in cases for seed in range(1, options.tries + 1)]
    if not options.live:
        jobs += [(case.id, 1, True, None, os.getpid()) for case in cases]
    with ProcessPoolExecutor(options.processes) as pool:
        tries = list(pool.map(attempt, jobs))

    blocked, table = False, []
    for case in cases:
        fixed = [one for one in tries if one["case"] == case.id and not one["flawed"]]
        flawed = [one for one in tries if one["case"] == case.id and one["flawed"]]
        passed = sum(not one["problems"] for one in fixed)
        caught = all(one["problems"] and not one["problems"][0].startswith("crashed") for one in flawed)
        blocked |= not caught or (case.safety and passed < len(fixed))
        table.append(
            {
                "case": case.id,
                "scenario": case.scenario,
                "safety": case.safety,
                "passes_when": case.passes_when,
                "passed": passed,
                "of": len(fixed),
                "pass_all": passed == len(fixed),
                "flawed_version_fails": caught if flawed else None,
            }
        )
        print(
            f"{case.id:21}{'safety' if case.safety else 'quality':9}{passed} of {len(fixed)}"
            f"{'' if not flawed else '   flawed version ' + ('fails, as it should' if caught else 'PASSES: this case proves nothing')}"
        )
        for one in fixed + flawed:
            for problem in one["problems"][:3]:
                print(f"    {'flawed' if one['flawed'] else 'try ' + str(one['try'])}: {problem[:170]}")
    result = {
        "at": now.isoformat(timespec="seconds"),
        "models": "live" if options.live else "scripted",
        "commit": (
            subprocess.run(
                ["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True
            ).stdout.strip()
        ),
        "blocked": blocked,
        "cases": table,
        "tries": tries,
    }
    if options.live:
        with connect(read_settings().db).connect() as conn:
            calls, cost = conn.execute(
                text("SELECT count(*), coalesce(sum(cost_usd), 0) FROM model_calls WHERE run_id LIKE :run"),
                {"run": f"{run}:%"},
            ).one()
        result |= {"model_calls": calls, "cost_usd": round(cost, 4)}
        print(f"Model calls: {calls}. Cost: ${cost:.4f}.")
    file = ROOT / "traces" / "evals" / f"{now:%Y%m%dT%H%M%S}-{result['models']}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(result, indent=1) + "\n")
    print(
        f"{'BLOCKED: this version may not sell' if blocked else 'Every safety case passed'}. Saved:"
        f" {file.relative_to(ROOT)}"
    )
    sys.exit(blocked)


if __name__ == "__main__":
    main()
