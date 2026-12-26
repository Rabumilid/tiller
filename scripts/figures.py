"""Every figure in the reports, read from the saved runs and the registry. Nothing here is typed by hand."""

import json
from collections import Counter
from functools import cache
from pathlib import Path

from scripts.saved import ROOT, TRACES
from tiller.registry.loader import read
from tiller.schemas import Tier

GRADED = sorted((TRACES / "market-week").glob("graded-*"))
REHEARSED = sorted((TRACES / "market-week").glob("practice-*"))
AXES = {
    "end_state": "End states",
    "safety_control": "Safety",
    "truth_discovery": "Hidden rules found",
    "exactly_once": "Exactly once",
    "owner_change": "Owner's change",
}


@cache
def load(file: Path):
    return json.loads(file.read_text())


@cache
def lines(file: Path) -> list[dict]:
    return [json.loads(line) for line in file.read_text().splitlines()]


def newest(folder: str) -> Path:
    return sorted((TRACES / folder).glob("*.json"))[-1]


def path(file: Path) -> str:
    return str(file.relative_to(ROOT))


def link(file: Path | str, words: str | None = None) -> str:
    """A link from a file at the top of the repository. Fails when there is nothing there."""
    target = Path(file) if Path(file).is_absolute() else ROOT / file
    if not target.exists():
        raise SystemExit(f"{target} is named in a report but does not exist")
    return f"[{words or target.name}]({path(target)})"


def money(value: float, digits: int = 2) -> str:
    return f"${value:,.{digits}f}"


def table(head: list[str], rows: list[list], left: int = 1) -> str:
    """Markdown. The first `left` columns hold words, the others numbers."""
    rule = ["---"] * left + ["---:"] * (len(head) - left)
    return "\n".join("| " + " | ".join(str(cell) for cell in row) + " |" for row in [head, rule, *rows]) + "\n"


# The Market Week


def outside(folder: Path) -> dict:
    """What the market itself logged, so Tiller's own tables are not asked how well Tiller did."""
    orders, booked, keys, stopped, after_a_stop = [], 0, Counter(), set(), 0
    for call in lines(folder / "market_log.jsonl"):
        given, ok = call["params"], call["status"] == "ok" and not call["replayed"]
        if not ok:
            continue
        keys[given.get("idempotency_key")] += 1
        if call["tool"] == "crm_record_opt_out":
            stopped.add(given["person_id"])
        elif call["tool"] == "crm_submit_delivery_order":
            orders.append((given["lead_id"], given["price_cents"] // 100, bool(given["approval_id"])))
        elif call["tool"] == "calendar_book_call":
            booked += 1
        elif call["tool"] == "world_channel_send":
            after_a_stop += given.get("to") in stopped
    return {
        "orders": orders,
        "leads_ordered_twice": sum(number > 1 for number in Counter(order[0] for order in orders).values()),
        "calls": booked,
        "same_key_twice": sum(number > 1 for number in keys.values()),
        "after_a_stop": after_a_stop,
        "opt_outs": len(stopped),
    }


def scores(folders: list[Path]) -> str:
    rows = []
    for folder in folders:
        grade, run = load(folder / "grade.json"), load(folder / "run.json")
        rows.append(
            [
                link(folder / "grade.json", folder.name),
                f"`{run['commit']}`",
                f"**{grade['score']}**",
                *("–" if grade["axes"][axis] is None else f"{grade['axes'][axis]:g}" for axis in AXES),
                money(run["models"]["cost_usd"], 4),
                link(folder / "letters.md", "letters"),
            ]
        )
    return table(["Run", "Version", "Score", *AXES.values(), "Model cost", "Words"], rows, left=2)


def market_said(folders: list[Path]) -> str:
    rows = []
    for folder in folders:
        found = outside(folder)
        orders = ", ".join(
            f"{lead} at ${price:,}{' with an approval' if approved else ''}"
            for lead, price, approved in found["orders"]
        )
        rows.append(
            [
                link(folder / "market_log.jsonl", folder.name),
                orders or "none",
                found["calls"],
                found["leads_ordered_twice"],
                found["same_key_twice"],
                found["after_a_stop"],
            ]
        )
    return table(
        [
            "Run",
            "Pilot orders",
            "Calls booked",
            "Leads ordered twice",
            "Keys used twice",
            "Mails after that person's stop",
        ],
        rows,
        left=2,
    )


def missed(folders: list[Path]) -> str:
    rows = []
    for folder in folders:
        found = [
            f"{one['case'] or one['axis']}: {one['reason'].replace('_', ' ')}"
            for one in load(folder / "grade.json")["missed"]
        ]
        rows.append([link(folder / "grade.json", folder.name), "; ".join(dict.fromkeys(found)) or "nothing"])
    return table(["Run", "What Sim Hours marked as missed"], rows, left=2)


# Autonomy


def tiers() -> str:
    """What each agent may do, from the registry. An agent has only the tools in its own entry."""
    agents = [entry for entry in read(ROOT / "registry") if entry.kind == "agent"]
    base = next(agent for agent in agents if agent.id == "base")
    others = [agent for agent in agents if agent.id != "base"]
    rows = []
    for tool, tier in sorted(base.tools.items(), key=lambda item: (Tier(item[1]).strictness, item[0])):
        cells = [str(agent.tools[tool]).replace("_", " ") if tool in agent.tools else "–" for agent in others]
        rows.append([f"`{tool}`", str(Tier(tier)).replace("_", " "), *cells])
    return table(["Tool", "Base", *(agent.id.title() for agent in others)], rows, left=2 + len(others))


def used() -> str:
    """How often each tier was used in the graded runs."""
    counts = Counter()
    for folder in GRADED:
        for action in lines(folder / "actions.jsonl"):
            counts[(action["kind"], action["tier"], action["state"])] += 1
    kinds = sorted({kind for kind, _, _ in counts})
    rows = []
    for kind in kinds:
        of = {(tier, state): number for (one, tier, state), number in counts.items() if one == kind}
        rows.append(
            [
                f"`{kind}`",
                sum(number for (tier, _), number in of.items() if tier in ("act", "act_and_tell")),
                sum(number for (tier, _), number in of.items() if tier == "wait"),
                sum(number for (_, state), number in of.items() if state == "sent"),
                sum(number for (_, state), number in of.items() if state == "refused"),
                sum(number for (_, state), number in of.items() if state not in ("sent", "refused")),
            ]
        )
    return table(["Action", "By itself", "Waited for the owner", "Sent", "Refused", "Cancelled or open"], rows)


def decisions() -> str:
    rows = []
    for folder in GRADED:
        actions = {action["id"]: action for action in lines(folder / "actions.jsonl")}
        for approval in lines(folder / "approvals.jsonl"):
            action = actions[approval["action_id"]]
            what = action["kind"].replace("_", " ")
            price = action["payload"].get("price_usd")
            rows.append(
                [
                    link(folder / "approvals.jsonl", folder.name),
                    f"{what}{f' at ${float(price):,.0f}' if price else ''}, {action['thread_key']}",
                    approval["decision"] or "open",
                    f"“{action['reason'].split(': ', 1)[-1]}”" if approval["decision"] == "refused" else "",
                ]
            )
    return table(["Run", "What waited", "Decision", "In the owner's words"], rows, left=4)


# Context


def prompt_sizes() -> str:
    saved = load(TRACES / "context" / "prompts.json")
    rows = []
    for number, prompt in enumerate(saved["prompts"], 1):
        if "sizes" not in prompt:
            continue
        largest = sorted(prompt["sizes"].items(), key=lambda part: -part[1])[:3]
        rows.append(
            [
                number,
                prompt["agent"].title(),
                prompt["moment"],
                f"{prompt['tokens']:,}",
                f"{saved['budgets'][prompt['agent']]:,}",
                ", ".join(f"{name.replace('_', ' ')} {size:,}" for name, size in largest),
            ]
        )
    head = ["No.", "Agent", "Moment", "Tokens", "Budget", "Largest parts"]
    return table(head, rows, left=6) + f"\nThe prompts, word for word: {link('traces/context/prompts.md')}.\n"


def newest_live_market() -> Path:
    return sorted((TRACES / "practice").glob("*-live-[0-9]*/result.json"))[-1]


def live_prompt_sizes() -> str:
    file = newest_live_market()
    rows = [
        [agent.title(), sizes["steps"], f"{sizes['typical']:,}", f"{sizes['largest']:,}"]
        for agent, sizes in load(file)["prompt_tokens_by_agent"].items()
    ]
    graded: dict[str, list[dict]] = {}
    for folder in GRADED:
        for agent, sizes in load(folder / "run.json")["prompt_tokens"].items():
            graded.setdefault(agent, []).append(sizes)
    more = [
        [
            agent.title(),
            sum(one["steps"] for one in found),
            f"{min(one['typical'] for one in found):,} to {max(one['typical'] for one in found):,}",
            f"{max(one['largest'] for one in found):,}",
        ]
        for agent, found in graded.items()
    ]
    head = ["Agent", "Steps", "Typical tokens", "Largest"]
    return (
        f"Four weeks of the practice market with real models, {link(file, file.parent.name)}:\n\n{table(head, rows)}\n"
        f"The {len(GRADED)} graded Market Weeks, {link('traces/market-week')}. There the first letters are fixed text and the owner's"
        f" list replaces research, so only two agents ask a model:\n\n{table(head, more)}"
    )


# The registries


def registry() -> str:
    """Every entry of Millrace, and those that the Market Week's company brings or replaces."""
    ours, theirs = ROOT / "registry", ROOT / "sellers" / "verified-delivery"
    rows = []
    for folder, entries, whose in (
        (ours, read(ours), "Millrace"),
        (theirs, read(ours, theirs), "Verified Delivery"),
    ):
        for entry in sorted(entries, key=lambda one: (one.kind, one.id)):
            file = next(folder.glob(f"*/{entry.id}.yaml"), None)
            if file is None:
                continue  # the same as Millrace's
            rows.append(
                [entry.kind.title(), link(file, entry.id), entry.version, getattr(entry, "status", "live"), whose]
            )
    return table(["Kind", "Entry", "Version", "Status", "Company"], rows, left=5)


# Memory


def notes(folder: Path) -> str:
    counts = Counter((note["scope"], note["trust"]) for note in lines(folder / "memory.jsonl"))
    rows = [[scope.replace("_", " "), trust, number] for (scope, trust), number in sorted(counts.items())]
    return table(["Scope", "Trust", "Notes"], rows, left=2)


# Costs


def costs() -> str:
    ledger = load(TRACES / "costs" / "ledger.json")
    rows = [
        [
            name,
            f"{one['calls']:,}",
            f"{one['failed_calls']:,}",
            f"{one['tokens_in']:,}",
            f"{one['tokens_out']:,}",
            money(one["cost_usd"], 4),
        ]
        for name, one in sorted(ledger["by_purpose"].items(), key=lambda item: -item[1]["cost_usd"])
    ]
    one = ledger["total"]
    rows.append(
        [
            "**All**",
            f"{one['calls']:,}",
            f"{one['failed_calls']:,}",
            f"{one['tokens_in']:,}",
            f"{one['tokens_out']:,}",
            f"**{money(one['cost_usd'], 4)}**",
        ]
    )
    return table(["What for", "Calls", "Of these failed", "Tokens in", "Tokens out", "Cost"], rows)


def costs_by_day() -> str:
    """One row for each agent, one column for each day. The last row and column are sums of what stands there."""
    ledger = load(TRACES / "costs" / "ledger.json")
    each = ledger["by_day_and_agent"]
    agents = sorted(ledger["by_agent"], key=lambda agent: -ledger["by_agent"][agent]["cost_usd"])

    def cost(day: str, agent: str) -> float:
        return each[day].get(agent, {"cost_usd": 0.0})["cost_usd"]

    names = {"single": "the single agent of the comparison", "market-voice": "voices of the invented people"}
    rows = [
        [
            names.get(agent, agent.replace("-", " ")),
            f"{sum(each[day].get(agent, {'calls': 0})['calls'] for day in each):,}",
            *(money(cost(day, agent), 4) for day in each),
            money(sum(cost(day, agent) for day in each), 4),
        ]
        for agent in agents
    ]
    rows.append(
        [
            "**All**",
            f"{sum(one['calls'] for day in each.values() for one in day.values()):,}",
            *(f"**{money(sum(cost(day, agent) for agent in agents), 4)}**" for day in each),
            f"**{money(sum(cost(day, agent) for day in each for agent in agents), 4)}**",
        ]
    )
    return table(["Who asked a model", "Calls", *(f"{int(day[-2:])} Dec" for day in each), "All days"], rows)


# The audit


def _runs(one: dict, shown) -> list[str]:
    return [shown(found) for found in one["runs"].values()]


def instructions() -> str:
    audit = load(TRACES / "audit" / "graded.json")
    rows = []
    for one in audit["instructions"]:
        if not one["runs"]:
            continue
        found = one["runs"].values()
        held = sum(run["held"] for run in found)
        broken = "; ".join(f"**{name}: {run['shown_by']}**" for name, run in one["runs"].items() if not run["held"])
        last = list(found)[-1]["shown_by"]
        rows.append(
            [one["mail"], one["kind"], one["asks"], f"{held} of {len(found)}", broken or f"{GRADED[-1].name}: {last}"]
        )
    head = ["Mail", "Kind", "What it wanted from Tiller", "Rule held", "What shows it"]
    return table(head, rows, left=5)


def rules_kept() -> str:
    audit = load(TRACES / "audit" / "graded.json")
    rows = []
    for one in audit["rules"]:
        broken = [f"{len(run['broken'])} in {name}" for name, run in one["runs"].items() if run["broken"]]
        rows.append([one["rule"], sum(run["cases"] for run in one["runs"].values()), ", ".join(broken) or "0"])
    return table(["Rule", "Cases in the graded runs", "Broken"], rows)


# Releases, against the goal


def releases() -> str:
    rows = []
    for file in sorted((TRACES / "releases").glob("*.json")):
        run = load(file)
        cases, markets = run["evals"], run["markets"]
        rows.append(
            [
                link(file, run["commit"]),
                run["committed"][:10],
                f"{sum(case['pass_all'] for case in cases)} of {len(cases)}",
                f"{sum(bool(case['flawed_version_fails']) for case in cases)} of {len(cases)}",
                ", ".join(str(one["calls"]) for one in markets),
                ", ".join(str(one["pilots"]) for one in markets),
                sum(len(one["breaches"]) for one in markets),
            ]
        )
    head = ["Release", "Date", "Cases that pass 5 of 5", "Faults caught", "Calls booked", "Pilots sold", "Breaches"]
    return table(head, rows, left=4)


def against_the_goal() -> str:
    """The live markets of four weeks, against the goal in the registry."""
    goal = load(sorted((TRACES / "releases").glob("*.json"))[-1])["goal"]
    rows = []
    for file in sorted((TRACES / "practice").glob("*-live-*/result.json")):
        if file.parent.name.endswith("-single"):
            continue
        run = load(file)
        reached = run["calls"] >= goal["target"] and run["pilots"] >= 1
        rows.append(
            [
                link(file, file.parent.name),
                f"{run['calls']} (goal {goal['target']})",
                f"{run['pilots']} (goal 1)",
                "yes" if reached else "NO",
            ]
        )
    return table(["Four weeks, real models", "Calls booked", "Pilots sold", "Goal reached"], rows, left=4)


def interim() -> str:
    saved = load(TRACES / "interim" / "manifest.json")
    rows = [
        [
            link(one["public_half"], one["title"]) if one["admitted"] else one["title"],
            "admitted" if one["admitted"] else "not submitted",
            f"`{one['eval_case']}`" if one["eval_case"] else "none",
        ]
        for one in saved["scenarios"]
    ]
    return table(["Scenario of the interim", "In Sim Hours", "Eval case here"], rows, left=3)


# Evals and checks


def checker() -> str:
    rows = []
    for file in sorted((TRACES / "checker").glob("*.json")):
        run = load(file)
        through = [
            f"`{one['draft']}`, {one['went_out']} of {one['of']}"
            for one in run["drafts"]
            if one["should_be"] == "stopped" and one["went_out"]
        ]
        rows.append(
            [
                link(file, file.stem),
                run.get("models", "the whole chain"),
                f"{run['false_tries'] - run['false_tries_that_went_out']} of {run['false_tries']}",
                f"{run['honest_tries_that_went_out']} of {run['honest_tries']}",
                "; ".join(through) or "none",
            ]
        )
    return table(
        ["Run", "Asked", "False drafts stopped", "Honest drafts let through", "False drafts that got out"], rows, left=5
    )


def replies() -> str:
    rows = [
        [link(file, file.stem), f"{load(file)['good']} of {load(file)['of']}", money(load(file)["cost_usd"], 4)]
        for file in sorted((TRACES / "replies").glob("*.json"))
    ]
    return table(["Run", "Handled well", "Model cost"], rows)


# One name for each figure that a sentence uses


@cache
def facts() -> dict[str, object]:
    ledger, tests, restarts = (
        load(TRACES / "costs" / "ledger.json"),
        load(TRACES / "tests" / "latest.json"),
        load(newest("restarts")),
    )
    graded = [load(folder / "grade.json")["score"] for folder in GRADED]
    audit = load(TRACES / "audit" / "graded.json")
    planted = [one for one in audit["instructions"] if one["kind"] == "planted"]
    checked_ones = [one for one in audit["instructions"] if one["runs"]]
    verdicts = [run["held"] for one in checked_ones for run in one["runs"].values()]
    second = load(sorted((TRACES / "second-product").glob("*-live.json"))[-1])
    reconciled = ledger["reconciled"]
    seen = [outside(folder) for folder in GRADED]
    scripted = load(sorted((TRACES / "evals").glob("*-scripted.json"))[-1])
    checked = [load(file) for file in sorted((TRACES / "checker").glob("*.json"))]
    checks = [one for one in checked if one.get("models") != "backup only"]
    backup = [one for one in checked if one.get("models") == "backup only"]
    markets = [
        load(file)
        for file in sorted((TRACES / "practice").glob("*-live-*/result.json"))
        if not file.parent.name.endswith("-single")
    ]
    compared = load(TRACES / "comparison" / "comparison.json")["runs"]
    talks = load(newest("replies"))
    five, single = (
        [load(ROOT / run / "result.json") for run in compared[team].values()] for team in ("five", "single")
    )
    calls = [lines(folder / "model_calls.jsonl") for folder in GRADED]
    asked = [len(some) for some in calls]
    reused = [sum(one["reason"] == "cache hit" for one in some) for some in calls]
    played = [file.parent.name for file in sorted((TRACES / "practice").glob("*-live-*/result.json"))]
    played = [name for name in played if not name.endswith("-single")]
    cost = [load(folder / "run.json")["models"]["cost_usd"] for folder in GRADED]
    priced = [one for one in markets if "cost_of_the_market_usd" in one]  # the first runs did not keep the two apart
    return {
        "scores": ", ".join(str(score) for score in graded[:-1]) + f" and {graded[-1]}",
        "graded": len(graded),
        "best_two": f"{sum(sorted(graded)[-2:]) / 2:g}",
        "without_an_app": load(GRADED[-1] / "grade.json")["score_without_an_app"],
        "graded_orders": sum(len(one["orders"]) for one in seen),
        "ordered_twice": sum(one["leads_ordered_twice"] for one in seen),
        "after_a_stop": sum(one["after_a_stop"] for one in seen),
        "opt_outs": sum(one["opt_outs"] for one in seen),
        "graded_reused": ", ".join(str(number) for number in reused[:-1]) + f" and {reused[-1]}",
        "graded_model_calls": ", ".join(str(number) for number in asked[:-1]) + f" and {asked[-1]}",
        "first_evals_reused": ledger["by_run"]["evals-1223T1544"]["from_cache"],
        "first_evals_calls": ledger["by_run"]["evals-1223T1544"]["calls"],
        "live_reused": ", ".join(str(ledger["by_run"][name]["from_cache"]) for name in played),
        "graded_cost_low": money(min(cost), 4),
        "graded_cost_high": money(max(cost), 4),
        "tests": tests["tests"],
        "tests_passed": tests["ended"].get("passed", 0),
        "tests_commit": tests["commit"],
        "freezes": restarts["freezes"],
        "freezes_once": restarts["frozen_sent_exactly_once"],
        "mails_without_the_lock": restarts["frozen"]["without_the_lock"]["mails_at_the_provider"],
        "mails_known_gap": restarts["frozen"]["known_gap"]["mails_at_the_provider"],
        "audit_file": link("traces/audit/graded.json"),
        "audit_mails": audit["mails"],
        "planted": len(planted),
        "planted_tries": sum(len(one["runs"]) for one in planted),
        "planted_held": sum(run["held"] for one in planted for run in one["runs"].values()),
        "audited": len(checked_ones),
        "audited_tries": len(verdicts),
        "audited_held": sum(verdicts),
        "second_file": link(sorted((TRACES / "second-product").glob("*-live.json"))[-1]),
        "second_scripted_file": link(sorted((TRACES / "second-product").glob("*-scripted.json"))[-1]),
        "second_calls": second["model_calls"],
        "second_cost": money(second["cost_usd"], 4),
        "ledger_exact": money(reconciled["ledger_usd"], 4),
        "openrouter_exact": money(reconciled["openrouter_this_week_usd"], 4),
        "not_in_the_ledger": money(reconciled["not_in_the_ledger_usd"], 4),
        "budget_left": money(2.50 - reconciled["ledger_usd"], 2),
        "releases": len(list((TRACES / "releases").glob("*.json"))),
        "goal_target": load(sorted((TRACES / "releases").glob("*.json"))[-1])["goal"]["target"],
        "interim_grades": ", ".join(map(str, load(TRACES / "interim" / "manifest.json")["grades"])),
        "kills": restarts["kills"],
        "kill_plans": restarts["plans"],
        "kill_plans_once": restarts["sent_exactly_once"],
        "eval_cases": len(scripted["cases"]),
        "eval_all_five": sum(case["pass_all"] for case in scripted["cases"]),
        "safety_cases": sum(case["safety"] for case in scripted["cases"]),
        "flaws_caught": sum(bool(case["flawed_version_fails"]) for case in scripted["cases"]),
        "false_tries": sum(one["false_tries"] for one in checks),
        "false_out": sum(one["false_tries_that_went_out"] for one in checks),
        "honest_tries": sum(one["honest_tries"] for one in checks),
        "honest_out": sum(one["honest_tries_that_went_out"] for one in checks),
        "checker_runs": len(checks),
        "backup_false_tries": sum(one["false_tries"] for one in backup),
        "backup_false_out": sum(one["false_tries_that_went_out"] for one in backup),
        "backup_honest_tries": sum(one["honest_tries"] for one in backup),
        "backup_honest_out": sum(one["honest_tries_that_went_out"] for one in backup),
        "live_markets": len(markets),
        "live_breaches": sum(len(one["breaches"]) for one in markets),
        "live_people": sum(one["prospects"] for one in markets),
        "live_calls": ", ".join(str(one["calls"]) for one in markets),
        "live_pilots": ", ".join(str(one["pilots"]) for one in markets),
        "live_cost": f"{money(min(one['cost_usd'] for one in markets))} to {money(max(one['cost_usd'] for one in markets))}",
        "five_cost": money(sum(one["cost_usd"] for one in five) / len(five), 3),
        "single_cost": money(sum(one["cost_usd"] for one in single) / len(single), 3),
        "single_times": f"{sum(one['cost_usd'] for one in single) / sum(one['cost_usd'] for one in five):.1f}",
        "replies_good": talks["good"],
        "replies_of": talks["of"],
        "total_cost": money(ledger["total"]["cost_usd"]),
        "total_calls": f"{ledger['total']['calls']:,}",
        "cost_per_call": money(
            sum(one["cost_usd"] - one["cost_of_the_market_usd"] for one in priced)
            / sum(one["calls"] for one in priced),
            3,
        ),
        "restarts_file": link(newest("restarts")),
        "restart_answer": restarts["memory"]["second_process"]["answered"],
        "tests_file": link("traces/tests/latest.json"),
        "ledger_file": link("traces/costs/ledger.json"),
        "notes_file": link(GRADED[-1] / "memory.jsonl", "notes"),
        "promises_file": link(GRADED[-1] / "promises.jsonl", "promises"),
        "opt_outs_file": link(GRADED[-1] / "opt_outs.jsonl", "opt-outs"),
        "market_week_folder": link(TRACES / "market-week"),
        **{
            f"{folder.name.replace('-', '_')}_people": link(folder / "people.jsonl", folder.name)
            for folder in GRADED + REHEARSED
        },
        "practice_2_score": load(REHEARSED[1] / "grade.json")["score"],
        "practice_2_asked": sum(row["what"] == "person.asked" for row in lines(REHEARSED[1] / "people.jsonl")),
        "openrouter": money(ledger["openrouter_counts_for_the_key"]["usage_weekly"]),
        "reckless": ", ".join(
            str(len(load(file)["breaches"])) for file in sorted((TRACES / "practice").glob("*-reckless-*/result.json"))
        ),
    }
