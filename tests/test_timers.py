"""Silence: one follow-up, then an end. Two schedulers change nothing."""

from datetime import timedelta

import pytest

from simulation.sales import reply
from tiller.triggers.timers import run_timers

DAY = timedelta(days=1)


@pytest.fixture
def quiet(sales):
    """Priya got the first message on Thursday 24 December, and has not answered."""
    sales.meet()
    return sales


def pass_days(sales, days):
    for _ in range(days):
        sales.clock.advance(DAY)
        run_timers(sales.engine, sales.clock)
        run_timers(sales.engine, sales.clock)  # the second scheduler
        sales.work()


def test_silence_gets_one_follow_up_and_then_ends(quiet):
    pass_days(quiet, 4)
    assert len(quiet.sent) == 1
    pass_days(quiet, 1)
    assert [message.template for message in quiet.sent] == ["first-message", "follow-up"]
    pass_days(quiet, 30)
    assert (len(quiet.sent), quiet.state()) == (2, "no_answer")


def test_two_schedulers_start_one_run_a_day(quiet):
    before = quiet.brain.count("lead")
    pass_days(quiet, 4)  # Friday to Monday
    assert quiet.brain.count("lead") - before == 2  # none on the weekend


def test_an_answer_ends_the_silence(quiet):
    quiet.brain["conversation"] = reply("It costs $750.")
    quiet.clock.advance(DAY)
    quiet.hears("What does it cost?")
    pass_days(quiet, 4)
    assert "follow-up" not in [message.template for message in quiet.sent]
    pass_days(quiet, 3)
    assert [message.template for message in quiet.sent] == ["first-message", None, "follow-up"]


def test_a_mail_that_arrives_before_the_follow_up_is_written_stops_it(quiet):
    quiet.brain["conversation"] = reply("It costs $750.")
    quiet.clock.advance(5 * DAY)
    run_timers(quiet.engine, quiet.clock)
    quiet.hears("What does it cost?")
    assert [message.template for message in quiet.sent] == ["first-message", None]


def test_somebody_who_comes_back_is_answered(quiet):
    quiet.brain["conversation"] = reply("It costs $750.")
    pass_days(quiet, 17)
    assert quiet.state() == "no_answer"
    quiet.hears("Sorry for the silence. What does it cost?")
    assert (quiet.sent[-1].body, quiet.state()) == ("It costs $750.", "in_conversation")


def test_the_follow_up_names_the_live_price(quiet):
    quiet.new_price("900")
    pass_days(quiet, 5)
    assert "$900" in quiet.sent[-1].body and "$750" not in quiet.sent[-1].body


@pytest.mark.parametrize("state", ["opted_out", "with_owner", "declined", "call_booked"])
def test_nobody_is_followed_up_after_an_end(quiet, state):
    if state == "opted_out":
        quiet.hears("Please stop writing to us.")
    else:
        from tiller.prospects import set_state

        with quiet.engine.begin() as conn:
            set_state(conn, quiet.clock, "priya", state, "test")
    pass_days(quiet, 12)
    assert (len(quiet.sent), quiet.state()) == (1, state)


def test_everyone_has_an_end_when_the_period_is_over(quiet):
    quiet.meet("bram", "oriel", "Oriel Ledger")
    quiet.brain["conversation"] = reply("It never fails.")
    with quiet.engine.begin() as conn:
        from tiller.triggers.inbox import receive_mail

        quiet.clock.advance(DAY)
        receive_mail(conn, quiet.clock, id="late", sender="bram@oriel.example", subject="Hi", body="Are you there?")
    quiet.clock.advance(9 * DAY)  # Sunday 3 January, the last day of the goal
    run_timers(quiet.engine, quiet.clock)
    assert (quiet.state(), quiet.state("bram"), len(quiet.sent)) == ("no_answer", "with_owner", 2)


def test_nobody_is_followed_up_when_the_end_comes_after_the_timer(quiet):
    """The timer fired, and before its run started a person took over."""
    from tiller.prospects import set_state

    quiet.clock.advance(5 * DAY)
    run_timers(quiet.engine, quiet.clock)
    with quiet.engine.begin() as conn:
        set_state(conn, quiet.clock, "priya", "with_owner", "test")
    quiet.work()
    assert len(quiet.sent) == 1


def test_silence_ends_a_thread_before_the_period_does(quiet):
    from tiller.registry.loader import make_live, save_version
    from tiller.registry.reads import live

    with quiet.engine.begin() as conn:  # a goal that ends long after this
        owner = live(conn, "owner", "meron")
        longer = type(owner).model_validate(
            owner.model_dump() | {"version": "9.0.0", "goal": owner.goal.model_dump() | {"ends": "2027-03-01"}}
        )
        save_version(conn, quiet.clock, longer)
        make_live(conn, longer)
    pass_days(quiet, 9)
    assert (len(quiet.sent), quiet.state()) == (2, "contacted")
    pass_days(quiet, 3)
    assert quiet.rows("SELECT state, reason FROM prospects") == [("no_answer", "silent after the follow-up")]
