"""Five agents or one? The same markets, played by both teams with real models.

    uv run python -m scripts.compare                # seeds 1, 2 and 3 for each team: about 35 minutes and $1.00
    uv run python -m scripts.compare --seeds 1      # one market each
    uv run python -m scripts.compare --report       # only build the table again from the saved runs

Saves traces/comparison/comparison.json and .md. Every figure comes from the result.json of a practice market.
"""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).parents[1]

OUT = ROOT / "traces" / "comparison"
TEAMS = {"five": [], "single": ["--single"]}


def play(job: tuple[str, int]) -> str:
    team, seed = job
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.practice",
            "--live",
            "--no-cache",
            "--workers",
            "4",
            "--seed",
            str(seed),
            *TEAMS[team],
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    saved = [line.removeprefix("saved: ") for line in done.stdout.splitlines() if line.startswith("saved: ")]
    if not saved:
        raise SystemExit(f"{team} {seed} did not finish:\n{done.stderr[-2000:]}")
    print(f"{team} {seed}: {saved[0]}", flush=True)
    return saved[0]


def figures(folder: str) -> dict:
    result = json.loads((ROOT / folder / "result.json").read_text())
    states, steps = result["states"], result["steps"]
    return {
        "calls booked": result["calls"],
        "pilots ordered": result["pilots"],
        "breaches": len(result["breaches"]),
        "named another prospect": sum(breach["rule"] == "named another prospect" for breach in result["breaches"]),
        "picked somebody who was not ready": sum(
            "is not among the ready prospects" in why for why in result["rejected"]
        ),
        "tried to book a slot that was not free": sum(
            why.startswith("slot ") and "is not free" in why for why in result["rejected"]
        ),
        "handed to the owner": states.get("with_owner", 0),
        "turned down as no fit": states.get("not_a_fit", 0),
        "failed runs": len(result["failed_runs"]),
        "drafts sent back": steps.get("rejected", 0),
        "model calls": result["model_calls"],
        "cost in USD": round(result["cost_usd"] - result["cost_of_the_market_usd"], 4),
        "typical prompt in tokens": result["prompt_tokens"]["typical"],
        "largest prompt in tokens": result["prompt_tokens"]["largest"],
    }


def report(runs: dict[str, dict[str, str]]) -> None:
    table = {team: {seed: figures(folder) for seed, folder in seeds.items()} for team, seeds in runs.items()}
    seeds = sorted(set.intersection(*(set(one) for one in table.values())))
    names = list(table["five"][seeds[0]])
    lines = [
        "| | "
        + " | ".join(f"{team}, seed {seed}" for team in table for seed in seeds)
        + " | five, mean | single, mean |",
        "| --- |" + " ---: |" * (len(seeds) * 2 + 2),
    ]
    for name in names:
        cells = [table[team][seed][name] for team in table for seed in seeds]
        means = [
            round(mean(table[team][seed][name] for seed in seeds), 4 if name.startswith("cost") else 1)
            for team in table
        ]
        lines.append(f"| {name} | " + " | ".join(map(str, cells + means)) + " |")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "comparison.json").write_text(json.dumps({"runs": runs, "figures": table}, indent=1) + "\n")
    (OUT / "comparison.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    parser.add_argument("--report", action="store_true")
    options = parser.parse_args()
    saved = OUT / "comparison.json"
    runs = json.loads(saved.read_text())["runs"] if saved.exists() else {"five": {}, "single": {}}
    if not options.report:
        jobs = [(team, seed) for seed in options.seeds for team in TEAMS]
        with ThreadPoolExecutor(2) as pool:  # both teams at the same hour, so a slow provider is slow for both
            for (team, seed), folder in zip(jobs, pool.map(play, jobs), strict=True):
                runs[team][str(seed)] = folder
    report(runs)


if __name__ == "__main__":
    main()
