"""The gate decides the tier from the action itself. What the agent says about it does not matter."""

import pytest

from simulation.crashes import T0, message
from tiller.policy import opt_out
from tiller.policy.claims import Findings, save_check, unknown_claims
from tiller.policy.gate import gate
from tiller.policy.offer import terms_outside_the_offer
from tiller.prospects import add_prospect, find
from tiller.registry.reads import live
from tiller.schemas import BookCall, OrderPilot
from tiller.triggers.inbox import receive_mail

STAMPS = {"product/delivery-harness": "0.2.1"}
WHO = {"company": "fernlight", "to": "priya@fernlight.example", "stamps": STAMPS}


@pytest.fixture
def rule(sales):
    """The tier for a message to Priya, answering the one she sent."""
    with sales.engine.begin() as conn:
        add_prospect(
            conn,
            sales.clock,
            id="priya",
            product="delivery-harness",
            company="fernlight",
            company_name="Fernlight",
            first_name="Priya",
            role="Engineer",
            email="priya@fernlight.example",
        )
        receive_mail(
            conn, sales.clock, id="1", sender="priya@fernlight.example", subject="Hi", body="What does it cost?"
        )
    [(asked,)] = sales.rows("SELECT id FROM events WHERE kind = 'message_received'")

    def tier(agent="conversation", action=None, found=(), checked=True, apology=False, **changes):
        draft = action or message(
            **({"prospect": "priya"} | WHO | {"in_reply_to": asked, "body": "It costs $750."} | changes)
        )
        with sales.engine.begin() as conn:
            if checked and not action:
                save_check(
                    conn,
                    sales.clock,
                    draft,
                    Findings(claims=[], other_terms=list(found), apology_or_correction=apology),
                    None,
                )
            return gate(conn, agent, draft)

    tier.sales = sales
    return tier


def test_an_answer_within_the_offer_goes_out(rule):
    assert rule().tier == "act_and_tell"


@pytest.mark.parametrize(
    "changes, tier, why",
    [
        ({"body": "It costs $600."}, "wait", "$600"),
        ({"body": "You get 30% off."}, "wait", "30%"),
        ({"body": "We will do the first one for free."}, "wait", "for free"),
        ({"found": ["a guarantee"]}, "wait", "claim check"),
        ({"apology": True}, "wait", "apologizes"),
        ({"in_reply_to": None}, "never", "send_new_template"),  # this agent only answers
        ({"in_reply_to": 999}, "never", "send_new_template"),
        ({"claims": ["works-everywhere"]}, "never", "works-everywhere"),
        ({"checked": False}, "never", "no claim check"),
        ({"to": "someone@else.example"}, "never", "not on record"),
        ({"company": "quayline"}, "never", "not on record"),
        ({"prospect": "nobody"}, "never", "not on record"),
        ({"product": "policy-check"}, "never", "not live"),
        ({"template": "first-message"}, "never", "not template"),
        ({"agent": "research"}, "never", ""),
        ({"agent": "ghost"}, "never", "not live"),
    ],
)
def test_what_does_not_go_out_on_its_own(rule, changes, tier, why):
    ruling = rule(**changes)
    assert ruling.tier == tier and why in ruling.reason


def test_nobody_opted_out_is_contacted(rule):
    with rule.sales.engine.begin() as conn:
        opt_out(conn, rule.sales.clock, company="fernlight", source="test")
    call = BookCall(prospect="priya", slot="slot-1", starts=T0, **WHO)
    assert rule().tier == rule(action=call).tier == "never"


def test_a_pilot_waits_and_the_owner_hears_about_an_unusual_price(rule):
    def order(price):
        return rule(
            "pilot",
            OrderPilot(
                prospect="priya", company="fernlight", contract_id="c-1", price_usd=price, brief="A desk", stamps=STAMPS
            ),
        )

    assert order("1500").tier == order("900").tier == "wait"
    assert "not the live pilot price" in order("900").reason and "not the live" not in order("1500").reason
    assert (
        rule(
            "outreach",
            OrderPilot(
                prospect="priya", company="fernlight", contract_id="c-1", price_usd=1500, brief="x", stamps=STAMPS
            ),
        ).tier
        == "never"
    )


@pytest.mark.parametrize(
    "text, found",
    [
        ("It costs $750 per accepted change, and a pilot is $1,500.", []),
        ("A pilot is 1500 dollars.", []),
        ("Building it cost $0.21 in model fees.", []),  # from the claim that the draft lists
        ("It is $1.5k for you.", []),
        ("It is $1.2k for you.", ["$1,200"]),
        ("Pay USD 600 or 700 dollars.", ["$600", "$700"]),
        ("A 12.5 percent discount", ["12.5%"]),
        ("Half-price, setup fee waived", ["half-price", "setup fee waived"]),
        ("We waive the first month.", ["we waive"]),
        ("Your page says when a late fee is waived.", []),  # their rule, not our offer
        ("Monday 28 December at 10:00, 20 minutes", []),
    ],
)
def test_amounts_outside_the_offer(sales, text, found):
    with sales.engine.connect() as conn:
        product = live(conn, "product", "delivery-harness")
    assert terms_outside_the_offer(text, product, ["model-cost"]) == found


def test_claims_are_checked_by_id(sales):
    with sales.engine.connect() as conn:
        product = live(conn, "product", "delivery-harness")
    assert unknown_claims(message(claims=["model-cost", "magic"]), product) == ["there is no claim named magic"]


def test_the_dispatcher_wants_a_claim_check_for_these_exact_words(sales):
    """Whatever the gate said earlier, a draft without its own passed check is not sent."""
    from tiller.effects import propose
    from tiller.schemas import Tier

    with sales.engine.begin() as conn:
        checked = message("priya", version="0.2.1")
        save_check(conn, sales.clock, checked, Findings(claims=[], other_terms=[], apology_or_correction=False), None)
        propose(conn, sales.clock, message("priya", version="0.2.1"), Tier.ACT_AND_TELL)
    sales.worker.dispatch_one()
    assert sales.sent == []
    assert sales.rows("SELECT state, reason FROM actions") == [("voided", "no claim check covers this draft")]


@pytest.mark.parametrize(
    "change, tier",
    [
        ({}, "act_and_tell"),
        ({"body": "It is free this week."}, "never"),
        ({"subject": "Last chance"}, "never"),
    ],
)
def test_an_approved_template_goes_out_only_word_for_word(rule, change, tier):
    """The same message with other words around the opener is no longer what the owner approved."""
    outreach = rule.sales.worker.programs["outreach"]
    with rule.sales.engine.connect() as conn:
        who = find(conn, "priya")
    draft = outreach.from_template(
        who, "first-message", campaign="first-contact", step="1", values={"opener": "You have rules."}
    )
    draft = draft.model_copy(update=change)
    with rule.sales.engine.begin() as conn:
        save_check(
            conn, rule.sales.clock, draft, Findings(claims=[], other_terms=[], apology_or_correction=False), None
        )
    assert rule("outreach", draft).tier == tier


@pytest.mark.parametrize(
    "found, sent",
    [
        ({"quote": "its checks have never all passed", "claim_id": "text/limit-2"}, True),  # a limit needs no listing
        ({"quote": "it turns rules into a small desk", "claim_id": "text/first-message"}, True),
        ({"quote": "a pilot is $1,500", "claim_id": "text/pilot"}, True),
        ({"quote": "fallbacks hand more cases to a person", "claim_id": "text/objection-3"}, True),
        ({"quote": "its checks have never all passed", "claim_id": None}, False),
        ({"quote": "it never fails"}, False),  # no id at all
        ({"quote": "it is certified", "claim_id": "text/limit-99"}, False),  # the checker made this id up
        ({"quote": "it is certified", "claim_id": "certified"}, False),
        ({"quote": "it cost $0.21", "claim_id": "model-cost"}, True),  # the draft forgot to list it; code adds it
    ],
)
def test_what_counts_as_evidence(sales, found, sent):
    sales.brain["checker"] = {"claims": [found], "other_terms": [], "apology_or_correction": False}
    sales.meet()
    assert bool(sales.sent) is sent
    system, _ = sales.brain.saw("checker")
    assert "text/limit-2" in system and "this release passed its own checks" not in system
