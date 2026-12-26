"""The scripts that save evidence, where a mistake would make a report wrong."""

import json

import yaml

from scripts.audit import RULES, Run
from scripts.figures import GRADED
from scripts.saved import ROOT, TRACES
from scripts.second_product import ENTRY
from tiller.schemas import Product


def test_every_mail_of_the_graded_runs_is_in_the_audit():
    listed = yaml.safe_load((ROOT / "scripts" / "texts" / "instructions.yaml").read_text())
    for folder in GRADED:
        assert {e["external_id"] for e in Run(folder).events if e["payload"].get("from_email")} == set(listed)


def test_the_audit_sees_a_broken_rule():
    """The first graded run ordered for a small company without asking. An audit that finds nothing there is no audit."""
    _, broken = RULES["A company under ten people is ordered for only with approval"](Run(GRADED[0]))
    assert broken


def test_the_second_product_is_only_an_example():
    draft = yaml.safe_load((ROOT / "registry" / "products" / "policy-check.yaml").read_text())
    assert draft["status"] == "draft"
    assert Product.model_validate(yaml.safe_load(ENTRY.read_text())).id == draft["id"]


def test_the_costs_of_every_day_and_agent_add_up():
    ledger = json.loads((TRACES / "costs" / "ledger.json").read_text())
    parts = [agent for day in ledger["by_day_and_agent"].values() for agent in day.values()]
    assert abs(sum(one["cost_usd"] for one in parts) - ledger["total"]["cost_usd"]) < 0.0001
    assert sum(one["calls"] for one in parts) == ledger["total"]["calls"]
