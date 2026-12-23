"""One market run: its own database, its own clock, and one worker that runs the agents while the run is open."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import Connection, Engine, Row, exists, func, or_, select, update

from ..adapters.simhours.bindings import Bindings, pick
from ..brief import read_brief, save_brief, was_read
from ..clock import Clock, MarketClock, SystemClock
from ..db.tables import actions, events, runs
from ..executor import Worker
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


@dataclass
class Market:
    """What a run's world offers, once it was reached. With problems, no agent starts."""

    bindings: Bindings
    tools: list[dict]
    problems: list[str]
    sources: Sources | None = None
    ports: dict[str, EffectPort] | None = None
    delivery: Delivery | None = None


class Session:
    def __init__(self, run_id: str, engine: Engine, clock: MarketClock, *, open_market: Callable[[Clock], Market],
                 models: Callable[[], Models], on_market: Callable[[Market], None] = lambda market: None,
                 product: str = "delivery-harness", brief: str = ""):
        self.run_id, self.engine, self.clock, self.product = run_id, engine, clock, product
        self._open_market, self._models, self._on_market = open_market, models, on_market
        self.brief = brief.strip()
        self.market: Market | None = None
        self._closing, self._wake, self._opened = threading.Event(), threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._work, name=f"session-{run_id[:8]}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._closing.set()
        self._wake.set()
        self._thread.join(timeout=10)

    def opened(self, within: float) -> bool:
        """Wait until the world was reached and the brief was read. An event that comes sooner is saved all the same."""
        return self._opened.wait(within)

    # What the contract asks for

    def take(self, event_id: str, kind: str, payload: dict) -> int | None:
        """Save an event as it came, then read it if its kind is bound. Returns the event an agent will work on."""
        with self.engine.begin() as conn:
            # The prefix keeps a market from naming one of Tiller's own triggers, such as contract_signed.
            receive(conn, self.clock, "market", event_id, f"market.{kind}", "market", payload)
            row = conn.execute(select(events).where(events.c.source == "market", events.c.external_id == event_id)).one()
            read = self._read(conn, row)
        self._wake.set()
        return read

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
            return conn.scalar(select(or_(
                exists().where(runs.c.state.in_(ACTIVE)),
                exists().where(events.c.state == "new", events.c.source != "market"),
                exists().where(actions.c.state.in_(("approved", "sending"))))))

    def settled(self, event: int, within: float) -> bool:
        """Wait until the work that this event started has ended. False when it goes on, or when no agent can start yet."""
        if self.market is None or self.market.problems:
            return False
        end = time.monotonic() + within
        while not self._settled(event):
            if time.monotonic() >= end or self._closing.is_set():
                return False
            time.sleep(0.1)
        return True

    def _settled(self, event: int) -> bool:
        with self.engine.connect() as conn:
            thread, state = conn.execute(select(events.c.thread_key, events.c.state).where(events.c.id == event)).one()
            return state != "new" and not conn.scalar(select(or_(
                exists().where(runs.c.thread_key == thread, runs.c.state.in_(ACTIVE)),
                exists().where(events.c.thread_key == thread, events.c.state == "new"),
                exists().where(actions.c.thread_key == thread, actions.c.state.in_(("approved", "sending"))))))

    # Events of this market

    def _read(self, conn: Connection, row: Row) -> int | None:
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
            for row in conn.execute(select(events).where(events.c.source == "market", events.c.state != "handled")
                                    .order_by(events.c.id)).all():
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
        if self.market is None or market.problems != self.market.problems:
            for problem in market.problems:
                log.error("run %s: agents wait: %s", self.run_id, problem)
        self._on_market(market)
        models = self._models()
        self._learn_the_brief(models)  # before self.market is set, so before any prospect is listed
        self.market = market
        self._opened.set()
        if market.problems:
            return None
        self._read_what_waited()
        return make_worker(self.engine, clock=self.clock, lease_clock=SystemClock(), models=models,
                           sources=market.sources, ports=market.ports, send_lease=timedelta(minutes=5))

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
