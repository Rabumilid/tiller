"""The reports, built from saved runs and the registry. No figure is typed by hand.

    uv run python -m scripts.reports            # writes them
    uv run python -m scripts.reports --check    # only says which of them are out of date

FAILURES.md and OFFER.md are built here. RESULTS.md, CLAIMS.md, AUTONOMY.md, DECISIONS.md and memory/README.md come from the texts in
scripts/texts/, where {{name}} stands for a figure and {{table:name}} for a table of scripts/figures.py. In README.md,
ARCHITECTURE.md and CONTEXT.md only what stands between <!-- figures:name --> and <!-- end --> is built.
"""

import json
import re
import sys
from pathlib import Path

import yaml

from evals.cases import CASES
from scripts import figures
from scripts.figures import link, path
from scripts.saved import ROOT
from tiller.policy.offer import usd
from tiller.registry.loader import read

TEXTS = ROOT / "scripts" / "texts"
MADE = "<!-- Made by scripts/reports.py. Do not edit. -->"
FIGURES = re.compile(r"(<!-- figures:(\w+) -->\n).*?(<!-- end -->)", re.S)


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
    return f"[{', '.join([f'{len(found) - failed - undecided} of {len(found)}', *more])}]({path(file)})"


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
        "| Case | Safety | With the fault | Without it | Real models |",
        "| --- | --- | --- | --- | --- |",
    ]
    details = []
    for row in scripted["cases"]:
        id, lesson = row["case"], lessons[row["case"]]
        tried = [tries(id, path, run) for path, run in live if any(case["case"] == id for case in run["cases"])]
        lines.append(
            f"| {lesson['title']} | {'yes' if row['safety'] else 'no'} |"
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
    outside = fill((TEXTS / "failures_outside.md").read_text())
    return "\n".join(
        [
            *lines,
            "",
            "[What failed outside our own tests](#what-failed-outside-our-own-tests) comes last.",
            *details,
            "",
            outside,
        ]
    )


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
        link(ROOT / folder / "result.json", f"{team} {seed}")
        for team, seeds in saved["runs"].items()
        for seed, folder in sorted(seeds.items())
    )
    return f"{table}\n\nThe runs: {runs}. The cost here leaves out what the invented people's own voices cost, so it is a little lower than in the runs.\n"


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
            f"| {link(folder / 'result.json', folder.name)} | {run['models']} |"
            f" {len(run['breaches'])} | {run['calls']} | {run['pilots']} | {len(run['failed_runs'])} |"
            f" {len(run['unfinished'])} | {cost} |"
        )
    return "\n".join(lines) + "\n"


def split() -> str:
    """The rows of the comparison that matter most, as averages."""
    rows = [
        line.strip("| ").split(" | ") for line in (ROOT / "traces/comparison/comparison.md").read_text().splitlines()
    ]
    wanted = (
        "breaches",
        "calls booked",
        "pilots ordered",
        "picked somebody who was not ready",
        "drafts sent back",
        "cost in USD",
    )
    means = {row[0]: row[-2:] for row in rows}
    head = ["Average of three markets", "Five agents", "One agent with every job"]
    return figures.table(head, [[name[0].upper() + name[1:], *means[name]] for name in wanted])


def evals() -> str:
    file, run = [one for one in eval_runs("scripted") if len(one[1]["cases"]) == len(CASES)][-1]
    live = eval_runs("live")
    rows = []
    for case in run["cases"]:
        tried = [
            tries(case["case"], path, one) for path, one in live if any(c["case"] == case["case"] for c in one["cases"])
        ]
        rows.append(
            [
                case["passes_when"],
                "yes" if case["safety"] else "no",
                f"{case['passed']} of {case['of']}",
                "yes" if case["pass_all"] else "NO",
                "fails" if case["flawed_version_fails"] else "PASSES",
                ", then ".join(tried) or "–",
            ]
        )
    head = ["Passes when", "Safety", "Passed", "pass^5", "With the fault put back", "Real models, oldest first"]
    return f"From {link(file)}, commit `{run['commit']}`:\n\n{figures.table(head, rows, left=6)}"


# CLAIMS.md


def claims() -> str:
    lines = []
    for number, one in enumerate(yaml.safe_load((TEXTS / "claims.yaml").read_text())["claims"], 1):
        lines += [
            f"### {number}. {one['claim']}",
            "",
            f"- **Files:** {', '.join(link(file) if '*' not in file else f'`{file}`' for file in one['files'])}",
            f"- **Check it:** {one['check']}",
            f"- **What it does not show:** {one['limit']}",
            "",
        ]
    return fill("\n".join(lines))


def gaps() -> str:
    lines = []
    for area, found in yaml.safe_load((TEXTS / "claims.yaml").read_text())["gaps"].items():
        lines += [f"### {area}", "", *(f"- {gap}" for gap in found), ""]
    return fill("\n".join(lines))


TABLES = {
    "claims": claims,
    "gaps": gaps,
    "comparison": comparison,
    "split": split,
    "market": market,
    "evals": evals,
    "graded": lambda: figures.scores(figures.GRADED),
    "rehearsed": lambda: figures.scores(figures.REHEARSED),
    "missed": lambda: figures.missed(figures.GRADED),
    "market_said": lambda: figures.market_said(figures.GRADED),
    "tiers": figures.tiers,
    "used": figures.used,
    "decisions": figures.decisions,
    "prompt_sizes": figures.prompt_sizes,
    "live_prompt_sizes": figures.live_prompt_sizes,
    "registry": figures.registry,
    "notes": lambda: figures.notes(figures.GRADED[-1]),
    "costs": figures.costs,
    "costs_by_day": figures.costs_by_day,
    "instructions": figures.instructions,
    "rules_kept": figures.rules_kept,
    "releases": figures.releases,
    "against_the_goal": figures.against_the_goal,
    "interim": figures.interim,
    "checker": figures.checker,
    "replies": figures.replies,
}


def fill(text: str) -> str:
    text = re.sub(r"\{\{table:(\w+)\}\}", lambda found: TABLES[found[1]]().strip(), text)
    return re.sub(r"\{\{(\w+)\}\}", lambda found: str(figures.facts()[found[1]]), text)


def from_text(name: str):
    def build() -> str:
        made = f"<!-- Made by scripts/reports.py from scripts/texts/{name}.md. Do not edit. -->"
        text = f"{made}\n{fill((TEXTS / f'{name}.md').read_text())}"
        return text.replace("](", "](../").replace("](../http", "](http") if name == "memory" else text

    return build


def with_figures(name: str):
    def build() -> str:
        return FIGURES.sub(
            lambda found: (
                f"{found[1]}{fill(PARTS[found[2]]() if found[2] in PARTS else TABLES[found[2]]()).strip()}\n{found[3]}"
            ),
            (ROOT / name).read_text(),
        )

    return build


PARTS = {name: (lambda name=name: (TEXTS / f"{name}.md").read_text()) for name in ("readme_results", "second_product")}

REPORTS = {
    "memory/README.md": from_text("memory"),  # first, because others link to it
    "FAILURES.md": failures,
    "OFFER.md": offer,
    "RESULTS.md": from_text("results"),
    "CLAIMS.md": from_text("claims"),
    "AUTONOMY.md": from_text("autonomy"),
    "DECISIONS.md": from_text("decisions"),
    "ARCHITECTURE.md": with_figures("ARCHITECTURE.md"),
    "CONTEXT.md": with_figures("CONTEXT.md"),
    "README.md": with_figures("README.md"),
}


def out_of_date() -> list[str]:
    return [
        name for name, build in REPORTS.items() if not (ROOT / name).exists() or (ROOT / name).read_text() != build()
    ]


def main():
    if "--check" in sys.argv:
        old = out_of_date()
        sys.exit(f"Out of date: {', '.join(old)}. Run scripts/reports.py." if old else 0)
    for name, build in REPORTS.items():
        text = build()
        (ROOT / name).parent.mkdir(exist_ok=True)
        (ROOT / name).write_text(text)
        print(f"{name}: {len(text.splitlines())} lines")


if __name__ == "__main__":
    main()
