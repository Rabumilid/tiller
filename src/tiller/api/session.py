"""One market run: its own database, its own clock, and one worker that runs the agents while the run is open."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import Connection, Engine, Row, exists, func, or_, select, update

from ..adapters.simhours.bindings import Bindings, pick
from ..agents import AGENTS, AgentProgram
from ..brief import read_brief, save_brief, was_read
from ..clock import Clock, MarketClock, SystemClock
from ..db.tables import actions, events, runs
from ..executor import Worker
from ..market_week.adapter import MarketWeek
from ..market_week.run import MARKET, MarketRun
from ..models import Models
from ..policy import kill_switch_is_on, set_kill_switch
from ..ports import Delivery, EffectPort, Sources
from ..prospects import add_prospect, find
from ..service import make_worker
from ..trace import trace
from ..triggers import receive
from ..triggers.deliveries import watch_deliveries
from ..triggers.inbox import receive_mail
from ..triggers.timers import run_timers

log = logging.getLogger("tiller.session")
WATCH_EVERY = 30.0
ACTIVE = ("queued", "running")
HELPERS = 2  # more workers in a market that goes on while we work
FOR_THE_OWNER = 10.0  # seconds that an answer waits for the owner to decide on a draft of its thread


@dataclass
class Market:
    """What a run's world offers, once it was reached. With problems, no agent starts."""

    bindings: Bindings
    tools: list[dict]
    problems: list[str]
    sources: Sources | None = None
    ports: dict[str, EffectPort] | None = None
    delivery: Delivery | None = None
    week: MarketWeek | None = None
    agents: tuple[type[AgentProgram], ...] = AGENTS
    send_lease: timedelta = timedelta(minutes=5)


class Session:
    def __init__(
        self,
        run_id: str,
        engine: Engine,
        clock: MarketClock,
        *,
        open_market: Callable[[Clock], Market],
        models: Callable[[], Models],
        on_market: Callable[[Market], None] = lambda market: None,
        product: str = "delivery-harness",
        brief: str = "",
    ):
        self.run_id, self.engine, self.clock, self.product = run_id, engine, clock, product
        self._open_market, self._models, self._on_market = open_market, models, on_market
        self.brief = brief.strip()
        self.market: Market | None = None
        self.run: MarketRun | None = None
        self._others: list[threading.Thread] = []
        self._closing, self._wake, self._opened = threading.Event(), threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._work, name=f"session-{run_id[:8]}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._closing.set()
        self._wake.set()
        for thread in (self._thread, *self._others):
            thread.join(timeout=10)

    def opened(self, within: float) -> bool:
        """Wait until the world was reached and the brief was read. An event that comes sooner is saved all the same."""
        return self._opened.wait(within)

    # What the contract asks for

    def take(self, event_id: str, kind: str, payload: dict) -> int | None:
        """Save an event as it came, then read it if its kind is bound. Returns the event an agent will work on."""
        with self.engine.begin() as conn:
            # The prefix keeps a market from naming one of Tiller's own triggers, such as contract_signed.
            receive(conn, self.clock, "market", event_id, f"market.{kind}", "market", payload)
            row = conn.execute(
                select(events).where(events.c.source == "market", events.c.external_id == event_id)
            ).one()
            read = self._read(conn, row)
        if self.run and row.thread_key == MARKET:
            run_timers(self.engine, self.clock)  # so that whatever this new day brings is there before we wait for it
        self._wake.set()
        return read

    def webhook(self, id: str, kind: str, data: dict) -> None:
        with self.engine.begin() as conn:
            if self.run:
                self.run.webhook(conn, id, kind, data)
            else:
                receive(conn, self.clock, "market", id, f"webhook.{kind}", MARKET, data)
        self._wake.set()

    def stop(self, reason: str) -> None:
        with self.engine.begin() as conn:
            set_kill_switch(conn, self.clock, on=True, by="market")
            trace(conn, self.clock, "market.stop", reason=reason[:300])
        self._wake.set()

    @property
    def stopped(self) -> bool:
        with self.engine.connect() as conn:
            return kill_switch_is_on(conn)

    def busy(self) -> bool:
        with self.engine.connect() as conn:
            return _busy(conn)

    def settled(self, event: int, within: float) -> bool:
        """Wait until the work that this event started has ended. False when it goes on, or when no agent can start yet."""
        if self.market is None or self.market.problems:
            return False
        end, asked = time.monotonic() + within, None
        while True:
            state = self._progress(event)
            if state == "done":
                return True
            if state == "going on":
                asked = None
            else:  # the owner may decide in a moment, or only after the market's clock went on
                asked = asked or time.monotonic()
                if time.monotonic() - asked >= FOR_THE_OWNER:
                    return True
            if time.monotonic() >= end or self._closing.is_set():
                return False
            time.sleep(0.1)

    def _progress(self, event: int) -> str:
        """Everything from one snapshot: between two reads a send can end or the owner can decide, and then neither read
        shows the work that is left.
        """
        looks = (
            self.run and self.run.must_look
        )  # before the snapshot: once this is false, the snapshot has whatever the look changed
        with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            thread, state = conn.execute(select(events.c.thread_key, events.c.state).where(events.c.id == event)).one()
            if self.run and self.run.owes(conn, thread):
                return "going on"
            if self.run and thread == MARKET:
                return "going on" if looks or _busy(conn) else "done"
            if state == "new" or conn.scalar(
                select(
                    or_(
                        exists().where(runs.c.thread_key == thread, runs.c.state.in_(ACTIVE)),
                        exists().where(events.c.thread_key == thread, events.c.state == "new"),
                        exists().where(actions.c.thread_key == thread, actions.c.state.in_(("approved", "sending"))),
                    )
                )
            ):
                return "going on"
            waits = self.run and conn.scalar(
                select(exists().where(actions.c.thread_key == thread, actions.c.state == "waiting"))
            )
            return "waits for the owner" if waits else "done"

    # Events of this market

    def _read(self, conn: Connection, row: Row) -> int | None:
        if self.run:
            return self.run.read(conn, row)
        binding = self.market.bindings.events.get(row.kind.removeprefix("market.")) if self.market else None
        if binding is None:
            return None
        try:
            fields = {name: str(pick(row.payload, path)) for name, path in binding.fields.items()}
        except LookupError as error:
            trace(conn, self.clock, "market.unreadable", event_id=row.id, reason=str(error))
            return None
        if binding.kind == "message_received":
            receive_mail(conn, self.clock, id=row.external_id, **fields)
            source, id = "mail", row.external_id
        else:
            if find(conn, fields["id"]) is None:
                add_prospect(conn, self.clock, product=self.product, **fields)
            source, id = "pipeline", f"added:{fields['id']}"
        conn.execute(update(events).where(events.c.id == row.id).values(state="handled"))
        return conn.scalar(select(events.c.id).where(events.c.source == source, events.c.external_id == id))

    def _read_what_waited(self) -> None:
        """Events that came before the world was reached, or before their kind was bound, in the order they came."""
        with self.engine.begin() as conn:
            for row in conn.execute(
                select(events)
                .where(events.c.source == "market", events.c.state != "handled", events.c.kind.like("market.%"))
                .order_by(events.c.id)
            ).all():
                self._read(conn, row)

    # The worker's thread

    def _work(self) -> None:
        worker, watched, pause = None, 0.0, 1.0
        while not self._closing.is_set():
            try:
                worker = worker or self._open()
                if worker:
                    run_timers(self.engine, self.clock)
                    while not self._closing.is_set() and not self.stopped and worker.work_round():
                        pass
                    if self.market.delivery and time.monotonic() - watched >= WATCH_EVERY:
                        watched = time.monotonic()
                        watch_deliveries(self.engine, self.clock, self.market.delivery)
                pause = 1.0 if worker else 5.0
            except Exception:  # the world or the harness is away: what waits stays in the tables
                log.exception("run %s: this round failed", self.run_id)
                pause = min(pause * 2, 30.0)
            self._wake.wait(pause)
            self._wake.clear()

    def _open(self) -> Worker | None:
        market = self._open_market(self.clock)
        run = MarketRun(self.engine, self.clock, market.week) if market.week and not market.problems else None
        if run:
            run.ask_first()
        if self.market is None or market.problems != self.market.problems:
            for problem in market.problems:
                log.error("run %s: agents wait: %s", self.run_id, problem)
        self._on_market(market)
        models = self._models()
        self._learn_the_brief(models)  # before self.market is set, so before any prospect is listed
        if run:
            run.list_leads()
        self.market, self.run = market, run
        self._opened.set()
        if market.problems:
            return None
        self._read_what_waited()
        if run:
            self._start_helpers(models)
        return self._worker(models)

    def _worker(self, models: Models) -> Worker:
        return make_worker(
            self.engine,
            clock=self.clock,
            lease_clock=SystemClock(),
            models=models,
            agents=self.market.agents,
            sources=self.market.sources,
            ports=self.market.ports,
            send_lease=self.market.send_lease,
        )

    def _start_helpers(self, models: Models) -> None:
        """This market does not wait for us, so one slow draft must not hold up everybody else's mail."""

        def round_after_round(name: str, one_round: Callable[[], bool | None]) -> None:
            while not self._closing.is_set():
                try:
                    more = not self.stopped and one_round()
                except Exception:
                    log.exception("run %s: %s failed", self.run_id, name)
                    more = False
                if not more:
                    self._closing.wait(0.25)

        jobs = [("the owner's desk", self.run.tend)] + [
            (f"helper {n}", self._worker(models).work_round) for n in range(1, HELPERS + 1)
        ]
        for name, job in jobs:
            self._others.append(
                threading.Thread(
                    target=round_after_round, args=(name, job), name=f"{self.run_id[:8]} {name}", daemon=True
                )
            )
            self._others[-1].start()

    def _learn_the_brief(self, models: Models) -> None:
        """Raises when no model answers, and then the next round tries again."""
        with self.engine.connect() as conn:
            if not self.brief or was_read(conn):
                return
        found = read_brief(models, self.brief)
        with self.engine.begin() as conn:
            save_brief(conn, self.clock, self.brief, found)
            trace(conn, self.clock, "market.brief", reason=", ".join(f"{name}: {len(value)}" for name, value in found))

    def counts(self) -> dict[str, int]:
        with self.engine.connect() as conn:
            return dict(conn.execute(select(actions.c.state, func.count()).group_by(actions.c.state)).tuples().all())


def _busy(conn: Connection) -> bool:
    return conn.scalar(
        select(
            or_(
                exists().where(runs.c.state.in_(ACTIVE)),
                exists().where(events.c.state == "new", events.c.source != "market"),
                exists().where(actions.c.state.in_(("approved", "sending"))),
            )
        )
    )
