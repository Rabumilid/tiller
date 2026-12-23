"""One prospect in the sandbox, from the first message to a booked call and a signed pilot. Nobody real is written to.

    uv run python scripts/sandbox.py            # scripted answers, no model calls
    uv run python scripts/sandbox.py --live     # the free models in config/, with the keys in .env

It uses a database of its own, tiller_sandbox, and empties it first.
"""

import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from conftest import SERVER, empty  # noqa: E402
from sales import KEYS, Sales, reply  # noqa: E402
from support import T0  # noqa: E402

from tiller.clock import FixedClock  # noqa: E402
from tiller.db import connect, migrate  # noqa: E402
from tiller.models import connect_models  # noqa: E402

LINES = ["What does it cost, and has it worked for a real customer? We also need an Android app.",
         "Fair enough. Monday 28 December at 10:00 works for me."]


def database() -> str:
    with create_engine(SERVER, isolation_level="AUTOCOMMIT").connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = 'tiller_sandbox'")):
            conn.execute(text("CREATE DATABASE tiller_sandbox"))
    url = make_url(SERVER).set(database="tiller_sandbox").render_as_string(hide_password=False)
    migrate(url)
    return url


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="ask the real models")
    live = parser.parse_args().live
    if not live:
        os.environ.update(KEYS)
    engine = connect(database())
    empty(engine)
    sales = Sales(engine, FixedClock(T0))
    if live:
        for program in sales.worker.programs.values():
            program.office.models.router = connect_models(engine, sales.clock).router
    else:
        sales.brain.one_by_one("conversation", reply(
            "It costs $750 per accepted change. It has no real customers yet, and it does not build mobile apps. "
            "Would Monday 28 December at 10:00 or Tuesday at 15:00 suit you for a call?"), reply(book_slot="slot-1"))

    sales.meet()
    for line in LINES:
        show_new(sales)
        print(f"\n--- Priya writes\n{line}")
        sales.hears(line)
    show_new(sales)
    print(f"\nPriya's state: {sales.state()}. Calls booked: {len(sales.outside.calendar.booked)}.")
    sales.event("contract_signed", contract_id="c-1", price_usd="1500",
                scope="One desk for refund and skip requests on plant subscriptions, and one rule change after it is live.")

    print("\nAfter Priya signs a pilot, this waits for the owner (or was refused, or failed):")
    for row in sales.rows("SELECT 'action', state, reason FROM actions WHERE state <> 'sent' "
                          "UNION ALL SELECT 'run of ' || agent, state, error FROM runs WHERE state <> 'done'"):
        print("  ", *row)
    print("\nTokens per step:")
    for agent, tokens, sizes in sales.rows("SELECT agent, context->'seen'->>'tokens', context->'seen'->'sizes' "
                                           "FROM trace_steps WHERE reason = 'think' ORDER BY id"):
        print(f"  {agent:13}{tokens:>6}  {sizes}")
    [(calls, cost)] = sales.rows("SELECT count(*), coalesce(sum(cost_usd), 0) FROM model_calls WHERE outcome = 'ok'")
    print(f"\nModel calls: {calls}. Cost: ${cost:.4f}.")


def show_new(sales, shown=[0]):
    for message in sales.sent[shown[0]:]:
        print(f"\n--- Tiller writes: {message.subject}\n{message.body}")
    shown[0] = len(sales.sent)


if __name__ == "__main__":
    main()
