"""An entry that breaks its rules is refused, and a saved version never changes."""

from pathlib import Path

import pytest
import yaml
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tiller.registry.loader import RegistryError, load, make_live, read, save_version
from tiller.registry.reads import live

SEED = Path(__file__).parent.parent / "registry"

GOOD = {
    "owner/meron.yaml": {
        "id": "meron",
        "version": "2.0.0",
        "name": "Meron",
        "contacts": ["m@millrace.example"],
        "stand_ins": ["dawit"],
        "goal": {
            "text": "Book calls",
            "measure": "calls booked",
            "target": 6,
            "starts": "2026-12-07",
            "ends": "2027-01-03",
        },
        "approval_limits": {"max_order_usd": "1500"},
        "tone": "Plain",
    },
    "products/desk.yaml": {
        "id": "desk",
        "version": "1.0.0",
        "status": "live",
        "owner": "meron",
        "fit_signs": ["rules"],
        "offer": {"price_usd": "600", "unit": "accepted change"},
        "delivery_channel": "factory_v1",
        "capacity": 1,
        "claims": [{"id": "fast", "text": "Built in 10 minutes", "evidence": "evidence/fast.md"}],
        "limits": ["No apps"],
    },
    "rules/opt-out.yaml": {
        "id": "opt-out",
        "version": "1.0.0",
        "number": 1,
        "text": "Never write to anyone opted out.",
        "scope": "all",
        "owner": "meron",
        "starts": "2026-12-07",
        "enforced": True,
        "check": "not_opted_out",
    },
    "agents/base.yaml": {
        "id": "base",
        "version": "1.0.0",
        "goal": "Shared limits",
        "instructions": "Be plain.",
        "model": "economy",
        "budget": {"tokens_per_step": 6000, "max_steps": 20, "max_cost_usd": "0.50"},
        "tools": {"draft": "act", "send_message": "act_and_tell", "discount": "wait", "approve": "never"},
        "context": ["owner"],
        "memory_scopes": ["own_work"],
        "rules": ["opt-out"],
    },
    "agents/outreach.yaml": {
        "id": "outreach",
        "version": "1.0.0",
        "base": "base",
        "goal": "First messages",
        "instructions": "Write short.",
        "model": "economy",
        "budget": {"tokens_per_step": 5000, "max_steps": 10, "max_cost_usd": "0.20"},
        "tools": {"draft": "act", "send_message": "wait"},
        "context": ["offer"],
        "memory_scopes": ["prospect"],
    },
}


@pytest.fixture
def folder(tmp_path):
    def write(changes=None, drop=()):
        for name, entry in GOOD.items():
            if name in drop:
                continue
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(yaml.safe_dump(entry | (changes or {}).get(name, {})))
        (tmp_path / "evidence").mkdir(exist_ok=True)
        (tmp_path / "evidence/fast.md").write_text("9 min 40 s")
        return tmp_path

    return write


def test_a_good_folder_loads(folder, engine, clock):
    with engine.begin() as conn:
        assert len(load(conn, clock, folder())) == 5
        assert live(conn, "agent", "outreach").tools["send_message"] == "wait"
        assert load(conn, clock, folder()) == []  # loading it again changes nothing


def test_the_registry_in_this_repository_is_valid():
    assert {entry.kind for entry in read(SEED)} == {"owner", "product", "agent", "rule"}


AGENT, PRODUCT, RULE, OWNER = "agents/outreach.yaml", "products/desk.yaml", "rules/opt-out.yaml", "owner/meron.yaml"


@pytest.mark.parametrize(
    "name, change, why",
    [
        (OWNER, {"goal": {"text": "Sell", "target": 6, "starts": "2026-12-07", "ends": "2027-01-03"}}, "measure"),
        (OWNER, {"goal": GOOD[OWNER]["goal"] | {"measure": " "}}, "measure"),
        (PRODUCT, {"claims": [{"id": "fast", "text": "Fast"}]}, "evidence"),
        (PRODUCT, {"claims": [{"id": "fast", "text": "Fast", "evidence": "evidence/none.md"}]}, "none.md"),
        (PRODUCT, {"claims": [{"id": "fast", "text": "Fast", "evidence": "../../etc/passwd"}]}, "passwd"),
        (PRODUCT, {"delivery_channel": None}, "channel"),
        (PRODUCT, {"owner": "nobody"}, "nobody"),
        (RULE, {"check": None}, "check"),
        (RULE, {"check": "wishful"}, "wishful"),
        (AGENT, {"tools": {"discount": "act"}}, "discount"),
        (AGENT, {"tools": {"approve": "wait"}}, "approve"),
        (AGENT, {"tools": {"wire_money": "act"}}, "wire_money"),
        (AGENT, {"waives_rules": ["opt-out"]}, "waives_rules"),
        (AGENT, {"base": "ghost"}, "ghost"),
        (AGENT, {"base": None}, "base"),
        (AGENT, {"colour": "blue"}, "colour"),
    ],
)
def test_a_bad_entry_is_refused_and_nothing_is_loaded(folder, engine, clock, name, change, why):
    with engine.begin() as conn:
        with pytest.raises(RegistryError, match=why):
            load(conn, clock, folder({name: change}))
        assert conn.scalar(text("SELECT count(*) FROM registry_versions WHERE id IN ('desk', 'base')")) == 0


def test_an_agent_keeps_the_rules_and_tiers_of_its_base(folder):
    outreach = next(entry for entry in read(folder()) if entry.id == "outreach")
    assert outreach.rules == ["opt-out"]
    assert outreach.tools == {"draft": "act", "send_message": "wait", "discount": "never", "approve": "never"}


def test_the_same_version_with_other_content_is_refused(folder, engine, clock):
    with engine.begin() as conn:
        load(conn, clock, folder())
        with pytest.raises(RegistryError, match="new version"):
            load(conn, clock, folder({PRODUCT: {"offer": {"price_usd": "750", "unit": "accepted change"}}}))


def test_a_new_version_takes_over_and_the_old_one_stays(folder, engine, clock):
    with engine.begin() as conn:
        load(conn, clock, folder())
        load(
            conn,
            clock,
            folder({PRODUCT: {"version": "1.1.0", "offer": {"price_usd": "750", "unit": "accepted change"}}}),
        )
        assert live(conn, "product", "desk").offer.price_usd == 750
        assert conn.scalar(text("SELECT count(*) FROM registry_versions WHERE id = 'desk'")) == 2


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE registry_versions SET body = '{}' WHERE kind = 'product'",
        "DELETE FROM registry_versions",
        "UPDATE trace_steps SET reason = 'x'",
        "DELETE FROM trace_steps",
    ],
)
def test_the_database_refuses_to_change_history(engine, clock, statement):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO trace_steps (at, what) VALUES (now(), 'step')"))
    with pytest.raises(DBAPIError, match="cannot be changed"), engine.begin() as conn:
        conn.execute(text(statement))


def test_two_versions_cannot_both_be_live(engine, clock):
    from conftest import product

    with pytest.raises(IntegrityError), engine.begin() as conn:
        save_version(conn, clock, product("2.0.0"))
        conn.execute(text("UPDATE registry_versions SET live = true WHERE kind = 'product'"))


def test_going_back_to_an_old_version(engine, clock, new_price):
    from conftest import product

    new_price()
    with engine.begin() as conn:
        make_live(conn, product("1.0.0"))
        assert live(conn, "product", "delivery-harness").version == "1.0.0"
