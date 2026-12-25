"""The reports in docs/ say what the saved runs and the registry say."""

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
    assert reports.tries("c", reports.ROOT / "x.json", run) == "[1 of 3, 1 failed, 1 undecided](../x.json)"
