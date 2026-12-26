"""Kills real worker processes with SIGKILL, starts another one, and saves what the database held at each moment.

    uv run python -m scripts.restarts        # about a minute; no model is called

The mail provider is a small HTTP server that does not drop repeats, so a second send would show. Three parts:

1. One message, and a worker killed at every named point on its way, in the middle of the call to the provider, and again
   while the next worker clears up after the first.
2. The same message, and a worker that is frozen with SIGSTOP and wakes up after another one has cleared up. Then the same
   without the lock that stops a second send, and with a connection that Postgres has given up: both must send twice.
3. Memory: a worker is killed in the middle of a conversation. The next one is a new process that knows only the database.

The result is saved in traces/restarts/, and the script fails when a message went out twice or not at all.
"""

import json
import os
import signal
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from scripts.saved import TRACES, commit, save
from simulation.crashes import (
    PAST_THE_LEASE,
    POINTS,
    RECOVERY,
    T0,
    Provider,
    cut_off,
    freeze,
    let_go,
    make_worker,
    processes,
    run_and_kill,
)
from simulation.databases import database, drop, empty
from simulation.sales import Sales, reply
from simulation.scripted import KEYS
from tiller.clock import FixedClock
from tiller.db import connect
from tiller.effects import dispatcher
from tiller.memory import remember
from tiller.registry.loader import load, make_live, save_version
from tiller.registry.reads import live
from tiller.triggers import receive

NAME = f"tiller_restarts_{os.getpid()}"
KEY = "lucia:week3:1"
MORNING = datetime(2026, 12, 24, 6, 12, tzinfo=UTC)


def held(engine) -> dict:
    """What a new worker finds: nothing else survives the old one."""
    with engine.connect() as conn:
        return {
            "runs": [dict(row) for row in conn.execute(text("SELECT id, state, attempts FROM runs")).mappings()],
            "steps_saved": list(conn.scalars(text("SELECT name FROM steps ORDER BY run_id, seq"))),
            "action": conn.scalar(text("SELECT state FROM actions")),
            "receipt": conn.scalar(text("SELECT receipt->>'provider_id' FROM actions")),
        }


def start_again(engine) -> None:
    empty(engine)
    with engine.begin() as conn:
        load(conn, FixedClock(T0), Sales.registry)
        product = live(conn, "product", "delivery-harness").model_copy(update={"version": "1.0.0"})
        save_version(conn, FixedClock(T0), product)
        make_live(conn, product)
        receive(conn, FixedClock(T0), "timer", "followup-1", "timer", "lucia", {})


def one_message(engine, url: str, provider: Provider) -> list[dict]:
    plans = [(point, None, False) for point in POINTS] + [("in the call to the provider", None, True)]
    plans += [("in the call to the provider", second, True) for second in RECOVERY]
    plans += [("send.checked", second, False) for second in RECOVERY]
    rows = []
    for first, second, in_the_call in plans:
        start_again(engine)
        provider.sent.clear()
        provider.kill_on_accept = in_the_call
        now = T0
        killed = [run_and_kill(url, provider.url, now, "nowhere" if in_the_call else first)]
        after = [held(engine)]
        if second:
            now += PAST_THE_LEASE
            killed.append(run_and_kill(url, provider.url, now, second))
            after.append(held(engine))
        now += PAST_THE_LEASE
        make_worker(engine, provider.url, FixedClock(now)).work_until_idle()
        with engine.connect() as conn:
            history = [
                dict(row) for row in conn.execute(text("SELECT what, reason FROM trace_steps ORDER BY id")).mappings()
            ]
        rows.append(
            {
                "killed_at": [first] + ([second] if second else []),
                "really_killed": killed,
                "found_after_each_kill": after,
                "after_the_restart": held(engine),
                "mails_at_the_provider": len(provider.sent),
                "history": history,
            }
        )
        print(f"{' then '.join(rows[-1]['killed_at']):60}{len(provider.sent)} mail")
    return rows


FROZEN = ["send.claimed", "send.checked", "send.calling", "send.returned", "send.before_receipt_commit"]


def one_frozen(engine, url: str, provider: Provider, point: str, then: str = "woken") -> dict:
    """The first worker's clock stands still while it is frozen, so only the database can tell it that it is late."""
    start_again(engine)
    provider.sent.clear()
    sleeper = freeze(url, provider.url, T0, point)
    if then == "cut off, then woken":
        cut_off(engine)
    late = T0 + PAST_THE_LEASE
    real = dispatcher._hold
    if then == "woken, without the lock":
        dispatcher._hold = lambda conn, row: True
    try:
        make_worker(engine, provider.url, FixedClock(late)).work_until_idle()
    finally:
        dispatcher._hold = real
    meanwhile = {"mails": len(provider.sent), "action": held(engine)["action"]}
    os.kill(sleeper.pid, signal.SIGKILL if then == "killed" else signal.SIGCONT)
    sleeper.join(20)
    if then == "killed":
        let_go(url)
    make_worker(engine, provider.url, FixedClock(late + PAST_THE_LEASE)).work_until_idle()
    with engine.connect() as conn:
        history = [
            dict(row) for row in conn.execute(text("SELECT what, reason FROM trace_steps ORDER BY id")).mappings()
        ]
    print(f"{f'frozen at {point}, {then}':60}{len(provider.sent)} mail")
    return {
        "frozen_at": point,
        "then": then,
        "when_another_worker_had_cleared_up": meanwhile,
        "in_the_end": held(engine),
        "mails_at_the_provider": len(provider.sent),
        "history": history,
    }


def frozen(engine, url: str, provider: Provider) -> dict:
    return {
        "with_the_lock": [one_frozen(engine, url, provider, point) for point in FROZEN]
        + [one_frozen(engine, url, provider, point, "killed") for point in FROZEN],
        "without_the_lock": one_frozen(engine, url, provider, "send.calling", "woken, without the lock"),
        "known_gap": one_frozen(engine, url, provider, "send.calling", "cut off, then woken"),
    }


# A conversation in two processes. The first one is killed after its first answer.

FIRST = "Do you have a rule template? Please write only by mail, I am in the greenhouse all day."
SECOND = "By the way, on which day did you want to send me that template?"


def _talk_and_die(url: str) -> None:
    engine = connect(url)
    sales = Sales(engine, FixedClock(MORNING))
    sales.brain["conversation"] = reply(
        "Yes. I will send you our one-page rule template on 29 December.",
        notes=["Prefers mail, and is in the greenhouse all day"],
        promises=[{"text": "Send Priya the one-page rule template", "due": "2026-12-29"}],
    )
    sales.meet()
    sales.hears(FIRST)
    with engine.begin() as conn:
        remember(
            conn, sales.clock, "own_work", "lead", "Fernlight answered within a day.", source="run:3", trust="observed"
        )
    os.kill(os.getpid(), signal.SIGKILL)


def _go_on(url: str, results) -> None:
    engine = connect(url)
    clock = FixedClock(MORNING + timedelta(hours=3))
    sales = Sales(engine, clock, fresh=False)

    def from_memory(data):
        due = [promise["due"] for promise in data["promises_we_made"]]
        return reply(f"On {due[0]}, as promised." if due else "I do not know of a promise.")

    sales.brain["conversation"] = from_memory
    sales.mails = 1
    sales.hears(SECOND)
    system, data = sales.brain.saw("conversation")
    results.put({"process": os.getpid(), "system": system, "data": data, "answer": sales.sent[-1].body})


def memory(engine, url: str) -> dict:
    empty(engine)
    first = processes.Process(target=_talk_and_die, args=(url,))
    first.start()
    first.join(30)
    with engine.connect() as conn:
        found = {
            table: [dict(row) for row in conn.execute(text(query)).mappings()]
            for table, query in {
                "notes": "SELECT scope, scope_key, text, source, trust FROM memory_entries ORDER BY id",
                "promises": "SELECT thread_key, text, due_at, state FROM commitments ORDER BY id",
                "letters": "SELECT thread_key, payload->>'body' AS body FROM actions WHERE kind = 'send_message' ORDER BY id",
            }.items()
        }
    results = processes.Queue()
    second = processes.Process(target=_go_on, args=(url, results))
    second.start()
    later = results.get(timeout=30)
    second.join(30)
    return {
        "first_process": {"id": first.pid, "ended_by": signal.Signals(-first.exitcode).name},
        "left_in_the_database": found,
        "second_process": {
            "id": later["process"],
            "was_asked": SECOND,
            "saw": {name: later["data"].get(name) for name in ("prospect_notes", "promises_we_made", "thread")},
            "answered": later["answer"],
        },
    }


def main():
    os.environ.update(KEYS)
    url = database(NAME)
    engine, provider = connect(url), Provider()
    try:
        one = one_message(engine, url, provider)
        ice = frozen(engine, url, provider)
        kept = memory(engine, url)
    finally:
        provider.close()
        engine.dispose()
        drop(NAME)
    wrong = [
        row["killed_at"]
        for row in one
        if row["mails_at_the_provider"] != 1
        or row["after_the_restart"]["action"] != "sent"
        or row["after_the_restart"]["steps_saved"] != ["read", "draft", "note"]
        or not all(row["really_killed"])
    ]
    woken = ice["with_the_lock"]
    wrong += [
        row["frozen_at"] for row in woken if row["mails_at_the_provider"] != 1 or row["in_the_end"]["action"] != "sent"
    ]
    unproven = any(ice[name]["mails_at_the_provider"] != 2 for name in ("without_the_lock", "known_gap"))
    forgotten = "29" not in kept["second_process"]["answered"]
    result = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit(),
        "plans": len(one),
        "kills": sum(len(row["killed_at"]) for row in one),
        "sent_exactly_once": sum(row["mails_at_the_provider"] == 1 for row in one),
        "freezes": len(woken),
        "frozen_sent_exactly_once": sum(row["mails_at_the_provider"] == 1 for row in woken),
        "wrong": wrong,
        "memory_kept": not forgotten,
        "one_message": one,
        "frozen": ice,
        "memory": kept,
    }
    save(TRACES / "restarts" / f"{datetime.now(UTC):%Y%m%dT%H%M%S}.json", result)
    print(json.dumps(kept["second_process"]["answered"]))
    print(f"{result['kills']} kills in {len(one)} plans; sent exactly once: {result['sent_exactly_once']}.")
    sys.exit(bool(wrong or forgotten or unproven))


if __name__ == "__main__":
    main()
