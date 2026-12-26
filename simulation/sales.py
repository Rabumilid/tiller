"""A small market for the tests. Everything is real except the outside world and the words of the models.

The registry, the gate, the claim checker, the router with its budgets and its ledger in Postgres all run as they do
live.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from model_router import ScriptedProvider
from sqlalchemy import text

from tiller.adapters.sandbox import Sandbox
from tiller.models import connect_models
from tiller.prospects import add_prospect
from tiller.registry.loader import load, make_live, save_version
from tiller.registry.reads import live
from tiller.service import make_worker
from tiller.triggers import receive
from tiller.triggers.inbox import receive_mail

REGISTRY = Path(__file__).parent.parent / "registry"
ADDIS = timezone(timedelta(hours=3))
SLOTS = [datetime(2026, 12, 28, 10, 0, tzinfo=ADDIS), datetime(2026, 12, 29, 15, 0, tzinfo=ADDIS)]
FACTS = {
    "fernlight": [
        "Fernlight sells subscription software to plant shops. Its about page shows a team of eighteen.",
        "Its help centre publishes the refund and skip rules for plant subscriptions.",
        "Its public changelog lists nine fixes to refund and skip rules this quarter.",
    ],
    "oriel": ["Oriel Ledger makes invoicing for freelancers."],
}

CLEAN = {"claims": [], "other_terms": [], "apology_or_correction": False}
SORTED = {"do_not_contact": [], "stricter": [], "promises": [], "looser": []}
REPLY = {
    "text": "",
    "claims": [],
    "book_slot": None,
    "declined": False,
    "stop_contact": False,
    "promises": [],
    "notes": [],
    "ask_the_owner": None,
}


def reply(text="", **fields):
    return REPLY | {"text": text} | fields


class Brain:
    """The words of each model. An answer is a value, or a function of what the model was shown."""

    def __init__(self):
        self.asked = []  # (who, system message, data)
        self.answers = {
            "research": {
                "fits": True,
                "fit": 80,
                "reason": "Nine refund and skip rules this quarter",
                "facts": ["Nine fixes to refund and skip rules this quarter"],
            },
            "lead": lambda data: {
                "write_to": [ready["id"] for ready in data["ready_prospects"]],
                "digest": "One prospect is ready.",
                "expected_calls": 1,
            },
            "outreach": {
                "opener": "Your changelog lists nine fixes to refund and skip rules this quarter.",
                "claims": [],
            },
            "checker": CLEAN,
            "summary": {"summary": "They asked about refunds and we answered."},
            "brief": SORTED,
            "owner": {"refuses": False},
            "pilot": {"brief": "A desk for refund and skip requests, and one change."},
        }

    def __setitem__(self, who, answer):
        self.answers[who] = answer

    def one_by_one(self, who, *answers):
        """These answers in turn. The last one repeats."""
        left = list(answers)

        def next_answer(data):
            answer = left.pop(0) if len(left) > 1 else left[0]
            return answer(data) if callable(answer) else answer

        self.answers[who] = next_answer

    def __call__(self, messages):
        system, data = messages[0]["content"], json.loads(messages[1]["content"])
        who = (
            system.split()[3]
            if system.startswith("You are the")
            else (
                "checker"
                if system.startswith("You check")
                else (
                    "brief"
                    if system.startswith("You sort")
                    else "owner"
                    if system.startswith("You read what the owner")
                    else "summary"
                )
            )
        )
        self.asked.append((who, system, data))
        answer = self.answers[who]
        return json.dumps(answer(data) if callable(answer) else answer)

    def saw(self, who):
        """The system message and the data of the last question to this agent."""
        return next((system, data) for name, system, data in reversed(self.asked) if name == who)

    def count(self, who):
        return sum(1 for name, _, _ in self.asked if name == who)


class Sales:
    registry = REGISTRY

    def __init__(self, engine, clock, fresh=True):
        """`fresh=False` goes on with what is in the database, as a restarted service does."""
        self.engine, self.clock, self.brain = engine, clock, Brain()
        if fresh:
            with engine.begin() as conn:
                load(conn, clock, self.registry)
                self.new_version(conn, "0.2.1")
        self.outside = Sandbox(slots=SLOTS, facts=FACTS)
        self.worker = self.new_worker()
        self.mails = 0

    def new_worker(self, **options):
        seconds = [0.0]

        async def sleep(wait):
            seconds[0] += wait

        script = ScriptedProvider(dict.fromkeys(("economy", "writer", "checker", "summary"), self.brain))
        models = connect_models(
            self.engine, self.clock, {"openai": script}, {"clock": lambda: seconds[0], "sleep": sleep}
        )
        return make_worker(
            self.engine,
            clock=self.clock,
            models=models,
            sources=self.outside.sources,
            ports=self.outside.ports,
            **options,
        )

    def new_version(self, conn, version, **changes):
        """Put a version of the product on sale, beside the one in the registry."""
        draft = live(conn, "product", "delivery-harness")
        product = type(draft).model_validate(draft.model_dump() | {"status": "live", "version": version} | changes)
        save_version(conn, self.clock, product)
        make_live(conn, product)

    def new_price(self, usd, version="0.2.2"):
        with self.engine.begin() as conn:
            self.new_version(conn, version, offer={"price_usd": usd, "unit": "accepted change"})

    def meet(self, id="priya", company="fernlight", name="Fernlight", product="delivery-harness"):
        with self.engine.begin() as conn:
            add_prospect(
                conn,
                self.clock,
                id=id,
                product=product,
                company=company,
                company_name=name,
                first_name=id.title(),
                role="Head of engineering",
                email=f"{id}@{company}.example",
            )
        self.work()

    def hears(self, body, sender="priya@fernlight.example", subject="Re: Rule-driven support work", work=True):
        self.clock.advance(timedelta(minutes=30))
        self.mails += 1
        with self.engine.begin() as conn:
            receive_mail(conn, self.clock, id=f"m{self.mails}", sender=sender, subject=subject, body=body)
        if work:
            self.work()
        self.clock.advance(timedelta(minutes=1))

    def event(self, kind, thread="priya", **payload):
        with self.engine.begin() as conn:
            receive(conn, self.clock, "owner", f"{kind}-{payload}", kind, thread, payload)
        self.work()

    def work(self):
        self.worker.work_until_idle()

    def rows(self, query):
        with self.engine.connect() as conn:
            return conn.execute(text(query)).all()

    def state(self, id="priya"):
        [(state,)] = self.rows(f"SELECT state FROM prospects WHERE id = '{id}'")
        return state

    @property
    def sent(self):
        return [message for _, message in self.outside.mail.sent]
