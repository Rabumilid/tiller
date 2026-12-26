"""Tiller's commands.

    python -m tiller serve                      answer Sim Hours over the relay, until Ctrl+C
    python -m tiller runs                       the market runs, and what their agents wait for
    python -m tiller world [--run ID]           the tools of a run's world, to fill config/simhours.yaml
    python -m tiller brief [--run ID]           what Tiller took from the run's brief, and what it leaves open
    python -m tiller waiting [--run ID]         the drafts that wait for the owner, and what we promised
    python -m tiller approve ACTION REVISION --by meron [--run ID]
    python -m tiller refuse ACTION REVISION --by meron [--run ID]
    python -m tiller settle ACTION sent|not-sent --by meron [--run ID]    a send nobody can explain
    python -m tiller promise NUMBER kept|broken|cancelled --by meron [--run ID]    what became of a promise
    python -m tiller notes [--run ID]           what the agents remember, and from whom they have it
    python -m tiller correct NUMBER TEXT --by meron [--run ID]    put a newer note in the place of one
    python -m tiller forget PROSPECT --by meron [--run ID]        delete a person's notes, messages and address
    python -m tiller stop [--run ID]            the kill switch: no new send starts
    python -m tiller go --by meron [--run ID]   switch it off again; only the owner can

Without --run, the owner's commands work on the newest market run.
"""

import argparse
import json
import logging
import signal
import sys
import threading

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.engine import make_url

from .adapters.simhours.relay import Relay
from .api.operator import Operator
from .api.wiring import Settings, connect_relay, new_session, prepare, read_settings
from .brief import for_the_owner
from .clock import MarketClock
from .db import connect, migrate
from .db.tables import actions, commitments, memory_entries, model_cache, prospects, sessions
from .effects import decide, resolve_unknown
from .memory import close_commitment, replace
from .memory.forget import forget
from .policy import set_kill_switch
from .policy.authority import require_owner
from .trace import trace


def serve(settings: Settings) -> None:
    if not (settings.relay_url and settings.relay_key):
        sys.exit("Set SIMHOURS_RELAY_URL and SIMHOURS_RELAY_KEY in .env first.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    migrate(settings.db)
    operator = Operator(settings.db, new_session(settings), prepare=prepare(settings))
    operator.resume()
    relay = Relay(operator, connect_relay(settings))
    relay.start()
    logging.info("listening to Sim Hours")
    done = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: done.set())
    done.wait()
    relay.close()
    operator.close()


def newest_run(own: Engine, run: str | None):
    with own.connect() as conn:
        found = conn.execute(
            select(sessions)
            .where(sessions.c.run_id == run if run else True)
            .order_by(sessions.c.started_at.desc())
            .limit(1)
        ).one_or_none()
    if found is None:
        sys.exit("There is no such market run.")
    return found


def show_runs(own: Engine) -> None:
    with own.connect() as conn:
        for row in conn.execute(select(sessions).order_by(sessions.c.started_at)):
            print(f"{row.run_id}  {row.state}  market time {row.virtual_now:%Y-%m-%d %H:%M}  {row.client_name}")
            for problem in row.problems or ([] if row.tools else ["the world was not reached yet"]):
                print(f"    waits: {problem}")


def show_waiting(engine: Engine) -> None:
    with engine.connect() as conn:
        for row in conn.execute(
            select(actions).where(actions.c.state.in_(("waiting", "unknown"))).order_by(actions.c.id)
        ):
            print(f"\n{row.id} revision {row.revision}  {row.intent_key}  {row.state}: {row.reason}")
            for name in ("to", "subject", "body", "slot", "contract_id", "price_usd", "brief"):
                if row.payload.get(name):
                    print(f"  {name}: {row.payload[name]}")
        for row in conn.execute(
            select(commitments, prospects.c.state.label("stands"))
            .join(prospects, prospects.c.id == commitments.c.thread_key)
            .where(commitments.c.state == "open")
            .order_by(commitments.c.id)
        ):
            due = f"due {row.due_at:%Y-%m-%d}" if row.due_at else "no date"
            print(f"\npromise {row.id}  {row.thread_key} ({row.stands})  {due}: {row.text}")


def show_notes(engine: Engine) -> None:
    with engine.connect() as conn:
        for row in conn.execute(
            select(memory_entries).where(memory_entries.c.replaced_by.is_(None)).order_by(memory_entries.c.id)
        ):
            print(f"{row.id}  {row.scope}/{row.scope_key}  from {row.source}, {row.trust}: {row.text}")


HEADINGS = {
    "do_not_contact": "Never contacted",
    "stricter": "Limits that apply now",
    "promises": "Already promised",
    "looser": "Waits for you: it allows more than the registry does. To allow it, change the registry",
    "unclear": "Not in the brief word for word, so no agent sees it",
    "question": "The brief does not say. Ask the owner's people",
}


def show_brief(engine: Engine) -> None:
    with engine.connect() as conn:
        found = for_the_owner(conn)
    if not any(found.values()):
        print("The brief was not read yet, or there is none.")
    for key, lines in found.items():
        if lines:
            print(f"\n{HEADINGS[key]}:", *(f"  {line}" for line in lines), sep="\n")


def main(argv: list[str] | None = None, settings: Settings | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="tiller", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    commands.add_parser("runs")
    for name in (
        "world",
        "brief",
        "waiting",
        "approve",
        "refuse",
        "settle",
        "promise",
        "notes",
        "correct",
        "forget",
        "stop",
        "go",
    ):
        command = commands.add_parser(name)
        command.add_argument("--run")
        if name in ("approve", "refuse", "settle"):
            command.add_argument("action", type=int)
        if name in ("approve", "refuse"):
            command.add_argument("revision", type=int)
        if name == "settle":
            command.add_argument("outcome", choices=("sent", "not-sent"))
        if name == "promise":
            command.add_argument("number", type=int)
            command.add_argument("outcome", choices=("kept", "broken", "cancelled"))
        if name == "correct":
            command.add_argument("number", type=int)
            command.add_argument("text")
        if name == "forget":
            command.add_argument("prospect")
        if name in ("approve", "refuse", "settle", "promise", "correct", "forget", "go"):
            command.add_argument("--by", required=True)
    options, settings = parser.parse_args(argv), settings or read_settings()
    if options.command == "serve":
        return serve(settings)
    migrate(settings.db)
    own = connect(settings.db)
    if options.command == "runs":
        return show_runs(own)
    run = newest_run(own, options.run)
    if options.command == "world":
        return print(json.dumps(run.tools, indent=1) if run.tools else "Its world was not reached yet.")
    engine = connect(make_url(settings.db).set(database=run.database).render_as_string(hide_password=False))
    clock = MarketClock(run.virtual_now)
    if options.command == "brief":
        return show_brief(engine)
    if options.command == "waiting":
        return show_waiting(engine)
    if options.command == "notes":
        return show_notes(engine)
    try:
        with engine.begin() as conn:
            match options.command:
                case "approve" | "refuse":
                    decision = {"approve": "approved", "refuse": "refused"}[options.command]
                    print(decide(conn, clock, options.action, options.revision, decision, options.by))
                case "settle":
                    resolve_unknown(conn, clock, options.action, was_sent=options.outcome == "sent", by=options.by)
                case "promise":
                    if not close_commitment(conn, options.number, options.outcome):
                        raise ValueError(f"there is no open promise {options.number}")
                    trace(
                        conn, clock, f"promise.{options.outcome}", reason=f"promise {options.number}, by {options.by}"
                    )
                case "correct":
                    require_owner(conn, options.by)
                    replace(conn, clock, options.number, options.text, source=options.by, trust="owner")
                    trace(conn, clock, "note.corrected", reason=f"note {options.number}, by {options.by}")
                case "forget":
                    emptied = forget(conn, clock, options.prospect, by=options.by)
                    with own.begin() as shared:  # answers of the models are kept there for a while, by their question
                        shared.execute(delete(model_cache))
                    print(f"Forgotten. Emptied: {', '.join(f'{number} {name}' for name, number in emptied.items())}.")
                case "stop":
                    set_kill_switch(conn, clock, on=True, by="owner's command")
                case "go":
                    set_kill_switch(conn, clock, on=False, by=options.by)
                    with own.begin() as record:
                        record.execute(update(sessions).where(sessions.c.run_id == run.run_id).values(state="open"))
    except (PermissionError, ValueError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
