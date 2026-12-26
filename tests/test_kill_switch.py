"""The owner can stop every send, also in the middle of a wave."""

from time import monotonic, sleep

import pytest
from sqlalchemy import text

from simulation.crashes import make_worker, start_workers
from tiller.clock import SystemClock
from tiller.policy import set_kill_switch
from tiller.triggers import receive

WAVE = 120


def test_kill_switch_during_a_send_wave(engine, provider, db_url):
    clock = SystemClock()
    provider.delay = 0.05
    with engine.begin() as conn:
        for number in range(WAVE):
            receive(conn, clock, "timer", str(number), "timer", f"p{number}", {})
    workers = start_workers(3, db_url, provider.url)
    while len(provider.sent) < 10:
        sleep(0.005)
    with engine.begin() as conn:
        set_kill_switch(conn, clock, on=True, by="meron")
    stopped = monotonic()
    for child in workers:
        child.join(30)
        assert child.exitcode == 0
    late = [arrived - stopped for _, _, arrived in provider.sent if arrived > stopped]
    assert max(late, default=0) < 2, late
    assert len(late) <= 3  # at most one that each worker had already begun
    before = len(provider.sent)
    assert 10 <= before < WAVE

    with engine.connect() as conn:  # nothing is lost: the rest wait
        left = conn.scalar(text("SELECT count(*) FROM actions WHERE state = 'approved'"))
    assert before + left == WAVE

    with engine.begin() as conn:
        set_kill_switch(conn, clock, on=False, by="meron")
    provider.delay = 0
    make_worker(engine, provider.url, clock).work_until_idle()
    assert len(provider.sent) == len({key for key, _, _ in provider.sent}) == WAVE


def test_kill_switch_between_the_claim_and_the_call(engine, provider, clock, row):
    def at(point):
        if point == "send.claimed":
            with engine.begin() as conn:
                set_kill_switch(conn, clock, on=True, by="meron")

    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
    make_worker(engine, provider.url, clock, at=at).work_until_idle()
    assert (row().state, provider.sent) == ("approved", [])


def test_anyone_may_stop_the_sends_but_only_the_owner_starts_them_again(engine, clock):
    with engine.begin() as conn:
        set_kill_switch(conn, clock, on=True, by="outreach")
    with pytest.raises(PermissionError), engine.begin() as conn:
        set_kill_switch(conn, clock, on=False, by="outreach")
