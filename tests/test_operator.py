"""The operator contract, from the relay to the market's world and back. Only Sim Hours and the models are played."""

import os
import time
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest
from model_router import ScriptedProvider
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from simulation.databases import empty
from simulation.fake_simhours import BINDINGS, Inbox, World, until
from simulation.sales import FACTS, REGISTRY, SLOTS, Brain, Sales, reply
from simulation.scripted import KEYS
from tiller.adapters.simhours.relay import Relay
from tiller.api.operator import Operator
from tiller.api.wiring import Settings, new_session, prepare

NOW = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
CHECK = {  # exactly what a contract check sent on 2026-12-23
    "start_session": {
        "goal": {"text": "check-text", "measure": "check-measure"},
        "brief": "check-brief",
        "world": {"mcp_url": "check-mcp_url", "expires_at": "2026-01-05T08:00:00+00:00"},
        "run_id": "check-run_id",
        "client_name": "check-client_name",
        "virtual_now": "2026-01-05T08:00:00+00:00",
    },
    "deliver": {
        "kind": "check-kind",
        "payload": {},
        "event_id": "check-event_id",
        "virtual_now": "2026-01-05T08:00:00+00:00",
    },
    "stop": {"reason": "check-reason", "stop_id": "check-stop_id", "virtual_now": "2026-01-05T08:00:00+00:00"},
}
PRIYA = {
    "id": "priya",
    "company": "fernlight",
    "company_name": "Fernlight",
    "first_name": "Priya",
    "role": "Head of engineering",
    "email": "priya@fernlight.example",
}
numbers = count(1)


class Market:
    def __init__(self, url, folder):
        self.url, self.run = url, f"t{os.getpid()}-{next(numbers)}"
        self.bindings = folder / "simhours.yaml"
        self.bindings.write_text(BINDINGS)
        self.settings = Settings(db=url, bindings=self.bindings, registry=REGISTRY)
        self.world = World({f"slot-{n}": at.isoformat() for n, at in enumerate(SLOTS, 1)}, FACTS)
        self.brain, self.now, self.events, self.brief = Brain(), NOW, count(1), "Four weeks."
        self.open()

    def open(self, patience=20.0):
        """Start Tiller, as after a restart: only the databases are the same."""
        script = ScriptedProvider(dict.fromkeys(("economy", "writer", "checker", "summary"), self.brain))
        make = new_session(self.settings, self.world.client, providers={"openai": script})

        def sell(engine, clock):
            prepare(self.settings)(engine, clock)
            sales = Sales.__new__(Sales)
            sales.clock = clock
            with engine.begin() as conn:
                sales.new_version(conn, "0.2.1")

        self.inbox = Inbox()
        self.operator = Operator(self.url, make, prepare=sell, patience=patience)
        self.operator.resume()
        self.relay = Relay(self.operator, self.inbox.client)
        self.relay.start()

    def close(self):
        self.relay.closing.set()
        self.relay.close()
        self.operator.close()

    def start(self):
        world = {
            "mcp_url": "https://market.test/mcp",
            "token": "secret-door-token",
            "expires_at": "2027-01-01T00:00:00Z",
        }
        return self.inbox.ask(
            "start_session",
            {
                "run_id": self.run,
                "client_name": "Millrace",
                "goal": {"text": "Book calls", "measure": "calls", "target": 6},
                "brief": self.brief,
                "world": world,
                "virtual_now": self.now.isoformat(),
            },
            run_id=self.run,
        )

    def event(self, kind, payload, *, id=None, after=timedelta(minutes=30)):
        self.now += after
        id = id or f"e{next(self.events)}"
        return self.inbox.ask(
            "deliver",
            {"event_id": id, "kind": kind, "payload": payload, "virtual_now": self.now.isoformat()},
            run_id=self.run,
        )["status"]

    def writes(self, body, **options):
        return self.event("mail.received", {"from": PRIYA["email"], "subject": "Re: Rules", "text": body}, **options)

    def rows(self, query):
        with self.operator.sessions[self.run].engine.connect() as conn:
            return conn.execute(text(query)).all()


@pytest.fixture
def market(db_url, session_engine, tmp_path, monkeypatch):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    empty(session_engine)
    market = Market(db_url, tmp_path)
    yield market
    market.close()
    with create_engine(db_url, isolation_level="AUTOCOMMIT").connect() as conn:
        for name in conn.scalars(text("SELECT database FROM sessions")).all():
            assert name.startswith("tiller_run_t") and name != make_url(db_url).database
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


def test_a_contract_check_passes_without_a_run(market):
    ask = market.inbox.ask
    assert ask("describe", kind="health") == {
        "contract": "operator",
        "contract_version": "1",
        "name": "tiller",
        "version": "0.3.0",
    }
    for _ in range(2):
        assert ask("start_session", CHECK["start_session"]) == {"accepted": True}
        assert ask("deliver", CHECK["deliver"]) == {"event_id": "check-event_id", "status": "ignored"}
        assert ask("status") == {"state": "idle"}
        assert ask("stop", CHECK["stop"]) == {"stopped": True}
    assert market.operator.sessions == {}
    assert ask("dance")["error"]["code"] == "unknown_tool"
    assert ask("deliver", {"event_id": "e"})["error"] == {
        "code": "invalid_arguments",
        "message": "check kind, payload, virtual_now",
    }


def test_one_prospect_from_the_listing_to_a_booked_call(market):
    assert market.start() == {"accepted": True}
    assert market.event("lead.listed", PRIYA) == "handled"
    until(lambda: len(market.world.sent) == 1)
    market.brain["conversation"] = reply(book_slot="slot-1")
    assert market.writes("Monday at 10:00 works for me.") == "handled"
    until(lambda: len(market.world.sent) == 2)
    assert list(market.world.booked.values()) == ["slot-1"]
    assert market.world.arrivals == 2
    until(lambda: market.inbox.ask("status", run_id=market.run) == {"state": "idle"})


def test_a_repeated_event_gets_the_first_answer_and_does_nothing(market):
    market.start()
    market.event("lead.listed", PRIYA)
    until(lambda: market.world.sent)
    market.brain["conversation"] = reply("It costs $750 per accepted change.")
    first = market.writes("What does it cost?", id="e-cost")
    sent = until(lambda: len(market.world.sent) == 2) and market.world.arrivals
    assert [market.writes("What does it cost?", id="e-cost") for _ in range(3)] == [first] * 3
    assert market.start() == {"accepted": True}
    assert market.world.arrivals == sent and market.brain.count("conversation") == 1


def test_a_contract_check_never_touches_an_open_run(market):
    market.start()
    market.inbox.ask("stop", CHECK["stop"])
    market.inbox.ask("deliver", CHECK["deliver"])
    assert market.inbox.ask("status", run_id=market.run)["state"] != "stopped"
    assert market.rows("SELECT count(*) FROM events") == [(0,)]
    assert market.event("lead.listed", PRIYA) == "handled"


@pytest.mark.parametrize("named", [True, False])
def test_stop_ends_the_sends_and_a_restart_does_not_undo_it(market, named):
    market.start()
    run = {"run_id": market.run} if named else {}
    stop = {"stop_id": "s1", "reason": "enough", "virtual_now": NOW.isoformat()}
    assert market.inbox.ask("stop", stop, **run) == {"stopped": True}
    assert market.event("lead.listed", PRIYA) == "ignored"
    assert market.inbox.ask("stop", stop, **run) == {"stopped": True}
    market.close()
    market.open()
    assert market.inbox.ask("status", run_id=market.run) == {"state": "stopped"}
    assert market.start() == {"accepted": True}  # a late repeat of the start
    assert market.inbox.ask("status", run_id=market.run) == {"state": "stopped"}
    assert market.world.sent == {}


def test_a_stop_that_names_no_run_stops_every_run(market):
    market.start()
    first, market.run = market.run, f"{market.run}-2"
    market.start()
    market.inbox.ask("stop", {"stop_id": "s1", "reason": "enough", "virtual_now": NOW.isoformat()})
    assert [market.inbox.ask("status", run_id=run)["state"] for run in (first, market.run)] == ["stopped"] * 2


@pytest.mark.parametrize("kind", ["contract_signed", "message_received", "prospect_added"])
def test_a_market_cannot_name_one_of_tillers_own_triggers(market, kind):
    market.start()
    until(lambda: market.operator.sessions[market.run].market)
    assert market.event(kind, PRIYA) == "ignored"
    until(lambda: market.rows("SELECT state FROM events") == [("unrouted",)])
    assert market.rows("SELECT count(*) FROM runs") == [(0,)]


def test_nothing_is_guessed_when_a_tool_is_not_bound(market):
    market.bindings.write_text("actions: {}")
    market.start()
    assert market.event("lead.listed", PRIYA) == "deferred"
    session = market.operator.sessions[market.run]
    until(lambda: session.market)
    assert "action send_message is not bound" in session.market.problems
    assert market.world.sent == {} and market.rows("SELECT count(*) FROM runs") == [(0,)]
    market.bindings.write_text(BINDINGS)  # filled while the run is open: what waited is read now
    until(lambda: market.world.sent)


def test_no_agent_starts_while_one_tool_is_missing(market):
    market.bindings.write_text(BINDINGS.replace("  book_call:", "  book_nothing:"))
    market.start()
    session = market.operator.sessions[market.run]
    until(lambda: session.market)
    assert market.event("lead.listed", PRIYA) == "deferred"
    time.sleep(1.5)  # longer than the pause of a worker that should not be there
    assert market.brain.count("outreach") == 0 and market.world.arrivals == 0


def test_a_clock_that_jumps_during_a_send_does_not_send_twice(market):
    market.start()
    session = market.operator.sessions[market.run]
    market.world.on_send = lambda: session.clock.reach(session.clock.now() + timedelta(days=7))
    market.event("lead.listed", PRIYA)
    until(lambda: market.rows("SELECT 1 FROM actions WHERE state = 'sent'"))
    assert market.world.arrivals == 1
    assert session.clock.reach(NOW) > NOW + timedelta(days=6)  # and it never goes back


def test_a_restart_goes_on_where_it_was(market):
    market.start()
    market.event("lead.listed", PRIYA)
    until(lambda: market.world.sent)
    market.close()
    market.open()
    market.brain["conversation"] = reply("It costs $750 per accepted change.")
    assert market.writes("What does it cost?") == "handled"
    until(lambda: len(market.world.sent) == 2)
    assert market.world.arrivals == 2


def test_an_answer_that_gets_lost_on_the_way_is_sent_again(market):
    market.inbox.lose_replies = 2
    assert market.inbox.ask("status") == {"state": "idle"}


def test_all_runs_share_one_model_budget_in_real_time(market):
    market.start()
    market.event("lead.listed", PRIYA)
    until(lambda: market.world.sent)
    with market.operator.engine.connect() as conn:
        used = conn.execute(text("SELECT DISTINCT split_part(run_id, ':', 1) FROM model_calls")).all()
        newest = conn.scalar(text("SELECT max(ts) FROM model_calls"))
    assert used == [(market.run,)] and market.rows("SELECT count(*) FROM model_calls") == [(0,)]
    assert abs(newest - datetime.now(UTC).timestamp()) < 60


def test_the_worlds_token_stays_out_of_the_run(market):
    market.start()
    market.event("lead.listed", PRIYA)
    for table in ("events", "trace_steps", "steps", "actions"):
        assert market.rows(f"SELECT count(*) FROM {table} t WHERE t::text LIKE '%secret-door%'") == [(0,)]


def test_a_market_that_moves_on_a_week_gets_the_follow_up(market):
    market.start()
    market.event("lead.listed", PRIYA)
    until(lambda: len(market.world.sent) == 1)
    market.event("weather.changed", {}, after=timedelta(days=7))
    until(lambda: len(market.world.sent) == 2)
    assert "If I hear nothing, I will not write again" in str(market.world.sent)
