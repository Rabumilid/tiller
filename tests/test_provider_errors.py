"""What each answer from the provider leads to."""

from datetime import timedelta

import pytest
from sqlalchemy import text

from simulation.crashes import PAST_THE_LEASE, Outreach, make_worker
from tiller.executor import StepResult
from tiller.triggers import receive


def begin(engine, clock):
    with engine.begin() as conn:
        receive(conn, clock, "timer", "1", "timer", "lucia", {})


def test_a_clear_no_is_voided_and_not_tried_again(engine, provider, clock, row):
    begin(engine, clock)
    provider.reject = True
    make_worker(engine, provider.url, clock, programs={"outreach": OneDraft()}).work_until_idle()
    assert row().state == "voided"
    assert "422" in row().reason


def test_no_answer_is_looked_up_and_not_resent(engine, provider, clock, row):
    """The provider took the message and the reply was lost."""
    begin(engine, clock)
    provider.drop_reply = True
    worker = make_worker(engine, provider.url, clock)
    worker.work_until_idle()
    assert row().state == "sending"
    provider.drop_reply = False
    clock.advance(PAST_THE_LEASE)
    worker.work_until_idle()
    assert (row().state, len(provider.sent)) == ("sent", 1)


class OneDraft:
    """Drafts for a timer, and leaves a voided message alone."""

    def step(self, run, saved):
        if run.event["kind"] == "action_voided":
            return StepResult("leave", {}, done=True)
        return Outreach().step(run, saved)


def test_the_trace_tells_the_story_without_the_message(engine, provider, clock):
    begin(engine, clock)
    provider.drop_reply = True
    worker = make_worker(engine, provider.url, clock)
    worker.work_until_idle()
    clock.advance(PAST_THE_LEASE)
    worker.work_until_idle()
    with engine.connect() as conn:
        lines = conn.execute(text("SELECT * FROM trace_steps ORDER BY id")).all()
    assert [line.what for line in lines] == [
        "step",
        "action.approved",
        "step",
        "step",
        "run.done",
        "send.unclear",
        "action.sent",
    ]
    assert "written fresh" not in str(lines)


def test_a_send_that_could_outlive_its_lease_is_refused_at_the_start(engine, provider, clock):
    with pytest.raises(ValueError, match="lease"):
        make_worker(engine, provider.url, clock, send_lease=timedelta(seconds=9))
