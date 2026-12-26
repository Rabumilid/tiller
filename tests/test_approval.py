"""An approval covers one draft at one offer version, and nothing else."""

import pytest
from sqlalchemy import text

from simulation.crashes import PAST_THE_LEASE, T0, ask_the_owner, make_worker, message, propose_checked, run_and_kill
from tiller.clock import FixedClock
from tiller.effects import decide, resolve_unknown
from tiller.policy import opt_out
from tiller.schemas import Tier
from tiller.triggers import receive


@pytest.fixture
def waiting(engine, clock):
    with engine.begin() as conn:
        return propose_checked(conn, clock, message(), Tier.WAIT, thread_key="lucia")


def say(engine, clock, action, decision="approved", by="meron", revision=1):
    with engine.begin() as conn:
        return decide(conn, clock, action, revision, decision, by)


def events(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT kind FROM events ORDER BY id")).scalars().all()


def test_nothing_is_sent_before_the_owner_decides(engine, provider, clock, waiting, row):
    worker = make_worker(engine, provider.url, clock)
    worker.work_until_idle()
    assert (row().state, provider.sent) == ("waiting", [])
    assert say(engine, clock, waiting) == "approved"
    worker.work_until_idle()
    assert (row().state, len(provider.sent)) == ("sent", 1)


def test_refused_is_never_sent(engine, provider, clock, waiting, row):
    say(engine, clock, waiting, "refused")
    make_worker(engine, provider.url, clock).work_until_idle()
    assert (row().state, provider.sent) == ("refused", [])


def test_price_changes_while_a_draft_waits(engine, provider, clock, waiting, new_price, row):
    """The owner says yes to the old price after the new one is live: nothing goes out."""
    new_price()
    assert say(engine, clock, waiting) == "voided"
    assert row().state == "voided"
    assert events(engine) == ["action_voided"]
    assert make_worker(engine, provider.url, clock).dispatch_one() is False
    assert provider.sent == []


def test_price_changes_between_the_approval_and_the_send(engine, provider, clock, waiting, new_price, row):
    say(engine, clock, waiting)
    new_price()
    make_worker(engine, provider.url, clock).dispatch_one()
    assert (row().state, row().reason, provider.sent) == (
        "voided",
        "stale: product/delivery-harness 1.0.0 is not live",
        [],
    )


def test_price_changes_while_a_dead_workers_send_is_open(engine, provider, db_url, new_price, row):
    with engine.begin() as conn:
        receive(conn, FixedClock(T0), "timer", "1", "timer", "lucia", {})
    assert run_and_kill(db_url, provider.url, T0, "send.checked")
    new_price()
    worker = make_worker(engine, provider.url, FixedClock(T0 + PAST_THE_LEASE))
    assert worker.reconcile_one() and worker.dispatch_one()
    assert (row().state, provider.sent) == ("voided", [])


def test_a_new_draft_needs_its_own_approval(engine, provider, clock, waiting, new_price, row):
    new_price()
    say(engine, clock, waiting)
    with engine.begin() as conn:
        again = propose_checked(conn, clock, message(version="1.1.0"), Tier.WAIT, thread_key="lucia")
    assert (again, row().state, row().revision) == (waiting, "waiting", 2)
    worker = make_worker(engine, provider.url, clock)
    worker.dispatch_one()
    assert provider.sent == []
    with pytest.raises(ValueError, match="revision"):  # a late click on the old draft
        say(engine, clock, waiting, revision=1)
    assert say(engine, clock, waiting, revision=2) == "approved"
    worker.dispatch_one()
    assert len(provider.sent) == 1


def test_an_old_approval_does_not_cover_a_new_draft(engine, provider, clock, waiting, new_price, row):
    """Even if a bug marked the new draft as approved."""
    say(engine, clock, waiting)
    new_price()
    worker = make_worker(engine, provider.url, clock)
    worker.dispatch_one()
    with engine.begin() as conn:
        propose_checked(conn, clock, message(version="1.1.0"), Tier.WAIT, thread_key="lucia")
        conn.execute(text("UPDATE actions SET state = 'approved'"))
    worker.dispatch_one()
    assert (row().revision, row().state, provider.sent) == (2, "voided", [])


def test_a_draft_edited_after_its_approval_is_voided(engine, provider, clock, waiting, row):
    say(engine, clock, waiting)
    with engine.begin() as conn:
        conn.execute(text("""UPDATE actions SET payload = jsonb_set(payload, '{body}', '"Now 30% off"')"""))
    make_worker(engine, provider.url, clock).dispatch_one()
    assert (row().state, provider.sent) == ("voided", [])


def test_a_row_marked_approved_without_an_approval_is_voided(engine, provider, clock, waiting, row):
    """Only an entry in `approvals` counts."""
    with engine.begin() as conn:
        conn.execute(text("UPDATE actions SET state = 'approved'"))
    make_worker(engine, provider.url, clock).dispatch_one()
    assert (row().state, provider.sent) == ("voided", [])


@pytest.mark.parametrize("who", ["outreach", "ines", ""])
def test_only_the_owner_or_the_stand_in_decides(engine, clock, waiting, who):
    with pytest.raises(PermissionError):
        say(engine, clock, waiting, by=who)
    assert say(engine, clock, waiting, by="dawit") == "approved"


def test_a_decision_is_made_once(engine, clock, waiting):
    say(engine, clock, waiting)
    with pytest.raises(ValueError):
        say(engine, clock, waiting, "refused")


@pytest.mark.parametrize("person, company", [("LUCIA+sales@quayline.example ", None), (None, "Quayline")])
def test_an_opt_out_stops_an_approved_message(engine, provider, clock, waiting, row, person, company):
    say(engine, clock, waiting)
    with engine.begin() as conn:
        opt_out(conn, clock, person=person, company=company, source="reply")
    make_worker(engine, provider.url, clock).work_until_idle()
    assert (row().state, row().reason, provider.sent) == ("refused", "opted out", [])
    with engine.connect() as conn:
        assert "quayline" not in str(conn.execute(text("SELECT * FROM suppressions")).all()).lower()


def test_the_default_gate_asks_the_owner(engine, provider, clock, row):
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})
    make_worker(engine, provider.url, clock, gate=ask_the_owner).work_until_idle()
    assert (row().state, provider.sent) == ("waiting", [])


@pytest.mark.parametrize("was_sent, state, sends", [(True, "sent", 0), (False, "sent", 1)])
def test_the_owner_settles_an_unknown_send(engine, provider, clock, waiting, row, was_sent, state, sends):
    say(engine, clock, waiting)
    with engine.begin() as conn:
        conn.execute(text("UPDATE actions SET state = 'unknown'"))
    with engine.begin() as conn:
        resolve_unknown(conn, clock, waiting, was_sent=was_sent, by="meron")
    make_worker(engine, provider.url, clock).work_until_idle()
    assert (row().state, len(provider.sent)) == (state, sends)
