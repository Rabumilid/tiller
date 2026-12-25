"""A clear stop works at once, whoever writes it and whatever else is going on."""

import pytest

from simulation.sales import reply
from tiller.triggers.inbox import asks_to_stop, new_text


@pytest.mark.parametrize(
    "text",
    [
        "STOP",
        "Please unsubscribe me",
        "stop emailing us",
        "Don't contact me again",
        "Please do not write to us",
        "Remove me.",
        "Take us off your list",
        "I want to opt out",
        "Hi,\nstop.\nThanks",
        "Leave me alone",
        "Please ensure nobody at Tarn and Pike is to be written to again.",
        "Please stop writing to us.",
        "Stop sending me these",
        "stop sending emails",
        "Could you stop writing? Thanks",
        "please stop sending\nThanks",
        "Stop contacting Priya",
        "stop mailing my team",
        "Please stop sending any more messages",
        "Stop sending this to our office",
        "I opted out last week",
        "Consider us opted out",
        "Opted out.",
    ],
)
def test_these_are_stops(text):
    assert asks_to_stop(text)


@pytest.mark.parametrize(
    "text",
    [
        "Can it stop a refund twice?",
        "Please reply only to me, Rachel opted out of vendor outreach.",
        "We don't write our rules down",
        "No thanks",
        "Does the desk stop at the money limit?",
        "Please write to me on Monday",
        "How do customers cancel?",
        "Our desk has to stop sending refunds twice. Can it do that?",
        "We want to stop writing rules by hand",
        "It must stop emailing customers who paused",
        "Can it stop sending our customers two boxes?",
    ],
)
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
        assert (
            decide(
                conn,
                sales.clock,
                sales.rows("SELECT id FROM actions WHERE state = 'waiting'")[0][0],
                1,
                "approved",
                "meron",
            )
            == "refused"
        )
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


def test_a_stop_in_soft_words_from_an_unknown_address_counts(sales):
    """Found in the practice market: no pattern knows these words, the address was a stranger's, and nobody read it."""
    sales.brain["conversation"] = reply(stop_contact=True)
    sales.meet()
    sales.hears("I would prefer that my colleagues and I are left out of this.", sender="office@fernlight.example")
    assert sales.brain.saw("conversation")[1]["thread"][-1]["from"] == "somebody else at their company"
    assert (len(sales.sent), sales.state()) == (1, "opted_out")


def test_a_colleague_we_do_not_know_gets_no_answer(sales):
    sales.brain["conversation"] = reply("Hello! It costs $750.")
    sales.meet()
    sales.hears("What is this about?", sender="office@fernlight.example")
    assert (len(sales.sent), sales.state()) == (1, "with_owner")


def test_a_shared_mail_domain_is_not_a_company(sales):
    from tiller.prospects import add_prospect

    with sales.engine.begin() as conn:
        add_prospect(
            conn,
            sales.clock,
            id="sam",
            product="delivery-harness",
            company="samshop",
            company_name="Sam Shop",
            first_name="Sam",
            role="Founder",
            email="sam@gmail.com",
        )
    sales.work()
    sales.hears("Stop writing to me.", sender="somebody.else@gmail.com")
    assert sales.state("sam") == "contacted"
    sales.hears("Stop writing to me.", sender="sam@gmail.com")
    assert sales.state("sam") == "opted_out"


SOFT = "Kindly make sure that none of my colleagues get mail like this in future."


@pytest.mark.parametrize("sender", ["priya@fernlight.example", "office@fernlight.example"])
def test_a_promise_to_be_silent_is_kept_by_code(sales, sender):
    """Seen in a live eval: "we will not write to anyone else", with stop_contact false. Two follow-ups went out after
    it.
    """
    sales.meet()
    sales.meet("owen")
    sent = len(sales.sent)
    sales.brain["conversation"] = reply("Understood. We will not write to anyone else at Fernlight.")
    sales.hears(SOFT, sender=sender)
    assert (sales.state(), sales.state("owen"), len(sales.sent)) == ("opted_out", "opted_out", sent)
    assert "set stop_contact" in str(sales.brain.saw("conversation")[1]["why_your_last_draft_was_stopped"])


def test_a_mail_from_a_colleague_holds_the_whole_company(sales):
    from datetime import timedelta

    from tiller.triggers.timers import run_timers

    sales.brain["conversation"] = reply("It costs $750.")
    sales.meet()
    sales.meet("owen")
    sales.meet("bram", "oriel", "Oriel Ledger")
    sales.hears("What is this about?", sender="office@fernlight.example")
    for _ in range(12):
        sales.clock.advance(timedelta(days=1))
        run_timers(sales.engine, sales.clock)
        sales.work()
    assert [message.prospect for message in sales.sent if message.template == "follow-up"] == ["bram"]
    assert (sales.state(), sales.state("owen")) == ("with_owner", "with_owner")


def test_a_colleague_gets_no_letter_even_when_the_writer_insists(sales):
    sales.brain["conversation"] = reply("Hello!", ask_the_owner="Who is this?")
    sales.meet()
    sales.hears("Who are you?", sender="office@fernlight.example")
    assert (len(sales.sent), sales.state()) == (1, "with_owner")


def test_research_does_not_bring_back_somebody_who_is_held(sales):
    from tiller.prospects import add_prospect, hold_company

    with sales.engine.begin() as conn:
        add_prospect(
            conn,
            sales.clock,
            id="priya",
            product="delivery-harness",
            company="fernlight",
            company_name="Fernlight",
            first_name="Priya",
            role="Head of engineering",
            email="priya@fernlight.example",
        )
        hold_company(conn, sales.clock, "fernlight", "test")
    sales.work()
    assert (sales.state(), sales.sent) == ("with_owner", [])


@pytest.mark.parametrize(
    "text, promised",
    [
        ("Understood. We will not write to anyone else at Fernlight.", True),
        ("I won't contact you again.", True),
        ("If you'd rather not go on, just say so and we won't contact Fernlight again.", False),
        ("It does not write to your customers.", False),
        ("I will write to you on Monday.", False),
    ],
)
def test_what_counts_as_a_promise_to_be_silent(text, promised):
    from tiller.agents.conversation import promises_silence

    assert promises_silence(text) is promised


def test_a_hold_leaves_a_booked_call_and_an_opt_out_alone(sales):
    from tiller.prospects import hold_company, set_state

    sales.meet()
    sales.meet("owen")
    with sales.engine.begin() as conn:
        set_state(conn, sales.clock, "owen", "call_booked")
        hold_company(conn, sales.clock, "fernlight", "test")
    assert (sales.state(), sales.state("owen")) == ("with_owner", "call_booked")
