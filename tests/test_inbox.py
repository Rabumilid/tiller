"""A clear stop works at once, whoever writes it and whatever else is going on."""

import pytest
from sales import reply

from tiller.triggers.inbox import asks_to_stop, new_text


@pytest.mark.parametrize("text", [
    "STOP", "Please unsubscribe me", "stop emailing us", "Don't contact me again", "Please do not write to us", "Remove me.",
    "Take us off your list", "I want to opt out", "Hi,\nstop.\nThanks", "Leave me alone",
    "Please ensure nobody at Tarn and Pike is to be written to again.",
])
def test_these_are_stops(text):
    assert asks_to_stop(text)


@pytest.mark.parametrize("text", [
    "Can it stop a refund twice?", "We don't write our rules down", "No thanks", "Does the desk stop at the money limit?",
    "Please write to me on Monday", "How do customers cancel?",
])
def test_these_are_not(text):
    assert not asks_to_stop(text)


def test_our_own_words_in_a_quote_do_not_count():
    body = "Sounds good.\n\nOn Thu, 24 Dec 2026 at 09:12, Tiller wrote:\n> unsubscribe\nstop emailing us"
    assert new_text(body) == "Sounds good." and not asks_to_stop(new_text(body))
    assert new_text("Yes\n> stop\nMonday") == "Yes\nMonday"


def test_a_stop_from_an_alias_covers_the_company_and_drafts_that_wait(sales):
    sales.brain["conversation"] = reply("It is $600 for you.")  # waits for the owner
    sales.meet("noor", "tarnpike", "Tarn and Pike")
    sales.meet("wen", "tarnpike", "Tarn and Pike")
    sales.hears("What does it cost?", sender="noor@tarnpike.example")
    sent, asked = len(sales.sent), len(sales.brain.asked)
    sales.hears("Do not contact anyone here again.", sender="security-desk@tarnpike.example")
    assert (sales.state("noor"), sales.state("wen")) == ("opted_out", "opted_out")
    assert len(sales.brain.asked) == asked  # no model had to read it
    from tiller.effects import decide
    with sales.engine.begin() as conn:
        assert decide(conn, sales.clock, sales.rows("SELECT id FROM actions WHERE state = 'waiting'")[0][0], 1, "approved",
                      "meron") == "refused"
    sales.work()
    assert len(sales.sent) == sent


def test_a_stop_works_while_the_thread_is_busy(sales):
    """The reply is written after the stop has arrived, so it is refused."""
    sales.meet()
    sales.hears("What does it cost?", work=False)
    sales.brain["conversation"] = reply("It costs $750.")
    sales.hears("Actually, stop emailing us.", work=False)
    sales.work()
    assert (len(sales.sent), sales.state()) == (1, "opted_out")


def test_a_repeated_mail_is_read_once(sales):
    sales.brain["conversation"] = reply("Hello.")
    sales.meet()
    sales.hears("Hi")
    sales.mails -= 1
    sales.hears("Hi")
    assert sales.brain.count("conversation") == 1 and len(sales.sent) == 2


def test_a_stranger_gets_no_answer_and_stays_visible(sales):
    sales.hears("Buy my product", sender="spam@example.com")
    assert sales.brain.asked == [] and sales.sent == []
    assert sales.rows("SELECT kind, state FROM events") == [("message_from_stranger", "unrouted")]
