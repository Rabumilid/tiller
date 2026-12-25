"""The five tools that Sim Hours calls. Each call has one first answer, and a repeat gets that answer again."""

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import make_url

from ..clock import MarketClock, SystemClock
from ..db import connect, create, migrate
from ..db.tables import contract_answers, sessions
from ..registry.goal import take_goal
from .contract import DESCRIBE, Deliver, StartSession, Stop
from .session import Market, Session

log = logging.getLogger("tiller.operator")
OPENING = 70.0  # seconds that a first event waits for its run to open
CHECK = "check-"  # what a contract check puts in front of every value


class UnknownTool(Exception):
    pass


class Operator:
    def __init__(
        self,
        url: str,
        new_session: Callable[..., Session],
        *,
        prepare: Callable[[Engine, MarketClock], None],
        patience: float = 100.0,
    ):
        """`url` is Tiller's own database, which remembers the runs. Each run gets another one beside it."""
        self.url, self.new_session, self.prepare, self.patience = url, new_session, prepare, patience
        self.engine = connect(url)
        self.sessions: dict[str, Session] = {}
        self._starting = threading.Lock()

    def resume(self) -> None:
        """Go on with the runs that were open when this process last ended."""
        with self.engine.connect() as conn:
            for row in conn.execute(select(sessions).where(sessions.c.state == "open")):
                self._run(
                    StartSession(
                        run_id=row.run_id,
                        client_name=row.client_name,
                        goal=row.goal,
                        brief=row.brief,
                        world=row.world,
                        virtual_now=row.virtual_now,
                    ),
                    row.database,
                )

    def close(self) -> None:
        for session in self.sessions.values():
            session.close()
            session.engine.dispose()
        self.engine.dispose()

    def call(self, tool: str, args: dict, *, run_id: str | None = None, within: float | None = None) -> dict:
        """`run_id` names the market run. A contract check has none, and must never touch a run that is open."""
        within = self.patience if within is None else max(0.0, min(within, self.patience))
        match tool:
            case "describe":
                return dict(DESCRIBE)
            case "status":
                return self.status(run_id)
            case "start_session":
                return self.start(StartSession.model_validate(args), within)
            case "deliver":
                return self.deliver(Deliver.model_validate(args), run_id, within)
            case "stop":
                return self.stop(Stop.model_validate(args), run_id)
        raise UnknownTool(tool)

    def webhook(self, run_id: str | None, id: str, kind: str, data: dict) -> None:
        """News from the market's side. A run that is over, or that nobody knows, needs none."""
        if (session := self.sessions.get(run_id or "")) and not session.stopped:
            session.webhook(id, kind, data)

    def start(self, call: StartSession, within: float = 0.0) -> dict:
        if call.run_id.startswith(CHECK) or not call.world.mcp_url.startswith("https://"):
            return {"accepted": True}  # a contract check: its world does not exist
        with self._starting:
            if call.run_id not in self.sessions:
                self._run(call, self._remember(call))
        self.sessions[call.run_id].opened(
            within
        )  # the market's first phase, in which the owner is asked, ends with this answer
        return {"accepted": True}

    def deliver(self, call: Deliver, run_id: str | None, within: float) -> dict:
        session = self._session(run_id, call.event_id)
        if session is None:
            return {"event_id": call.event_id, "status": "ignored"}
        if first := self._first(session.run_id, "deliver", call.event_id):
            return first
        end = time.monotonic() + within
        session.opened(min(within, OPENING))
        self._reach(session, call.virtual_now)
        event = session.take(call.event_id, call.kind, call.payload)
        if session.stopped:
            status = "ignored"  # it is saved, but nothing will be done about it
        elif event is None:
            status = "ignored" if session.market and not session.market.problems else "deferred"
        else:
            status = "handled" if session.settled(event, end - time.monotonic()) else "deferred"
        return self._answer(session.run_id, "deliver", call.event_id, {"event_id": call.event_id, "status": status})

    def status(self, run_id: str | None) -> dict:
        if run_id is not None and run_id not in self.sessions:  # stopped before this process started, or never seen
            with self.engine.connect() as conn:
                known = conn.scalar(select(sessions.c.run_id).where(sessions.c.run_id == run_id))
            return {"state": "stopped" if known else "idle"}
        open_ones = [self.sessions[run_id]] if run_id else list(self.sessions.values())
        going = [session for session in open_ones if not session.stopped]
        if open_ones and not going:
            return {"state": "stopped"}
        return {"state": "working" if any(session.busy() for session in going) else "idle"}

    def stop(self, call: Stop, run_id: str | None) -> dict:
        if run_id is None and call.stop_id.startswith(CHECK):
            return {"stopped": True}
        session = self._session(run_id, call.stop_id)
        for each in [session] if session else self.sessions.values():  # when in doubt about which run, stop them all
            each.stop(call.reason)
            self._reach(each, call.virtual_now)
            with self.engine.begin() as conn:
                conn.execute(update(sessions).where(sessions.c.run_id == each.run_id).values(state="stopped"))
        return {"stopped": True}

    # Runs

    def _session(self, run_id: str | None, key: str) -> Session | None:
        if run_id is not None:
            return self.sessions.get(run_id)
        if key.startswith(CHECK) or len(self.sessions) != 1:
            return None
        return next(iter(self.sessions.values()))

    def _remember(self, call: StartSession) -> str:
        """Record the run. Returns the name of its database, which is the same for a repeat."""
        name = f"tiller_run_{''.join(c for c in call.run_id.lower() if c.isalnum())[:40]}"
        with self.engine.begin() as conn:
            conn.execute(
                insert(sessions)
                .values(
                    run_id=call.run_id,
                    client_name=call.client_name,
                    goal=call.goal.model_dump(mode="json"),
                    brief=call.brief,
                    world=call.world.model_dump(mode="json"),
                    database=name,
                    state="open",
                    virtual_now=call.virtual_now,
                    started_at=SystemClock().now(),
                )
                .on_conflict_do_nothing()
            )
        return name

    def _run(self, call: StartSession, database: str) -> None:
        create(self.url, database)
        url = make_url(self.url).set(database=database).render_as_string(hide_password=False)
        migrate(url)
        engine, clock = connect(url), MarketClock(call.virtual_now)
        self.prepare(engine, clock)
        with engine.begin() as conn:
            take_goal(conn, clock, call.goal.model_dump(mode="json"))

        def seen(market: Market) -> None:
            with self.engine.begin() as conn:
                conn.execute(
                    update(sessions)
                    .where(sessions.c.run_id == call.run_id)
                    .values(tools=market.tools, problems=market.problems)
                )

        session = self.new_session(call, engine, clock, self.engine, seen)
        self.sessions[call.run_id] = session
        session.start()
        log.info("run %s is open in %s", call.run_id, database)

    def _reach(self, session: Session, now: datetime) -> None:
        reached = session.clock.reach(now)
        with self.engine.begin() as conn:
            conn.execute(
                update(sessions)
                .where(sessions.c.run_id == session.run_id, sessions.c.virtual_now < reached)
                .values(virtual_now=reached)
            )

    # Answers

    def _first(self, run_id: str, tool: str, key: str) -> dict | None:
        with self.engine.connect() as conn:
            return conn.scalar(
                select(contract_answers.c.answer).where(
                    contract_answers.c.run_id == run_id, contract_answers.c.tool == tool, contract_answers.c.key == key
                )
            )

    def _answer(self, run_id: str, tool: str, key: str, answer: dict) -> dict:
        """Save the answer, unless a repeat of the same call was faster. Then both get that one."""
        with self.engine.begin() as conn:
            conn.execute(
                insert(contract_answers)
                .values(run_id=run_id, tool=tool, key=key, answer=answer, answered_at=SystemClock().now())
                .on_conflict_do_nothing()
            )
        return self._first(run_id, tool, key)
