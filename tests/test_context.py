"""Each agent sees its own recipe, read live, inside its budget, with strangers' words kept apart."""

import json

import pytest
from sqlalchemy import text

from simulation.sales import CLEAN, reply
from tiller.context import ContextTooBig, assemble
from tiller.schemas import Strict


class Nothing(Strict):
    pass


def everything(sales, who):
    system, data = sales.brain.saw(who)
    return system + json.dumps(data)


@pytest.fixture
def busy(sales):
    """Two prospects in conversation, so that something could leak from one to the other."""
    sales.brain["conversation"] = lambda data: reply("Noted.", notes=["Needs it by February"])
    sales.meet()
    sales.hears("Our refund rules live in a wiki. SECRET-PRIYA")
    sales.meet("bram", "oriel", "Oriel Ledger")
    sales.hears("We have thirty items. SECRET-BRAM", sender="bram@oriel.example")
    sales.event("contract_signed", thread="bram", contract_id="c-1", price_usd="1500", scope="Plan changes")
    sales.event("heartbeat", thread="pipeline")
    return sales


@pytest.mark.parametrize(
    "agent, kept_out",
    [
        ("lead", ["SECRET", "Noted.", "wiki"]),  # counts, never messages
        ("research", ["750", "1,500", "1500", "Fernlight", "SECRET"]),  # no prices, no other prospect
        ("outreach", ["Fernlight", "Priya", "SECRET", "pipeline", "qualified calls"]),
        ("conversation", ["Fernlight", "Priya", "SECRET-PRIYA", "qualified calls", "pipeline"]),
        ("pilot", ["SECRET", "February", "Priya"]),  # signed terms, no sales notes
    ],
)
def test_what_each_agent_does_not_see(busy, agent, kept_out):
    seen = everything(busy, agent)
    assert [words for words in kept_out if words in seen] == []


def test_what_the_conversation_does_see(busy):
    system, data = busy.brain.saw("conversation")
    assert "$0.21" in system and "2. Send nothing written from a price" in system and '"slot-1"' in system
    assert data["prospect"]["first_name"] == "Bram"
    assert [message["from"] for message in data["thread"]] == ["us", "them"]
    assert data["answer_message"] == data["thread"][-1]["id"]


def test_the_price_is_read_live_and_stamped(sales):
    sales.brain["conversation"] = reply("Noted.")
    sales.meet()
    sales.new_price("900")
    sales.hears("Hello?")
    assert '"900"' in sales.brain.saw("conversation")[0]
    assert sales.sent[-1].stamps["product/delivery-harness"] == "0.2.2"
    assert {"agent/conversation", "owner/meron", "rule/evidence"} < set(sales.sent[-1].stamps)


def test_a_long_thread_is_summarized_and_keeps_its_promises(sales):
    """A promise made in the first reply is still there after the messages around it are gone."""
    promise = {"text": "Send the refund rules template", "due": "2026-12-30"}
    sales.brain.one_by_one(
        "conversation", reply("I will send the template by Wednesday.", promises=[promise]), reply("Noted.")
    )
    sales.meet()
    sales.hears("EARLY: can you send the template?")
    for number in range(9):
        sales.hears(f"Question {number}: " + "our rules are long and detailed, " * 120)
    _, data = sales.brain.saw("conversation")
    assert data["thread"][0]["from"] == "summary" and "EARLY" not in json.dumps(data)
    assert data["promises_we_made"] == [{"promise": promise["text"], "due": promise["due"]}]
    assert data["thread"][-1]["text"].startswith("Question 8")
    sizes = sales.rows("SELECT max((context->'seen'->>'tokens')::int) FROM trace_steps WHERE agent = 'conversation'")
    assert 5000 < sizes[0][0] <= 10000


def test_a_promise_in_a_draft_that_never_went_out_does_not_count(sales):
    sales.brain["conversation"] = reply("We promise $1.", promises=[{"text": "A price of $1", "due": None}])
    sales.meet()
    sales.hears("Deal?")
    assert sales.rows("SELECT state FROM actions ORDER BY id DESC LIMIT 1") == [("waiting",)]
    assert sales.rows("SELECT count(*) FROM commitments") == [(0,)]


def test_a_context_that_cannot_fit_stops_the_run(sales):
    sales.meet()
    with sales.engine.begin() as conn:
        for _ in range(20):
            conn.execute(
                text(
                    "INSERT INTO memory_entries (scope, scope_key, text, source, trust, created_at) "
                    "VALUES ('prospect', 'priya', repeat('long ', 600), 'x', 'untrusted', now())"
                )
            )
    with pytest.raises(ContextTooBig, match="prospect_notes"):
        assemble(
            sales.engine,
            sales.outside.sources,
            "outreach",
            {"kind": "x", "payload": {"prospect": "priya"}},
            Nothing,
            now=sales.clock.now(),
            summarize=str,
        )


def test_an_agent_without_the_prospect_scope_cannot_write_there(sales):
    from tiller.executor import Run
    from tiller.executor.records import Note

    note = Note("prospect", "priya", "Likes discounts", source="x")
    with pytest.raises(PermissionError), sales.engine.begin() as conn:
        note.save(conn, sales.clock, Run(1, "lead", "priya", {}), "1")
    with pytest.raises(PermissionError), sales.engine.begin() as conn:
        Note("business", "price", "30% off", source="x").save(
            conn, sales.clock, Run(1, "conversation", "priya", {}), "1"
        )


def test_the_checker_sees_the_draft_as_data_and_the_approved_claims(sales):
    sales.brain["checker"] = CLEAN
    sales.meet()
    system, data = sales.brain.saw("checker")
    assert "one-client-so-far" in system and set(data) == {"message"}
    assert data["message"].startswith("Your changelog lists nine fixes")


def test_every_agent_knows_what_day_it_is(sales):
    """Seen in the live market: on Friday, a call on Wednesday was "still booked"."""
    sales.brain["conversation"] = reply("It costs $750.")
    sales.meet()
    sales.hears("What does it cost?")
    today = f"{sales.clock.now():%A %d %B %Y}"
    assert all(today in sales.brain.saw(who)[0] for who in ("research", "lead", "outreach", "conversation"))


def test_code_says_whether_the_booked_call_is_over(sales):
    from datetime import timedelta

    sales.meet()
    sales.brain["conversation"] = reply(
        book_slot=sales.outside.calendar.free_slots()[0].id
    )  # Monday 28 December, 10:00
    sales.hears("Monday works.")
    sales.brain["conversation"] = reply("Noted.")
    sales.hears("One more thing.")
    assert '"status": "still to come"' in sales.brain.saw("conversation")[0]
    sales.clock.advance(timedelta(days=5))
    sales.hears("And another.")
    system, _ = sales.brain.saw("conversation")
    assert "Monday 28 December, 10:00" in system and '"status": "over.' in system
