"""A worker killed at any point never repeats a send, and never loses one."""

import os
import signal

import pytest
from sqlalchemy import text

from conftest import seed
from simulation.crashes import (
    PAST_THE_LEASE,
    POINTS,
    RECOVERY,
    T0,
    cut_off,
    freeze,
    let_go,
    make_worker,
    numbered,
    run_and_kill,
    wake,
)
from simulation.databases import empty
from tiller.clock import FixedClock
from tiller.effects import dispatcher
from tiller.triggers import receive

KEY = "lucia:week3:1"


def begin(engine):
    with engine.begin() as conn:
        assert receive(conn, FixedClock(T0), "timer", "followup-1", "timer", "lucia", {})


def finish_and_check(engine, provider, now, why):
    make_worker(engine, provider.url, FixedClock(now)).work_until_idle()
    with engine.connect() as conn:
        assert provider.count(KEY) == 1, (why, conn.execute(text("SELECT state, reason FROM actions")).all())
        assert len(provider.sent) == 1, why
        assert conn.execute(text("SELECT state FROM actions")).scalars().all() == ["sent"], why
        assert conn.execute(text("SELECT state FROM runs")).scalars().all() == ["done"], why
        assert conn.execute(text("SELECT seq FROM steps ORDER BY seq")).scalars().all() == [1, 2, 3], why
        assert conn.scalar(text("SELECT receipt->>'provider_id' FROM actions")) == "msg-1", why


def test_the_list_of_points_is_complete(engine, provider, clock):
    """A new point in the code must join the list, or the kill tests would skip it."""
    seen = []
    begin(engine)
    make_worker(engine, provider.url, clock, at=numbered(seen.append)).work_until_idle()
    assert sorted(seen) == sorted(POINTS)


@pytest.mark.parametrize("point", POINTS)
def test_killed_once(engine, provider, db_url, point):
    begin(engine)
    assert run_and_kill(db_url, provider.url, T0, point)
    finish_and_check(engine, provider, T0 + PAST_THE_LEASE, point)


def test_killed_while_the_provider_is_answering(engine, provider, db_url):
    """The worst moment: the message is out, and nobody on our side knows."""
    begin(engine)
    provider.kill_on_accept = True
    assert run_and_kill(db_url, provider.url, T0, "nowhere")
    finish_and_check(engine, provider, T0 + PAST_THE_LEASE, "in the call")


@pytest.mark.parametrize("sent_already", [True, False])
@pytest.mark.parametrize("point", RECOVERY)
def test_killed_again_while_recovering(engine, provider, db_url, point, sent_already):
    begin(engine)
    provider.kill_on_accept = sent_already
    assert run_and_kill(db_url, provider.url, T0, "nowhere" if sent_already else "send.checked")
    assert run_and_kill(db_url, provider.url, T0 + PAST_THE_LEASE, point)
    finish_and_check(engine, provider, T0 + 2 * PAST_THE_LEASE, point)


@pytest.mark.parametrize("first", POINTS)
def test_killed_at_every_pair_of_points(engine, provider, db_url, first):
    """Two deaths in a row, the second at any point the first survivor reaches."""
    for second in POINTS + RECOVERY:
        empty(engine)
        seed(engine)
        provider.sent.clear()
        begin(engine)
        assert run_and_kill(db_url, provider.url, T0, first)
        run_and_kill(db_url, provider.url, T0 + PAST_THE_LEASE, second)
        finish_and_check(engine, provider, T0 + 2 * PAST_THE_LEASE, f"{first} then {second}")


def test_when_the_provider_cannot_be_asked_the_owner_decides(engine, provider, db_url, row):
    begin(engine)
    provider.can_look_up = False
    provider.kill_on_accept = True
    assert run_and_kill(db_url, provider.url, T0, "nowhere")
    make_worker(engine, provider.url, FixedClock(T0 + PAST_THE_LEASE)).work_until_idle()
    assert row().state == "unknown"
    assert provider.count(KEY) == 1


# A frozen worker: not dead, and its call may still go out when it wakes up.

BEFORE_THE_ANSWER = ["send.claimed", "send.checked", "send.calling", "send.returned", "send.before_receipt_commit"]


@pytest.mark.parametrize("point", BEFORE_THE_ANSWER)
def test_frozen_and_woken_after_another_worker_cleared_up(engine, provider, db_url, point):
    begin(engine)
    sleeper = freeze(db_url, provider.url, T0, point)
    late = T0 + PAST_THE_LEASE
    make_worker(engine, provider.url, FixedClock(late)).work_until_idle()
    wake(sleeper)
    finish_and_check(engine, provider, late + PAST_THE_LEASE, f"frozen at {point}")


def test_frozen_in_the_call_nobody_sends_in_its_place_until_it_is_dead(engine, provider, db_url):
    begin(engine)
    sleeper = freeze(db_url, provider.url, T0, "send.calling")
    now = T0
    for _ in range(3):
        now += PAST_THE_LEASE
        make_worker(engine, provider.url, FixedClock(now)).work_until_idle()
        assert provider.sent == []
    sleeper.kill()
    sleeper.join(20)
    let_go(db_url)
    finish_and_check(engine, provider, now + PAST_THE_LEASE, "frozen, then killed")


def test_without_the_lock_a_frozen_worker_sends_twice(engine, provider, db_url, monkeypatch):
    """The fault put back, so that the tests above prove something."""
    monkeypatch.setattr(dispatcher, "_hold", lambda conn, row: True)
    begin(engine)
    sleeper = freeze(db_url, provider.url, T0, "send.calling")
    make_worker(engine, provider.url, FixedClock(T0 + PAST_THE_LEASE)).work_until_idle()
    wake(sleeper)
    assert provider.count(KEY) == 2


def test_known_gap_a_frozen_worker_whose_connection_postgres_gave_up(engine, provider, db_url):
    """Postgres then takes the worker for dead. Only a provider that drops repeats of a key can close this. If this test
    fails because one mail went out, the gap is closed: change CLAIMS.md.
    """
    begin(engine)
    sleeper = freeze(db_url, provider.url, T0, "send.calling")
    cut_off(engine)
    make_worker(engine, provider.url, FixedClock(T0 + PAST_THE_LEASE)).work_until_idle()
    os.kill(sleeper.pid, signal.SIGCONT)
    sleeper.join(20)
    assert provider.count(KEY) == 2
