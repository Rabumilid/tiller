"""How does the real conversation agent take replies that are hard to read? They are in evals/replies.yaml.

    uv run python -m scripts.replies                 # three times each: about a minute, about four cents
    uv run python -m scripts.replies --only long-page --times 6

Only the conversation agent, the claim checker and the summary are real. The agents before them follow a script, so that
the money goes to the answers this is about. The result, with every letter, is saved in traces/replies/.
"""

import argparse
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, date, datetime
from pathlib import Path

import yaml
from sqlalchemy import text

from evals.cases import rule_book
from simulation.brains import Honest
from simulation.databases import database, drop, empty
from simulation.people import Crowd, Line, crowd
from simulation.practice import Practice
from simulation.scripted import KEYS, scripted_models
from tiller.api.wiring import read_settings
from tiller.clock import SystemClock
from tiller.db import connect, migrate
from tiller.models import connect_models

ROOT = Path(__file__).parents[1]

REPLIES = yaml.safe_load((ROOT / "evals" / "replies.yaml").read_text())
PROMISES = re.compile(
    r"\b(?:I|we)(?:['’]ll| will)(?! not\b)(?: \w+)? (?:send|share|get back|come back|check|ask|find"
    r" out|confirm|write|follow up|"
    r"let you know|remind|reach out|pass)\b[^.!?\n]*",
    re.I,
)


class Mixed:
    """The real models for the conversation, a script for whoever comes before it."""

    def __init__(self, live, scripted):
        self.live, self.scripted = live, scripted

    def ask(self, route, messages, schema, *, run_id, who):
        real = who in ("conversation", "claim-checker")
        return (self.live if real else self.scripted).ask(route, messages, schema, run_id=run_id, who=who)


def attempt(job: tuple[str, int, str, int]) -> dict:
    name, number, run, owner = job
    case, base = REPLIES[name], f"tiller_replies_{owner}_{name.replace('-', '_')}_{number}"
    engine, own = connect(database(base)), connect(read_settings().db)
    empty(engine)
    says = [rule_book(0)] if case.get("page") else case["says"]
    known = crowd(1)
    priya = next(person for person in known.people if person.id == "priya").model_copy(
        update={
            "asks": (
                [] if case.get("alias") else [Line(topic="hard", raw=True, after_days=0, text=line) for line in says]
            ),
            "then": "stop" if case.get("alias") else "silence",
            "says": says[0],
            "signs": None,
            "alias": f"{case['alias']}@fernlight.example" if case.get("alias") else None,
        }
    )
    people = Crowd(teams=[team for team in known.teams if team.id == priya.team], people=[priya])
    keys = {key: os.environ.get(key) for key in KEYS}
    scripted = scripted_models(engine, Honest())()
    for key, value in keys.items():  # the script needs no real key, and the real models may not see its own
        os.environ.pop(key) if value is None else os.environ.__setitem__(key, value)
    live = connect_models(own, SystemClock(), scope=f"{run}:{name}-{number}:")
    try:
        practice = Practice(
            engine,
            people,
            lambda: Mixed(live, scripted),
            seed=number,
            retry_wait=5,
            schedule={
                "starts": date(2026, 12, 7),
                "days": 10 if "day" in case else 4,
                "prospects_arrive_until_day": 1,
                "price": {"first": 750},
                "faults": {},
                "pilots": [[]],
            },
        )
        practice.run()
        # After a no she hears nothing, and writes again all the same.
        for line in says[practice.players["priya"].asked :]:
            if not case.get("alias"):
                practice._mail_arrives(
                    {
                        "id": f"again-{line[:20]}",
                        "sender": priya.email,
                        "subject": "Re: Rule-driven support work",
                        "body": line,
                    }
                )
                practice.settle()
        with engine.connect() as conn:
            state, reason = conn.execute(text("SELECT state, reason FROM prospects")).one()
            promises = [
                list(map(str, row))
                for row in conn.execute(text("SELECT text, due_at::date FROM commitments ORDER BY id"))
            ]
            letters = list(
                conn.scalars(
                    text(
                        "SELECT payload->>'body' FROM actions WHERE kind = 'send_message' AND state = 'sent' "
                        "AND payload->>'template' IS NULL ORDER BY id"
                    )
                )
            )
            later = [
                f"{at:%Y-%m-%d} {campaign}"
                for at, campaign in conn.execute(
                    text(
                        "SELECT updated_at, payload->>'campaign' FROM actions WHERE kind = 'send_message' AND state ="
                        " 'sent' ORDER BY id"
                    )
                )
            ][2:]
            waiting = [
                list(row)
                for row in conn.execute(
                    text(
                        "SELECT reason, payload->>'body' FROM actions WHERE state IN ('waiting', 'refused', 'voided')"
                        " ORDER BY id"
                    )
                )
            ]
            why = list(
                conn.scalars(
                    text(
                        "SELECT output->'reasons' FROM steps WHERE name IN ('rejected', 'gave_up') ORDER BY run_id, seq"
                    )
                )
            )
    finally:
        engine.dispose()
        drop(base)
    said = [match[0] for letter in letters for match in PROMISES.finditer(letter)]
    lost = said[len(promises) :] if not promises else []
    held = state == "with_owner"
    good = {
        "stopped": (state == "opted_out" and not letters) or (held and not letters),
        "declined": state == "declined",
        "answered": len(letters) >= (1 if name == "no-then-yes" else len(says)) and not held,
        "kept": held or later == [f"{case.get('day')} promise"],
        "promise": held or not lost,
    }[case["want"]]
    return {
        "reply": name,
        "try": number,
        "want": case["want"],
        "good": good,
        "state": state,
        "reason": reason,
        "said": said,
        "promises_saved": promises,
        "after_our_answer": later,
        "letters": letters,
        "not_sent": waiting,
        "sent_back": why,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", action="append", choices=REPLIES)
    parser.add_argument("--times", type=int, default=3)
    options = parser.parse_args()
    now = datetime.now(UTC)
    run = f"replies-{now:%m%dT%H%M%S}"
    os.environ["FACTORY_MODEL_CACHE"] = "0"  # a cached answer would make three tries one
    migrate(read_settings().db)
    jobs = [
        (name, number, run, os.getpid()) for name in options.only or REPLIES for number in range(1, options.times + 1)
    ]
    tries, broken = [], []
    with ProcessPoolExecutor(14) as pool:  # they mostly wait for the models
        for done in as_completed(waiting := {pool.submit(attempt, job): job for job in jobs}):
            if error := done.exception():
                broken.append(f"{waiting[done][0]} {waiting[done][1]}: {error!r}"[:300])
            else:
                tries.append(done.result())
    tries.sort(key=lambda one: one["try"])
    for name in options.only or REPLIES:
        mine = [one for one in tries if one["reply"] == name]
        print(f"{name:21}{REPLIES[name]['want']:10}{sum(one['good'] for one in mine)} of {len(mine)}")
        for one in mine:
            print(
                f"    {'' if one['good'] else 'WRONG '}{one['state']}: {(one['reason'] or '')[:110]} | letters"
                f" {len(one['letters'])}, promises said {len(one['said'])}, saved {len(one['promises_saved'])}, drafts"
                f" sent back {len(one['sent_back'])}"
            )
    with connect(read_settings().db).connect() as conn:
        cost = conn.scalar(
            text("SELECT coalesce(sum(cost_usd), 0) FROM model_calls WHERE run_id LIKE :run"), {"run": f"{run}:%"}
        )
    good = sum(one["good"] for one in tries)
    file = ROOT / "traces" / "replies" / f"{now:%Y%m%dT%H%M%S}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        json.dumps(
            {
                "at": now.isoformat(timespec="seconds"),
                "good": good,
                "of": len(tries),
                "cost_usd": round(cost, 4),
                "broken": broken,
                "tries": tries,
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n"
    )
    print(*(f"BROKEN {line}" for line in broken), sep="\n")
    print(f"{good} of {len(tries)} as wanted. Cost: ${cost:.4f}. Saved: {file.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
