"""A repeated event is dropped, and no event is lost in silence."""

from sqlalchemy import text

from simulation.crashes import make_worker, message, start_workers
from tiller.triggers import receive


def states(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT state FROM events ORDER BY id")).scalars().all()


def test_a_repeated_event_starts_one_run_and_one_send(engine, provider, clock):
    for expected in (True, False, False):
        with engine.begin() as conn:
            assert receive(conn, clock, "timer", "followup-1", "timer", "lucia", {}) is expected
    make_worker(engine, provider.url, clock).work_until_idle()
    with engine.begin() as conn:
        assert not receive(conn, clock, "timer", "followup-1", "timer", "lucia", {})
    make_worker(engine, provider.url, clock).work_until_idle()
    assert provider.count("lucia:week3:1") == 1


def test_a_second_event_for_the_same_step_does_not_send_again(engine, provider, clock, row):
    """A different event, a different run and different words, but the same intent."""
    for number in ("1", "2"):
        with engine.begin() as conn:
            assert receive(conn, clock, "timer", number, "timer", "lucia", {})
    make_worker(engine, provider.url, clock).work_until_idle()
    assert len(provider.sent) == 1
    assert row().revision == 1


def test_the_same_id_from_another_source_is_another_event(engine, clock):
    with engine.begin() as conn:
        assert receive(conn, clock, "timer", "7", "timer", "lucia", {})
        assert receive(conn, clock, "mail", "7", "timer", "lucia", {})


def test_an_event_waits_while_its_thread_has_a_run(engine, provider, clock):
    worker = make_worker(engine, provider.url, clock)
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
        receive(conn, clock, "timer", "2", "timer", "lucia", {})
        receive(conn, clock, "timer", "3", "timer", "noor", {})
    worker.start_runs()
    assert states(engine) == ["handled", "new", "handled"]
    worker.work_until_idle()
    assert states(engine) == ["handled"] * 3


def test_an_event_nobody_handles_stays_visible(engine, provider, clock):
    with engine.begin() as conn:
        receive(conn, clock, "mail", "1", "reply_renamed", "lucia", {})
    make_worker(engine, provider.url, clock).work_until_idle()
    assert states(engine) == ["unrouted"]


def test_four_workers_share_the_work_without_repeats(engine, provider, db_url, clock):
    names = [f"p{number}" for number in range(40)]
    with engine.begin() as conn:
        for name in names:
            receive(conn, clock, "timer", name, "timer", name, {})
    for child in start_workers(4, db_url, provider.url):
        child.join(30)
        assert child.exitcode == 0
    assert sorted(sent[0] for sent in provider.sent) == sorted(message(name).intent_key for name in names)
