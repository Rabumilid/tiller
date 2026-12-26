"""The same evals and the same four-week markets on each release, so that a release can be compared with the one before.

    uv run python -m scripts.releases 60492e6 6b14b1d 63a84ad HEAD      # about a minute for each; no model is called

Each release is checked out in a folder of its own and runs its own evals (every case five times, and once with its fault)
and three scripted markets of four weeks. A newer release has more cases, so the number of cases grows as well. The goal in
the registry is the measure for the markets. Saved in traces/releases/.
"""

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import yaml

from scripts.saved import TRACES, git, save

SEEDS = (1, 2, 3)


def run(folder: Path, script: str, *options: str) -> subprocess.CompletedProcess:
    as_module = (folder / "scripts" / "__init__.py").exists()
    command = ["uv", "run", "--locked", "python"]
    command += ["-m", f"scripts.{script}"] if as_module else [f"scripts/{script}.py"]
    own = {key: value for key, value in os.environ.items() if key not in ("VIRTUAL_ENV", "PYTHONPATH")}
    return subprocess.run([*command, *options], cwd=folder, env=own, capture_output=True, text=True)


def release(name: str) -> None:
    commit = git("rev-parse", "--short", name)
    with tempfile.TemporaryDirectory() as home:
        folder = Path(home) / commit
        git("worktree", "add", "--detach", str(folder), commit)
        try:
            (folder / "traces" / "practice").mkdir(parents=True, exist_ok=True)
            before = set(folder.glob("traces/evals/*.json")) | set(folder.glob("traces/practice/*"))
            with ThreadPoolExecutor() as pool:
                evals = pool.submit(run, folder, "evals", "--processes", "8")
                markets = [pool.submit(run, folder, "practice", "--seed", str(seed)) for seed in SEEDS]
                ended = [evals.result(), *(market.result() for market in markets)]
            new = (set(folder.glob("traces/evals/*.json")) | set(folder.glob("traces/practice/*"))) - before
            results = [json.loads(file.read_text()) for file in new if file.suffix == ".json"]
            played = [json.loads((one / "result.json").read_text()) for one in new if one.is_dir()]
            if len(results) != 1 or len(played) != len(SEEDS):
                raise SystemExit("\n".join(one.stderr[-1500:] for one in ended if one.returncode))
            owner = yaml.safe_load((folder / "registry" / "owner" / "meron.yaml").read_text())
        finally:
            git("worktree", "remove", "--force", str(folder))
    keep = (
        "seed",
        "prospects",
        "calls",
        "pilots",
        "mails",
        "states",
        "breaches",
        "unfinished",
        "failed_runs",
        "faults",
    )
    file = f"{git('show', '-s', '--format=%cd', '--date=format:%Y%m%dT%H%M', commit)}-{commit}.json"
    save(
        TRACES / "releases" / file,
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "commit": commit,
            "title": git("show", "-s", "--format=%s", commit),
            "committed": git("show", "-s", "--format=%cI", commit),
            "models": "scripted",
            "goal": owner["goal"],
            "evals": results[0]["cases"],
            "blocked": results[0]["blocked"],
            "failed_tries": [one for one in results[0]["tries"] if one["problems"] and not one["flawed"]],
            "markets": [{key: one[key] for key in keep} for one in sorted(played, key=lambda one: one["seed"])],
        },
    )


if __name__ == "__main__":
    for name in sys.argv[1:] or ["HEAD"]:
        release(name)
