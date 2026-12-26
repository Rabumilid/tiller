"""A slow worker is not a dead one. When it wakes up, its lease is gone and its writes are refused."""

import threading
from datetime import timedelta
from decimal import Decimal
from time import sleep

import pytest
from sqlalchemy import text

from simulation.crashes import PAST_THE_LEASE, Outreach, make_worker, numbered
from tiller.clock import FixedClock, SystemClock
from tiller.executor import StepResult
from tiller.triggers import receive


class Paused:
    """Holds a worker at one point until it is told to go on."""

    def __init__(self, point):
        self.point, self.reached, self.go = point, threading.Event(), threading.Event()

    def __call__(self, name):
        if name == self.point and not self.reached.is_set():
            self.reached.set()
            assert self.go.wait(10)


@pytest.mark.parametrize(
    "point",
    [
        "run.claimed",
        "step.worked",
        "step.worked:2",
        "step.saved:2",
        "send.claimed",
        "send.checked",
        "send.returned",
    ],
)
def test_a_worker_that_wakes_up_late_changes_nothing(engine, provider, clock, row, point):
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
    pause, errors = Paused(point), []

    def slow():
        try:
            make_worker(engine, provider.url, clock, at=numbered(pause)).work_until_idle()
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=slow)
    thread.start()
    assert pause.reached.wait(10)
    clock.advance(PAST_THE_LEASE)
    make_worker(engine, provider.url, clock).work_until_idle()
    done = row()
    assert (done.state, len(provider.sent)) == ("sent", 1)
    pause.go.set()
    thread.join(10)
    assert errors == []
    assert len(provider.sent) == 1
    assert row() == done
    with engine.connect() as conn:
        assert conn.execute(text("SELECT seq FROM steps ORDER BY seq")).scalars().all() == [1, 2, 3]


def test_a_long_step_keeps_its_lease(engine, provider):
    calls = []

    class Slow(Outreach):
        def step(self, run, saved):
            calls.append(len(saved))
            if not saved:
                sleep(1.2)
            return super().step(run, saved)

    clock = SystemClock()
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
    first = make_worker(engine, provider.url, clock, programs={"outreach": Slow()}, run_lease=timedelta(seconds=0.4))
    thread = threading.Thread(target=first.work_until_idle)
    thread.start()
    sleep(0.8)  # twice the lease
    assert make_worker(engine, provider.url, clock).run_one() is False
    thread.join(10)
    assert calls == [0, 1, 2]
    assert len(provider.sent) == 1


def failing_run(engine, provider, clock, program, **options):
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
    worker = make_worker(engine, provider.url, clock, programs={"outreach": program}, **options)
    for _ in range(12):
        worker.work_until_idle()
        clock.advance(timedelta(hours=1))
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM runs")).one()


def test_a_run_that_keeps_failing_stops_and_says_why(engine, provider, clock):
    tries = []

    class Broken:
        def step(self, run, saved):
            tries.append(1)
            raise RuntimeError("the model is down")

    run = failing_run(engine, provider, clock, Broken())
    assert (run.state, len(tries)) == ("failed", 5)
    assert "the model is down" in run.error


def test_a_run_stops_at_its_step_and_cost_budgets(engine, provider, clock):
    class Endless:
        def step(self, run, saved):
            return StepResult("think", {}, cost_usd=Decimal("0.10"))

    run = failing_run(engine, provider, clock, Endless(), max_cost_usd=Decimal("0.35"))
    assert (run.state, run.error, run.cost_usd) == ("failed", "over budget: $0.4000 of $0.35", Decimal("0.4000"))


def test_a_run_stops_at_its_step_limit(engine, provider, clock):
    class Endless:
        def step(self, run, saved):
            return StepResult("think", {})

    run = failing_run(engine, provider, clock, Endless(), max_steps=7)
    assert (run.state, run.error) == ("failed", "over budget: 7 steps")


def test_a_market_that_jumps_a_week_does_not_take_a_send_from_its_worker(engine, provider, clock, row):
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
    real, pause = FixedClock(clock.now()), Paused("send.checked")
    first = threading.Thread(
        target=make_worker(engine, provider.url, clock, at=pause, lease_clock=real).work_until_idle
    )
    first.start()
    assert pause.reached.wait(10)
    clock.advance(timedelta(days=7))
    other = make_worker(engine, provider.url, clock, lease_clock=real)
    assert not other.reconcile_one() and not other.dispatch_one() and not other.run_one()
    pause.go.set()
    first.join()
    assert (row().state, provider.count(row().intent_key)) == ("sent", 1)
    real.advance(PAST_THE_LEASE)  # real time still frees what a dead worker held
    assert not other.reconcile_one()
