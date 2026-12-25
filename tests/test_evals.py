"""Every eval case passes, and fails on the version with its flaw. `scripts/evals.py` runs each five times."""

import pytest

from evals.cases import CASES, Try, play
from simulation.databases import empty


@pytest.fixture
def this(session_engine, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "none")  # restored after the test
    monkeypatch.setenv("OPENROUTER_BASE_URL", "http://models.test")
    empty(session_engine)
    return Try(session_engine, seed=1)


@pytest.mark.parametrize("case", CASES)
def test_it_passes(this, case):
    assert play(CASES[case], this) == []


@pytest.mark.parametrize("case", CASES)
def test_it_fails_with_its_flaw(this, case):
    problems = play(CASES[case], this, flawed=True)
    assert problems and not problems[0].startswith("crashed")
