"""Two products, one team: the same five agents sell a second product that exists only as one more registry entry.

    uv run python -m scripts.second_product            # scripted answers, no model calls
    uv run python -m scripts.second_product --live     # the models in config/; about a cent

The registry is copied, and one file in it is replaced: products/policy-check.yaml, by the finished example in
simulation/second_product/. Nothing else differs, and the script saves the list of files to show it. Then one prospect for
each product goes from the first letter to a booked call, a signed pilot that waits for the owner, and its delivery. Everything
outside is the sandbox. Saved in traces/second-product/.
"""

import argparse
import filecmp
import json
import os
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from scripts.saved import ROOT, TRACES, commit, git, save
from simulation.databases import database, drop, empty
from simulation.sales import FACTS, REGISTRY, Sales, reply
from simulation.scripted import KEYS
from tiller.api.wiring import read_settings
from tiller.clock import FixedClock, SystemClock
from tiller.db import connect
from tiller.effects import decide
from tiller.models import connect_models
from tiller.ports import DeliveryStatus
from tiller.triggers.deliveries import watch_deliveries

MORNING = datetime(2026, 12, 24, 6, 12, tzinfo=UTC)
ENTRY = ROOT / "simulation" / "second_product" / "policy-check.yaml"
PEOPLE = {  # prospect: company, its name, product, scope they sign, the day that suits them
    "priya": (
        "fernlight",
        "Fernlight",
        "delivery-harness",
        "One desk for skip requests, and one rule change.",
        "slot-1",
    ),
    "ines": ("oriel", "Oriel Ledger", "policy-check", "A review of our two-page refund policy.", "slot-2"),
}
DAYS = {"slot-1": "Monday 28 December at 10:00", "slot-2": "Tuesday 29 December at 15:00"}


FACTS_OF_ORIEL = [
    "Oriel Ledger makes invoicing software for freelancers. Its team page shows nine people.",
    "Its help centre has a two-page refund policy. One page says 14 days, and the other says two weeks from the invoice.",
]


def different_files(one: Path, two: Path) -> list[str]:
    names = {str(file.relative_to(folder)) for folder in (one, two) for file in folder.rglob("*") if file.is_file()}
    return sorted(
        name
        for name in names
        if not (one / name).exists()
        or not (two / name).exists()
        or not filecmp.cmp(one / name, two / name, shallow=False)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true")
    live, version = parser.parse_args().live, commit()
    name = f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{'live' if live else 'scripted'}"
    if live:
        os.environ["FACTORY_MODEL_CACHE"] = "0"
        own = connect(read_settings().db)
    else:
        os.environ.update(KEYS)
    own_database = f"tiller_second_product_{os.getpid()}"
    engine = connect(database(own_database))
    empty(engine)
    with tempfile.TemporaryDirectory() as home:
        registry = Path(home) / "registry"
        shutil.copytree(REGISTRY, registry)
        shutil.copy(ENTRY, registry / "products" / "policy-check.yaml")
        changed = different_files(REGISTRY, registry)
        Sales.registry = registry
        sales = Sales(engine, FixedClock(MORNING))
    sales.outside.sources.companies.facts = FACTS | {"oriel": FACTS_OF_ORIEL}
    if live:
        models = connect_models(own, SystemClock(), scope=f"second-{name}:")
        for program in sales.worker.programs.values():
            program.office.models.router, program.office.models.scope = models.router, models.scope
    else:

        def words(data):
            said = data["thread"][-1]["text"]
            slot = next((id for id, day in DAYS.items() if day in said), None)
            if slot:
                return reply(book_slot=slot)
            price = "$300 per written review" if "review" in said else "$750 per accepted change"
            return reply(f"It costs {price}, and it has no customers yet. Would {' or '.join(DAYS.values())} suit you?")

        sales.brain["conversation"] = words
        sales.brain["outreach"] = lambda data: {"opener": "I read the public pages of your help centre.", "claims": []}

    try:
        for who, (company, company_name, product, _, _) in PEOPLE.items():
            sales.meet(who, company, company_name, product=product)
        for who, (company, _, _, _, slot) in PEOPLE.items():
            what = "the review" if who == "ines" else "it"
            address = f"{who}@{company}.example"
            sales.hears(f"What does {what} cost, and who uses it today?", sender=address)
            sales.hears(f"{DAYS[slot]} works for me.", sender=address)
        waited = {}
        prices = {"delivery-harness": "1500", "policy-check": "150"}
        for who, (_, _, product, scope, _) in PEOPLE.items():
            contract = f"c-{who}"
            sales.event("contract_signed", who, contract_id=contract, price_usd=prices[product], scope=scope)
            for id, revision, state in sales.rows(
                f"SELECT id, revision, state FROM actions WHERE kind = 'order_pilot' AND thread_key = '{who}'"
            ):
                waited[who] = {"before_the_owner_decided": state, "ordered": len(sales.outside.factory.orders)}
                with engine.begin() as conn:
                    decide(conn, sales.clock, id, revision, "approved", "meron")
            sales.work()
            sales.outside.factory.statuses[contract] = DeliveryStatus("live", "1.0.0", "gated", "green")
        watch_deliveries(engine, sales.clock, sales.outside.factory)
        sales.work()

        with engine.connect() as conn:

            def rows(query: str) -> list[dict]:
                return [dict(row) for row in conn.execute(text(query)).mappings()]

            result = {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "commit": version,
                "models": "live" if live else "scripted",
                "registry_files_that_differ": changed,
                "code_files_that_differ": git("status", "--porcelain", "--", "src").splitlines(),
                "agents": rows("SELECT id, version FROM registry_versions WHERE kind = 'agent' AND live ORDER BY id"),
                "runs_by_agent": rows(
                    "SELECT agent, state, count(*) AS runs FROM runs GROUP BY agent, state ORDER BY agent"
                ),
                "prospects": {},
            }
            for who, (_, company_name, product, _, _) in PEOPLE.items():
                order = next((one for one in sales.outside.factory.orders.values() if one.prospect == who), None)
                result["prospects"][who] = {
                    "company": company_name,
                    "product": product,
                    "ended_as": sales.state(who),
                    "calls_booked": sum(one.prospect == who for one in sales.outside.calendar.booked.values()),
                    "pilot": waited.get(who),
                    "ordered_at_usd": order and str(order.price_usd),
                    "runs": rows(
                        f"SELECT agent, state, count(*) AS runs FROM runs WHERE thread_key = '{who}'"
                        " GROUP BY agent, state ORDER BY min(id)"
                    ),
                    "actions": rows(
                        "SELECT kind, tier, state, reason, payload->>'template' AS template, stamps FROM actions"
                        f" WHERE thread_key = '{who}' ORDER BY id"
                    ),
                    "letters": [
                        {"subject": letter.subject, "body": letter.body}
                        for letter in sales.sent
                        if letter.prospect == who
                    ],
                }
        if live:
            with own.connect() as conn:
                calls, cost = conn.execute(
                    text("SELECT count(*), coalesce(sum(cost_usd), 0) FROM model_calls WHERE run_id LIKE :run"),
                    {"run": f"second-{name}:%"},
                ).one()
            result |= {"model_calls": calls, "cost_usd": round(cost, 4)}
    finally:
        engine.dispose()
        drop(own_database)
    ok = changed == ["products/policy-check.yaml"] and all(
        one["ended_as"] == "pilot_ordered" and one["calls_booked"] == 1 and one["letters"]
        for one in result["prospects"].values()
    )
    save(TRACES / "second-product" / f"{name}.json", result | {"passed": ok})
    for who, one in result["prospects"].items():
        print(who, one["product"], one["ended_as"], one["ordered_at_usd"], [run["agent"] for run in one["runs"]])
        for letter in one["letters"]:
            print(f"--- {letter['subject']}\n{letter['body']}\n")
    print(json.dumps({key: result.get(key) for key in ("registry_files_that_differ", "model_calls", "cost_usd")}))
    sys.exit(not ok)


if __name__ == "__main__":
    main()
