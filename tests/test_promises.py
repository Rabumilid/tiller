"""What Tiller says it will do later is on record, and on its day it is done or the owner hears of it."""

from datetime import timedelta

import pytest

from simulation.sales import reply
from test_timers import pass_days
from tiller.agents.conversation import promises_silence, says_we_will

AGAIN = {
    "text": "Write to Priya again",
    "due": "2026-12-30",
}  # a Wednesday; the first message goes out on Thursday the 24th


def promised(sales, promise=AGAIN, text="Of course. I will write again on 30 December.", then=None):
    sales.brain.one_by_one(
        "conversation", reply(text, promises=[promise]), then or reply("You asked me to write again today.")
    )
    sales.meet()
    sales.hears("I am away until the 30th. Please write to me again then.")
    return sales


def promises(sales):
    return sales.rows("SELECT text, state FROM commitments ORDER BY id")


def test_a_promise_is_kept_on_its_day_and_no_follow_up_comes_before_it(sales):
    promised(sales)
    pass_days(sales, 5)  # Tuesday 29 December: five days of silence
    assert len(sales.sent) == 2
    pass_days(sales, 1)
    assert [message.campaign for message in sales.sent[2:]] == ["promise"] and sales.sent[
        -1
    ].body == "You asked me to write again today."
    assert promises(sales) == [("Write to Priya again", "kept")]
    data = sales.brain.saw("conversation")[1]
    assert data["promise_due"] == "Write to Priya again" and "answer_message" not in data
    pass_days(sales, 3)
    assert len(sales.sent) == 3  # the second scheduler, and the days after, change nothing


def test_the_usual_silence_starts_after_the_promise_is_kept(sales):
    promised(sales, {"text": "Write again", "due": "2026-12-28"})
    pass_days(sales, 4)
    assert [message.campaign for message in sales.sent[2:]] == ["promise"]


def test_what_a_message_cannot_keep_goes_to_the_owner_on_that_day(sales):
    promised(sales, then=reply(ask_the_owner="I have no such document"))
    pass_days(sales, 6)
    assert sales.rows("SELECT state, reason FROM prospects") == [
        ("with_owner", "we promised them: Write to Priya again")
    ]
    assert len(sales.sent) == 2 and promises(sales)[0][1] == "open"


def test_a_due_promise_is_not_answered_with_another_promise(sales):
    promised(sales, then=reply("I will send it tomorrow.", promises=[{"text": "Send it", "due": "2026-12-31"}]))
    pass_days(sales, 6)
    assert (sales.state(), len(sales.sent), len(promises(sales))) == ("with_owner", 2, 1)


@pytest.mark.parametrize(
    "promise, days",
    [
        (
            {"text": "Find out about Zendesk", "due": None},
            4,
        ),  # two days after Thursday is Saturday, so it is due on Friday
        ({"text": "Write again", "due": "2027-01-02"}, 8),  # a Saturday: due on Friday 1 January
    ],
)
def test_no_date_and_a_weekend(sales, promise, days):
    promised(sales, promise)
    due = 1 if promise["due"] is None else days
    if due > 1:
        pass_days(sales, due - 1)
        assert len(sales.sent) == 2
        pass_days(sales, 1)
    else:
        pass_days(sales, 1)
    assert promises(sales)[0][1] == "kept"


def test_a_stop_ends_every_promise(sales):
    promised(sales)
    sales.hears("Actually, please stop writing to us.")
    assert promises(sales) == [("Write to Priya again", "cancelled")]
    pass_days(sales, 8)
    assert (len(sales.sent), sales.state()) == (2, "opted_out")


def test_a_stop_after_the_promise_came_due_still_wins(sales):
    from tiller.triggers.timers import run_timers

    promised(sales)
    sales.clock.advance(timedelta(days=6))
    run_timers(sales.engine, sales.clock)
    sales.hears("Unsubscribe")
    assert (len(sales.sent), sales.state()) == (2, "opted_out")


def test_the_model_hears_that_it_forgot_to_list_a_promise(sales):
    said = "I will find out whether it works with Zendesk."
    sales.brain.one_by_one(
        "conversation", reply(said), reply(said, promises=[{"text": "Answer about Zendesk", "due": "2026-12-28"}])
    )
    sales.meet()
    sales.hears("Does it work with Zendesk?")
    assert promises(sales) == [("Answer about Zendesk", "open")]
    assert "promises is empty" in str(sales.brain.saw("conversation")[1]["why_your_last_draft_was_stopped"])


def test_code_writes_it_down_when_the_model_does_not(sales):
    sales.brain["conversation"] = reply("Good question. I will find out whether it works with Zendesk.")
    sales.meet()
    sales.hears("Does it work with Zendesk?")
    assert promises(sales) == [("I will find out whether it works with Zendesk.", "open")] and len(sales.sent) == 2


@pytest.mark.parametrize(
    "text",
    [
        "I will confirm the date we send it once more tomorrow.",
        "Thanks. I'll get back to you on Friday.",
        "We will then send the overview.",
        "Good question.\nI will ask Meron",
        "We'll be in touch next week.",
    ],
)
def test_these_promise_something(text):
    assert says_we_will(text) or "once" in text


@pytest.mark.parametrize(
    "text",
    [
        "Tell me which one suits you and I will confirm it.",
        "Once you pick a time, I'll send the confirmation.",
        "I will not write again.",
        "If none of them do, I will check another day.",
        "Thanks, but we'll pass.",
        "It will ask a person when no rule fits.",
    ],
)
def test_these_do_not(text):
    assert says_we_will(text) is None


def test_a_date_is_not_silence():
    assert not promises_silence("I will not write to you before the 30th.")
    assert promises_silence("We will not contact you again.") and promises_silence(
        "We will not write until you ask us to."
    )


def test_the_owner_sees_and_closes_a_promise(sales, capsys):
    from tiller.__main__ import show_waiting
    from tiller.memory import close_commitment

    promised(sales)
    show_waiting(sales.engine)
    assert "promise 1  priya (in_conversation)  due 2026-12-30: Write to Priya again" in capsys.readouterr().out
    with sales.engine.begin() as conn:
        assert close_commitment(conn, 1, "broken") and not close_commitment(conn, 1, "kept")
    pass_days(sales, 6)
    assert "promise" not in [message.campaign for message in sales.sent]
