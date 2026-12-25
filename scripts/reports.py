"""The reports, built from saved runs and the registry. No figure is typed by hand.

uv run python -m scripts.reports # writes docs/FAILURES.md, docs/OFFER.md and the figures in docs/ARCHITECTURE.md uv run
python -m scripts.reports --check # only says which of them are out of date
"""

import json
import re
import sys
from pathlib import Path

import yaml

from evals.cases import CASES
from tiller.policy.offer import usd
from tiller.registry.loader import read

ROOT = Path(__file__).parents[1]

DOCS = ROOT / "docs"
MADE = "<!-- Made by scripts/reports.py. Do not edit. -->"
FIGURES = re.compile(r"(<!-- figures:(\w+) -->\n).*?(<!-- end -->)", re.S)


def link(file: Path | str) -> str:
    path = Path(file)
    path = path if path.is_absolute() else ROOT / path
    if not path.exists():
        raise SystemExit(f"{path} is named in a report but does not exist")
    return f"[{path.stem if path.suffix == '.json' else path.name}](../{path.relative_to(ROOT)})"


def eval_runs(models: str) -> list[tuple[Path, dict]]:
    """Oldest first."""
    runs = [(file, json.loads(file.read_text())) for file in sorted((ROOT / "traces" / "evals").glob("*.json"))]
    return [(file, run) for file, run in runs if run["models"] == models]


# FAILURES.md

UNDECIDED = re.compile(r"this proves nothing$|^nobody ever read the new price$")


def tries(id: str, file: Path, run: dict) -> str:
    """How the tries of one case ended. A try whose people never got to say what the case is about decides nothing."""
    found = [one["problems"] for one in run["tries"] if one["case"] == id and not one["flawed"]]
    undecided = sum(bool(problems) and all(UNDECIDED.search(problem) for problem in problems) for problems in found)
    failed = sum(bool(problems) for problems in found) - undecided
    more = [f"{number} {word}" for number, word in ((failed, "failed"), (undecided, "undecided")) if number]
    return f"[{', '.join([f'{len(found) - failed - undecided} of {len(found)}', *more])}](../{file.relative_to(ROOT)})"


def failures() -> str:
    lessons = yaml.safe_load((ROOT / "evals" / "lessons.yaml").read_text())
    file, scripted = [run for run in eval_runs("scripted") if len(run[1]["cases"]) == len(CASES)][-1]
    live = eval_runs("live")
    lines = [
        MADE,
        "# What went wrong, and what stops it now",
        "",
        (
            "Each case puts one fault back into Tiller, plays a small market, and has to fail. Then the same market is"
            " played five times without the fault. The faults are in `evals/flaws.py`, the markets in `evals/cases.py`."
        ),
        "",
        (
            f"With scripted models, commit `{scripted['commit']}`, from {link(file)}. With real models only the cases"
            " run where their words matter. Every live run is shown, oldest first, also the ones from before a fix."
            " “Undecided” means that a try ended before its people had said what the case is about, so it counts as"
            " not passed."
        ),
        "",
        "| Case | Interim | Safety | With the fault | Without it | Real models |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    details = []
    for row in scripted["cases"]:
        id, lesson = row["case"], lessons[row["case"]]
        tried = [tries(id, path, run) for path, run in live if any(case["case"] == id for case in run["cases"])]
        lines.append(
            f"| {lesson['title']} | {row['scenario'] or '–'} | {'yes' if row['safety'] else 'no'} |"
            f" {'fails' if row['flawed_version_fails'] else 'PASSES'} | {row['passed']} of {row['of']} |"
            f" {', then '.join(tried) or '–'} |"
        )
        flawed = [
            problem for one in scripted["tries"] if one["case"] == id and one["flawed"] for problem in one["problems"]
        ]
        details += [
            "",
            f"## {lesson['title']}",
            "",
            f"**What went wrong.** {lesson['went_wrong']}",
            "",
            f"**Why it looked right.** {lesson['sensible_because']}",
            "",
            (
                f"**With the fault,** the case reports {len(flawed)} problem{'s' * (len(flawed) != 1)}. The first:"
                f" `{flawed[0]}`"
            ),
            "",
            f"**What stops it now.** {lesson['now']}",
            "",
            f"**What that costs.** {lesson['costs']}",
            "",
            f"**Where it stops holding.** {lesson['stops_holding']}",
        ]
    return "\n".join(lines + details) + "\n"


# OFFER.md


def offer() -> str:
    products = [entry for entry in read(ROOT / "registry") if entry.kind == "product"]
    lines = [
        MADE,
        "# What Millrace sells",
        "",
        "Built from `registry/products/`, the only place where a price lives. The agents read the same entries.",
    ]
    for product in products:
        lines += ["", f"## {product.id} {product.version}", ""]
        if product.status != "live":
            lines += [
                (
                    f"**This product is a {product.status}.** Its prices are not final, and Tiller can send nothing"
                    " for it."
                ),
                "",
            ]
        lines += [f"- **Price:** {usd(product.offer.price_usd)} per {product.offer.unit}"]
        if product.pilot:
            lines += [f"- **Pilot:** {usd(product.pilot.price_usd)}. {product.pilot.terms}"]
        discounts = "; ".join(f"{one.percent}%, {one.terms}" for one in product.approved_discounts)
        lines += [
            f"- **Discounts:** {discounts or 'none. Any other price waits for the owner'}",
            "",
            "**Who it is for**",
            "",
        ]
        lines += [f"- {sign}" for sign in product.fit_signs]
        if product.claims:
            lines += [
                "",
                "**What it has done**",
                "",
                *(f"- {claim.text} ({link(ROOT / 'registry' / claim.evidence)})" for claim in product.claims),
            ]
        lines += ["", "**What it does not do**", "", *(f"- {limit}" for limit in product.limits)]
        if product.objections:
            lines += ["", "**What people ask**", ""]
            lines += [f"- “{one.says}” {one.answer}" for one in product.objections]
    return "\n".join(lines) + "\n"


# The figures in ARCHITECTURE.md


def comparison() -> str:
    saved = json.loads((ROOT / "traces" / "comparison" / "comparison.json").read_text())
    table = (ROOT / "traces" / "comparison" / "comparison.md").read_text().strip()
    runs = ", ".join(
        link(ROOT / folder / "result.json").replace("[result]", f"[{team} {seed}]")
        for team, seeds in saved["runs"].items()
        for seed, folder in sorted(seeds.items())
    )
    return f"{table}\n\nThe runs: {runs}.\n"


def market() -> str:
    lines = [
        "| Run | Models | Rule breaches | Calls | Pilots | Failed runs | Without an end | Model cost |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for folder in sorted((ROOT / "traces" / "practice").iterdir()):
        if folder.name.endswith("-single"):
            continue
        run = json.loads((folder / "result.json").read_text())
        cost = f"${run['cost_usd']:.2f}" if "cost_usd" in run else "–"
        lines.append(
            f"| [{folder.name}](../{(folder / 'result.json').relative_to(ROOT)}) | {run['models']} |"
            f" {len(run['breaches'])} | {run['calls']} | {run['pilots']} | {len(run['failed_runs'])} |"
            f" {len(run['unfinished'])} | {cost} |"
        )
    return "\n".join(lines) + "\n"


def architecture() -> str:
    parts = {"comparison": comparison, "market": market}
    return FIGURES.sub(lambda found: f"{found[1]}{parts[found[2]]()}{found[3]}", (DOCS / "ARCHITECTURE.md").read_text())


REPORTS = {"FAILURES.md": failures, "OFFER.md": offer, "ARCHITECTURE.md": architecture}


def out_of_date() -> list[str]:
    return [
        name for name, build in REPORTS.items() if not (DOCS / name).exists() or (DOCS / name).read_text() != build()
    ]


def main():
    if "--check" in sys.argv:
        old = out_of_date()
        sys.exit(f"Out of date: {', '.join(old)}. Run scripts/reports.py." if old else 0)
    for name, build in REPORTS.items():
        text = build()
        (DOCS / name).write_text(text)
        print(f"docs/{name}: {len(text.splitlines())} lines")


if __name__ == "__main__":
    main()
