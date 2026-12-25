"""A worker killed at any point never repeats a send, and never loses one."""

import pytest
from sqlalchemy import text

from conftest import seed
from simulation.databases import empty
from support import PAST_THE_LEASE, T0, make_worker, numbered, run_and_kill
from tiller.clock import FixedClock
from tiller.triggers import receive

KEY = "lucia:week3:1"

# Every named point a worker passes on the way from an event to a saved receipt.
POINTS = [
    "start.before_commit",
    "start.saved",
    "run.claimed",
    "step.worked",
    "step.before_commit",
    "step.saved",
    "step.worked:2",
    "step.before_commit:2",
    "step.saved:2",  # this step proposes the message
    "step.worked:3",
    "step.before_commit:3",
    "step.saved:3",
    "send.before_claim_commit",
    "send.claimed",
    "send.checked",
    "send.returned",
    "send.before_receipt_commit",
    "send.saved",
]
RECOVERY = ["reconcile.claimed", "reconcile.looked_up", "reconcile.before_commit", "reconcile.saved"]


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
