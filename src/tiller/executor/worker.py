"""One loop for every agent: start runs from events, take a run, work its steps, send what was approved."""

import threading
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import Connection, Engine, Row, and_, exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError

from ..clock import Clock
from ..db.tables import events, runs, steps
from ..effects import Dispatcher, propose
from ..policy.gate import Ruling
from ..ports import EffectPort
from ..registry.reads import live
from ..schemas import Action
from ..trace import trace
from .program import Program, Run, SavedStep, StepResult

ACTIVE = ("queued", "running")


class LostLease(Exception):
    """Another worker has the run now. Whatever this one had in hand is dropped."""


class Worker:
    def __init__(
        self,
        engine: Engine,
        *,
        clock: Clock,
        programs: dict[str, Program],
        routes: dict[str, str],  # event kind -> agent
        gate: Callable[[Connection, str, Action], Ruling],
        ports: dict[str, EffectPort],
        run_lease: timedelta = timedelta(minutes=5),
        send_lease: timedelta = timedelta(minutes=5),
        max_attempts: int = 5,
        max_steps: int = 50,
        max_cost_usd: Decimal = Decimal("1.00"),
        max_renewals: int = 20,
        at: Callable[[str], None] = lambda point: None,  # tests stop a worker at these points
        lease_clock: Clock | None = None,
    ):
        """`clock` is the time of the business. A market can jump a week between two events, so leases and retries need
        a `lease_clock` of real time there: a jump must not take a run or a send away from a worker that is on it."""
        self.lease_clock = lease_clock or clock
        self.engine, self.clock, self.programs, self.routes, self.gate = engine, clock, programs, routes, gate
        self.run_lease, self.max_attempts, self.max_renewals = run_lease, max_attempts, max_renewals
        self.max_steps, self.max_cost_usd, self.at = max_steps, max_cost_usd, at
        self.dispatcher = Dispatcher(
            engine, clock=clock, ports=ports, lease=send_lease, at=at, lease_clock=self.lease_clock
        )
        self.dispatch_one, self.reconcile_one = self.dispatcher.dispatch_one, self.dispatcher.reconcile_one

    def work_round(self) -> bool:
        """Every part gets one turn, so a queue of runs cannot hold up the sends. Returns False when nothing was left."""
        return any([self.reconcile_one(), self.dispatch_one(), self.start_runs(), self.run_one()])

    def work_until_idle(self) -> None:
        while self.work_round():
            pass

    # Events to runs

    def start_runs(self) -> bool:
        """Give each waiting event a run, unless its thread has one. Returns False when nothing changed."""
        started = False
        while self._start_one():
            started = True
        return started

    def _start_one(self) -> bool:
        earlier = events.alias()
        with self.engine.begin() as conn:
            event = conn.execute(
                select(events)
                .where(
                    events.c.state == "new",
                    ~exists().where(runs.c.thread_key == events.c.thread_key, runs.c.state.in_(ACTIVE)),
                    ~exists().where(
                        earlier.c.thread_key == events.c.thread_key,
                        earlier.c.state == "new",
                        earlier.c.id < events.c.id,
                    ),
                )
                .order_by(events.c.id)
                .limit(1)
                .with_for_update(skip_locked=True, of=events)
            ).one_or_none()
            if event is None:
                return False
            # Only Tiller's own events may name their agent. One from outside is routed by its kind.
            agent = event.payload.get("for_agent") if event.source == "tiller" else None
            agent = agent or self.routes.get(event.kind)
            if agent:
                # Two workers can pick two events of one thread. The index lets one in; the other event waits.
                started = conn.scalar(
                    insert(runs)
                    .values(
                        event_id=event.id,
                        agent=agent,
                        thread_key=event.thread_key,
                        state="queued",
                        created_at=self.clock.now(),
                    )
                    .on_conflict_do_nothing()
                    .returning(runs.c.id)
                )
                if started is None:
                    return True
            else:  # it stays in the table under its own state, where a person can find it
                trace(conn, self.clock, "event.unrouted", event_id=event.id, reason=f"no agent handles {event.kind}")
            conn.execute(update(events).where(events.c.id == event.id).values(state="handled" if agent else "unrouted"))
            self.at("start.before_commit")
        self.at("start.saved")
        return True

    # Runs and steps

    def run_one(self) -> bool:
        """Take one run and work it until it ends. Returns False when there was none to take."""
        row = self._claim_run()
        if row is None:
            return False
        if row.state == "failed":
            return True
        self.at("run.claimed")
        run, saved = self._load(row)
        try:
            while self._work_step(row, run, saved):
                pass
        except LostLease:
            pass
        return True

    def _claim_run(self) -> Row | None:
        now = self.lease_clock.now()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(runs)
                .where(
                    or_(
                        and_(runs.c.state == "queued", or_(runs.c.not_before.is_(None), runs.c.not_before <= now)),
                        and_(runs.c.state == "running", runs.c.lease_until <= now),
                    )
                )
                .order_by(runs.c.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).one_or_none()
            if row is None:
                return None
            if row.attempts >= self.max_attempts:
                return self._finish(conn, row, "failed", f"its worker died {row.attempts} times in the same step")
            return conn.execute(
                update(runs)
                .where(runs.c.id == row.id)
                .values(
                    state="running",
                    lease_token=uuid.uuid4(),
                    lease_until=now + self.run_lease,
                    attempts=row.attempts + 1,
                )
                .returning(runs)
            ).one()

    def _load(self, row: Row) -> tuple[Run, list[SavedStep]]:
        with self.engine.begin() as conn:
            event = conn.execute(select(events).where(events.c.id == row.event_id)).one()
            done = conn.execute(select(steps).where(steps.c.run_id == row.id).order_by(steps.c.seq)).all()
        run = Run(
            row.id,
            row.agent,
            row.thread_key,
            {"id": event.id, "source": event.source, "kind": event.kind, "payload": event.payload},
        )
        return run, [SavedStep(step.seq, step.name, step.output) for step in done]

    def _hold(self, conn: Connection, row: Row) -> None:
        """Renew the lease and lock the run until the transaction ends. Every write to a run starts here."""
        held = conn.execute(
            update(runs)
            .where(runs.c.id == row.id, runs.c.lease_token == row.lease_token)
            .values(lease_until=self.lease_clock.now() + self.run_lease)
        )
        if held.rowcount == 0:
            raise LostLease

    @contextmanager
    def _renewing(self, row: Row):
        """Keep the lease while a step is slow. A step that hangs loses it in the end."""
        stop = threading.Event()

        def renew():
            for _ in range(self.max_renewals):
                if stop.wait(self.run_lease.total_seconds() / 3):
                    return
                try:
                    with self.engine.begin() as conn:
                        self._hold(conn, row)
                except LostLease:
                    return
                except DBAPIError:
                    continue  # the next try may work, and the lease still protects the run

        thread = threading.Thread(target=renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def _work_step(self, row: Row, run: Run, saved: list[SavedStep]) -> bool:
        """Work and save one step. Returns True when the run goes on."""
        try:
            with self._renewing(row):  # no transaction is open here: a model call can take minutes
                result = self.programs[run.agent].step(run, list(saved))
        except Exception as error:
            self._step_failed(row, error)
            return False
        self.at("step.worked")

        step = SavedStep(len(saved) + 1, result.name, result.output)
        with self.engine.begin() as conn:
            self._hold(conn, row)
            goes_on = self._save_step(conn, row, run, step, result)
            self.at("step.before_commit")
        self.at("step.saved")
        saved.append(step)
        return goes_on

    def _save_step(self, conn: Connection, row: Row, run: Run, step: SavedStep, result: StepResult) -> bool:
        """The step, its actions and its trace are saved together, or not at all."""
        now = self.clock.now()
        conn.execute(
            steps.insert().values(
                run_id=run.id,
                seq=step.seq,
                name=step.name,
                output=step.output,
                tokens=result.tokens,
                cost_usd=result.cost_usd,
                saved_at=now,
            )
        )
        for number, record in enumerate(result.records):
            record.save(conn, self.clock, run, f"{run.id}-{step.seq}-{number}")
        proposed = []
        for action in result.actions:
            tier, reason = self.gate(conn, run.agent, action)
            proposed.append(
                propose(conn, self.clock, action, tier, reason=reason, run_id=run.id, thread_key=run.thread_key)
            )
        trace(
            conn,
            self.clock,
            "step",
            event_id=row.event_id,
            run_id=run.id,
            agent=run.agent,
            model=result.model,
            tokens=result.tokens,
            cost_usd=result.cost_usd,
            reason=result.name,
            context={
                "seen": result.context,
                "actions": proposed,
                "records": [type(record).__name__ for record in result.records],
            },
        )
        cost = conn.scalar(
            update(runs)
            .where(runs.c.id == run.id)
            .values(
                attempts=0,
                tokens=runs.c.tokens + result.tokens,
                cost_usd=runs.c.cost_usd + result.cost_usd,
            )
            .returning(runs.c.cost_usd)
        )
        agent = live(conn, "agent", run.agent)
        max_cost_usd, max_steps = (
            (agent.budget.max_cost_usd, agent.budget.max_steps) if agent else (self.max_cost_usd, self.max_steps)
        )
        if result.done:
            self._finish(conn, row, "done")
        elif cost > max_cost_usd:
            self._finish(conn, row, "failed", f"over budget: ${cost} of ${max_cost_usd}")
        elif step.seq >= max_steps:
            self._finish(conn, row, "failed", f"over budget: {step.seq} steps")
        else:
            return True
        return False

    def _step_failed(self, row: Row, error: Exception) -> None:
        """Try again later, or give up after too many tries in a row."""
        with self.engine.begin() as conn:
            self._hold(conn, row)
            attempts = conn.scalar(select(runs.c.attempts).where(runs.c.id == row.id))
            if attempts >= self.max_attempts:
                self._finish(conn, row, "failed", repr(error))
                return
            conn.execute(
                update(runs)
                .where(runs.c.id == row.id)
                .values(
                    state="queued",
                    lease_token=None,
                    lease_until=None,
                    error=repr(error),
                    not_before=self.lease_clock.now() + timedelta(seconds=10 * 2**attempts),
                )
            )
            trace(conn, self.clock, "step.failed", run_id=row.id, agent=row.agent, reason=repr(error))

    def _finish(self, conn: Connection, row: Row, state: str, error: str | None = None) -> Row:
        trace(conn, self.clock, f"run.{state}", event_id=row.event_id, run_id=row.id, agent=row.agent, reason=error)
        return conn.execute(
            update(runs)
            .where(runs.c.id == row.id)
            .values(
                state=state,
                error=error,
                lease_token=None,
                lease_until=None,
                finished_at=self.clock.now(),
            )
            .returning(runs)
        ).one()
