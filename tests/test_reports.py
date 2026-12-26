"""The reports say what the saved runs and the registry say."""

import re

import yaml

from evals.cases import CASES
from scripts import reports


def test_the_reports_are_up_to_date():
    assert reports.out_of_date() == [], "run scripts/reports.py"


def test_every_eval_case_has_its_lesson():
    lessons = yaml.safe_load((reports.ROOT / "evals" / "lessons.yaml").read_text())
    assert set(lessons) == set(CASES)
    assert {field for lesson in lessons.values() for field in lesson} == {
        "title",
        "went_wrong",
        "sensible_because",
        "now",
        "costs",
        "stops_holding",
    }


def test_a_try_that_proves_nothing_is_not_called_a_failure(tmp_path):
    def one(*problems):
        return {"case": "c", "flawed": False, "problems": list(problems)}

    run = {
        "tries": [
            one(),
            one("bram said 1 of 2 lines, so this proves nothing"),
            one("wrote after a stop: noor", "noor said 0 of 1 lines, so this proves nothing"),
        ]
    }
    assert reports.tries("c", reports.ROOT / "x.json", run) == "[1 of 3, 1 failed, 1 undecided](x.json)"


def test_every_link_leads_to_a_file():
    broken = []
    for file in [
        *reports.ROOT.glob("*.md"),
        *(reports.ROOT / "docs").glob("*.md"),
        reports.ROOT / "memory" / "README.md",
    ]:
        for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", file.read_text()):
            if not target.startswith("http") and not (file.parent / target).exists():
                broken.append(f"{file.name}: {target}")
    assert broken == []


def test_every_file_that_a_claim_names_is_there():
    claims = yaml.safe_load((reports.TEXTS / "claims.yaml").read_text())["claims"]
    assert [file for one in claims for file in one["files"] if not list(reports.ROOT.glob(file))] == []


def test_nobody_in_the_traces_is_real():
    """Every address ends in a name that can never belong to anybody."""
    address = re.compile(r"[\w.+-]+@(?:[\w-]+\.)+[A-Za-z]{2,}")
    found = {
        one
        for file in (reports.ROOT / "traces").rglob("*")
        if file.is_file()
        for one in address.findall(file.read_text())
        if not one.endswith((".example", ".test", ".invalid"))
    }
    assert found == set()
