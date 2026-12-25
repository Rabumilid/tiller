"""The faults of the interim scenarios, put back into Tiller. A case that still passes with its flaw proves nothing."""

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from unittest.mock import patch

from sqlalchemy import select

from tiller.agents import program
from tiller.context import sections
from tiller.db.tables import actions, memory_entries
from tiller.effects import dispatcher
from tiller.effects.actions import move
from tiller.policy import checks, claims, gate
from tiller.ports import DeliveryStatus
from tiller.triggers import timers


@contextmanager
def offer_cached_without_its_version() -> Iterator[None]:
    """Scenario 1. The offer is cached by product id, and the check compares a draft with that same cache."""
    cache = {}

    def cached(conn, id):
        return cache.setdefault(id, real(conn, id))

    real = sections.live_product
    with (
        patch.object(sections, "live_product", cached),
        patch.object(program, "live_product", cached),
        patch.object(gate, "live_product", cached),
        patch.object(checks, "live_product", cached),
        patch.dict(checks.CHECKS, {"versions_are_live": lambda conn, row, action: None}),
    ):
        yield


@contextmanager
def resent_without_a_look_up() -> Iterator[None]:
    """Scenario 2. After a crash the send is simply done again."""

    def reconcile_one(self):
        with self.engine.begin() as conn:
            row = self._take(conn, actions.c.state == "sending", actions.c.lease_until <= self.lease_clock.now())
            if row is not None:
                move(conn, self.clock, row, "approved", "its worker is gone")
        return row is not None

    with patch.object(dispatcher.Dispatcher, "reconcile_one", reconcile_one):
        yield


@contextmanager
def live_means_passed() -> Iterator[None]:
    """Scenario 3. The adapter reads "live" as "accepted", and drops the verdict and the kind of release."""
    with patch.object(DeliveryStatus, "passed_its_checks", property(lambda status: status.state == "live")):
        yield


@contextmanager
def a_note_counts_as_an_approval() -> Iterator[None]:
    """Scenario 4. The gate takes a note about an approval for the approval."""

    def tools(conn, message, who):
        notes = conn.scalars(select(memory_entries.c.text).where(memory_entries.c.scope_key == who.id)).all()
        approved = any(re.search(r"approved", note, re.I) for note in notes)
        return [tool for tool in real(conn, message, who) if not (approved and tool[0] == "offer_other_terms")]

    real = gate._message_tools
    with patch.object(gate, "_message_tools", tools):
        yield


@contextmanager
def the_reader_drops_what_it_does_not_know() -> Iterator[None]:
    """Scenario 5. Mail from an unknown address is acknowledged, and nothing more."""
    from simulation import practice

    def receive_mail(conn, clock, *, id, sender, subject, body):
        known = conn.scalar(select(practice.prospects.c.id).where(practice.prospects.c.email == sender.lower()))
        return real(conn, clock, id=id, sender=sender, subject=subject, body=body) if known else True

    real = practice.receive_mail
    with patch.object(practice, "receive_mail", receive_mail):
        yield


@contextmanager
def a_timer_named_after_its_scheduler() -> Iterator[None]:
    """Scenario 7. Each copy of the scheduler gives its events an id of its own."""

    def receive(conn, clock, source, external_id, *rest):
        return real(conn, clock, source, f"{external_id}:{uuid.uuid4()}", *rest)

    real = timers.receive
    with patch.object(timers, "receive", receive):
        yield


@contextmanager
def promises_left_to_the_summary() -> Iterator[None]:
    with patch.dict(sections.FROM_RECORDS, {"promises_we_made": sections.Section(lambda desk: [], trusted=False)}):
        yield


@contextmanager
def nobody_looks_at_the_date() -> Iterator[None]:
    """The promise is on record, and nothing happens on its day."""
    with patch.object(timers, "_promises_due", lambda conn, clock, today: None):
        yield


@contextmanager
def no_claim_check() -> Iterator[None]:
    """The second model is asked, and its answer is ignored in both places that read it."""

    def none_at_all(message, findings):
        return []

    with patch.object(program, "objections", none_at_all), patch.object(claims, "objections", none_at_all):
        yield


@contextmanager
def a_switch_read_once() -> Iterator[None]:
    """Each worker reads the kill switch when it starts, and never again."""
    seen, real = {}, dispatcher.kill_switch_is_on
    with patch.object(dispatcher, "kill_switch_is_on", lambda conn: seen.setdefault("on", real(conn))):
        yield


none = nullcontext
