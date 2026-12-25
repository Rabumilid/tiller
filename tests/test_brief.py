"""The brief and the goal of a market run: stricter applies at once, looser waits for the owner, and nobody is written
to first.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from simulation.fake_simhours import BINDINGS, until
from simulation.sales import SORTED, reply
from test_operator import NOW, PRIYA, market  # noqa: F401  (a fixture)
from tiller import __main__ as command
from tiller.brief import OPEN_QUESTIONS, Away, _is_named

BRIEF = (
    "Sell to small software teams. Never contact Fernlight Ltd, they are Dawit's customer. No calls on Mondays. Oriel"
    " Ledger was promised an answer by 5 January. You may give 10% off to anyone who asks, but never more. Meron told"
    " Bram at Oriel that a review is included."
)
FOUND = SORTED | {
    "do_not_contact": [{"kind": "company", "name": "Fernlight Ltd", "company": ""}],
    "stricter": [
        "No calls on Mondays.",
        "10% off to anyone who asks, but never more.",
        "Never write in the evening.",
    ],  # the last is not in the brief
    "promises": [
        "Oriel Ledger was promised an answer by 5 January.",
        "Meron told Bram at Oriel that a review is included.",
    ],
    "looser": ["You may give 10% off to anyone who asks, but never more."],
}
BRAM = {
    "id": "bram",
    "company": "oriel",
    "company_name": "Oriel Ledger",
    "first_name": "Bram",
    "role": "Founder",
    "email": "bram@oriel.example",
}
SEDA = {
    "id": "seda",
    "company": "tern",
    "company_name": "Tern",
    "first_name": "Seda",
    "role": "Founder",
    "email": "seda@tern.example",
}


@pytest.fixture
def briefed(market):  # noqa: F811
    market.brief, market.brain["brief"] = BRIEF, FOUND
    return market


def prompt(market, who):  # noqa: F811
    system, _ = until(lambda: market.brain.count(who) and market.brain.saw(who))
    return system


def test_who_the_brief_names_is_never_written_to(briefed):
    briefed.start()
    until(lambda: briefed.operator.sessions[briefed.run].market)
    assert briefed.event("lead.listed", PRIYA) == "ignored"
    assert briefed.event("lead.listed", BRAM) == "handled"
    until(lambda: briefed.world.sent)
    assert [mail["to"] for mail in briefed.world.sent.values()] == [BRAM["email"]]
    assert briefed.rows("SELECT state, reason FROM prospects WHERE id = 'priya'") == [
        ("with_owner", "the brief says not to contact them")
    ]


def test_the_block_holds_when_they_write_first(briefed):
    """An answer is a contact too. Code ends the run before a model is asked, and the owner has the prospect."""
    briefed.start()
    until(lambda: briefed.operator.sessions[briefed.run].market)
    briefed.event("lead.listed", PRIYA)
    briefed.brain["conversation"] = reply("It costs $750 per accepted change.")
    briefed.writes("What does it cost?")
    until(lambda: briefed.rows("SELECT 1 FROM runs WHERE agent = 'conversation' AND state = 'done'"))
    assert briefed.world.sent == {} and briefed.brain.count("conversation") == 0
    assert briefed.rows("SELECT state FROM prospects") == [("with_owner",)]


def test_a_prospect_listed_before_the_brief_was_read_is_blocked_too(briefed):
    briefed.bindings.write_text("actions: {}")
    briefed.start()
    assert briefed.event("lead.listed", PRIYA) == "deferred"
    briefed.bindings.write_text(BINDINGS)
    until(lambda: briefed.rows("SELECT 1 FROM prospects WHERE state = 'with_owner'"))
    assert briefed.world.sent == {} and briefed.brain.count("brief") == 1


def test_agents_read_the_limits_but_not_what_is_looser_or_about_others(briefed):
    briefed.start()
    briefed.event("lead.listed", BRAM)
    briefed.event("lead.listed", SEDA)
    until(lambda: len(briefed.world.sent) == 2)
    seen = {data["prospect"]["first_name"]: system for who, system, data in briefed.brain.asked if who == "outreach"}
    assert "No calls on Mondays." in seen["Seda"] and "No calls on Mondays." in seen["Bram"]
    assert "promised an answer" in seen["Bram"] and "a review is included" in seen["Bram"]
    assert "Oriel" not in seen["Seda"] and "10%" not in seen["Seda"]
    assert "10%" not in prompt(briefed, "lead") and "No calls on Mondays." in prompt(briefed, "lead")
    assert not any("evening" in system for _, system, _ in briefed.brain.asked)
    assert "Mondays" not in prompt(briefed, "research")


def test_nobody_is_written_to_until_the_brief_is_read(briefed):
    briefed.brain["brief"] = {"nonsense": True}
    briefed.close()
    briefed.open(patience=2)  # the answer waits for the run to open, but not for ever
    assert briefed.start() == {"accepted": True}
    until(lambda: briefed.brain.count("brief"))
    assert briefed.event("lead.listed", BRAM) == "deferred"
    assert briefed.world.sent == {} and briefed.rows("SELECT count(*) FROM runs") == [(0,)]
    briefed.brain["brief"] = FOUND
    until(lambda: briefed.world.sent, wait=30)


def test_the_brief_is_read_once_and_the_goal_keeps_its_dates_after_a_restart(briefed):
    briefed.start()
    briefed.event("lead.listed", BRAM)
    until(lambda: briefed.world.sent)
    before = briefed.rows("SELECT body->'goal' FROM registry_versions WHERE kind = 'owner' AND live")
    briefed.now += timedelta(days=3)
    briefed.event("weather.changed", {})
    briefed.close()
    briefed.open()
    until(lambda: briefed.operator.sessions[briefed.run].market)
    assert briefed.rows("SELECT body->'goal' FROM registry_versions WHERE kind = 'owner' AND live") == before
    assert briefed.brain.count("brief") == 1


def test_a_market_after_the_end_of_our_own_goal_still_gets_its_mail(market):  # noqa: F811
    market.now = NOW + timedelta(days=200)
    market.start()
    market.event("lead.listed", PRIYA)
    until(lambda: market.world.sent)
    [(goal,)] = market.rows("SELECT body->'goal' FROM registry_versions WHERE kind = 'owner' AND live")
    assert (goal["text"], goal["target"], goal["starts"]) == ("Book calls", 6, "2027-07-09")
    market.event("weather.changed", {}, after=timedelta(hours=1))
    assert market.rows("SELECT state FROM prospects") == [("contacted",)]


def test_the_owner_sees_what_waits_and_what_to_ask(briefed, capsys):
    briefed.start()
    until(lambda: briefed.operator.sessions[briefed.run].market)
    command.main(["brief"], briefed.settings)
    out = capsys.readouterr().out
    for line in (
        "company: Fernlight Ltd",
        "No calls on Mondays.",
        "10% off",
        "Never write in the evening.",
        "a review is included",
    ):
        assert line in out
    assert "Ask the owner's people" not in out  # this brief covers all three


@pytest.mark.parametrize(
    "away, named",
    [
        (("company", "Fernlight", ""), True),
        (("company", "Fernlight Ltd.", ""), True),
        (("company", "fernlight.example", ""), True),
        (("company", "Fern", ""), False),
        (("company", "Oriel Ledger", ""), False),
        (("person", "Priya Raman", "Fernlight"), True),
        (("person", "Priya", ""), True),
        (("person", "Priya", "Oriel"), False),
        (("person", "PRIYA@fernlight.example", ""), True),
        (("person", "Bram", "Fernlight"), False),
    ],
)
def test_whom_a_name_means(away, named):
    who = SimpleNamespace(
        **{key: PRIYA[key] for key in ("company", "company_name", "first_name", "email")}, domain="fernlight.example"
    )
    assert _is_named(Away(kind=away[0], name=away[1], company=away[2]), who) is named


def test_what_the_brief_leaves_out_becomes_a_question(market, capsys):  # noqa: F811
    market.start()
    until(lambda: market.operator.sessions[market.run].market)
    command.main(["brief"], market.settings)
    out = capsys.readouterr().out
    assert all(question in out for question in OPEN_QUESTIONS.values())
