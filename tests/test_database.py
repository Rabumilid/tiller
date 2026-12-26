"""The database itself holds the rules that must survive a bug in the code."""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from simulation.crashes import message
from tiller.db import metadata
from tiller.effects import propose
from tiller.schemas import OrderPilot, Tier


def test_the_migrations_and_the_tables_agree(engine):
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), metadata) == []


def test_the_words_do_not_change_the_intent_key():
    first, second = message(), message()
    assert first.body != second.body
    assert first.content_hash != second.content_hash
    assert first.intent_key == second.intent_key == "lucia:week3:1"
    order = OrderPilot(
        prospect="priya",
        price_usd=1500,
        contract_id="c-7",
        company="fernlight",
        brief="A desk",
        stamps={"product/delivery-harness": "1.0.0"},
    )
    assert order.intent_key == "pilot:c-7"


@pytest.mark.parametrize("change", [{"prospect": "a:b"}, {"step": ""}, {"stamps": {}}, {"to": "lucia"}])
def test_an_action_that_could_confuse_the_key_or_the_checks_is_refused(change):
    with pytest.raises(ValidationError):
        message(**change)


def test_a_second_proposal_keeps_the_first(engine, clock, row):
    first = message()
    with engine.begin() as conn:
        assert propose(conn, clock, first, Tier.WAIT) == propose(conn, clock, message(), Tier.WAIT)
    assert row().payload["body"] == first.body


def test_a_never_action_is_refused_on_the_spot(engine, clock, row):
    with engine.begin() as conn:
        propose(conn, clock, message(), Tier.NEVER)
    assert row().state == "refused"


def test_an_action_redrafted_again_and_again_goes_to_the_owner(engine, clock, row):
    for _ in range(5):
        with engine.begin() as conn:
            propose(conn, clock, message(), Tier.ACT_AND_TELL)
            conn.execute(text("UPDATE actions SET state = 'voided'"))
    with engine.begin() as conn:
        propose(conn, clock, message(), Tier.ACT_AND_TELL)
    assert (row().revision, row().state) == (6, "waiting")


@pytest.mark.parametrize(
    "statement",
    [
        (
            "INSERT INTO runs (event_id, agent, thread_key, state, created_at) VALUES (1, 'a', 't', 'queued', now()),"
            " (2, 'a', 't', 'queued', now())"
        ),
        (
            "INSERT INTO actions (intent_key, kind, payload, content_hash, stamps, tier, state, created_at, updated_at)"
            " VALUES ('k', 'x', '{}', 'h', '{}', 'act', 'sent', now(), now())"
        ),
        (
            "INSERT INTO actions (intent_key, kind, payload, content_hash, stamps, tier, state, created_at, updated_at)"
            " VALUES ('k', 'x', '{}', 'h', '{}', 'act', 'lost', now(), now())"
        ),
        (
            "INSERT INTO memory_entries (scope, scope_key, text, source, trust, created_at) VALUES ('business', 'x',"
            " 'Meron agreed to 30%', 'mail', 'untrusted', now())"
        ),
    ],
)
def test_the_database_refuses_states_that_must_not_exist(engine, statement):
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO events (source, external_id, kind, thread_key, payload, state, received_at) "
                "VALUES ('s', '1', 'k', 't', '{}', 'new', now()), ('s', '2', 'k', 't', '{}', 'new', now())"
            )
        )
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text(statement))
