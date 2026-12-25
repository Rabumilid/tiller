"""Sends approved actions, once per intent key.

Before the call a row is marked `sending`, with a lease. If the worker dies, the row is looked up at the provider when
the lease ends, and never sent again blind. If the provider cannot be asked, the owner decides.
"""

import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import Engine, Row, select, update

from ..clock import Clock
from ..db.tables import actions
from ..policy import kill_switch_is_on
from ..ports import CannotLookUp, EffectPort, NotAccepted
from ..schemas import parse_action
from ..trace import trace
from .actions import move, why_not


class Dispatcher:
    def __init__(
        self,
        engine: Engine,
        *,
        clock: Clock,
        ports: dict[str, EffectPort],
        lease: timedelta,
        at: Callable[[str], None],
        lease_clock: Clock | None = None,
    ):
        if any(port.timeout * 2 > lease for port in ports.values()):
            raise ValueError("a send must end well inside its lease")
        self.engine, self.clock, self.ports, self.lease, self.at = engine, clock, ports, lease, at
        self.lease_clock = lease_clock or clock

    def _take(self, conn, *conditions) -> Row | None:
        """Lock one row that no other worker holds, among the kinds this worker can send."""
        return conn.execute(
            select(actions)
            .where(actions.c.kind.in_(self.ports), *conditions)
            .order_by(actions.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).one_or_none()

    def _lease_out(self, conn, row: Row) -> Row:
        return conn.execute(
            update(actions)
            .where(actions.c.id == row.id)
            .values(
                state="sending",
                lease_token=uuid.uuid4(),
                lease_until=self.lease_clock.now() + self.lease,
                updated_at=self.clock.now(),
            )
            .returning(actions)
        ).one()

    def _still_mine(self, conn, row: Row) -> bool:
        return (
            conn.scalar(
                select(actions.c.id)
                .where(actions.c.id == row.id, actions.c.lease_token == row.lease_token)
                .with_for_update()
            )
            is not None
        )

    def dispatch_one(self) -> bool:
        """Send one approved action. Returns False when there was nothing it could do."""
        with self.engine.begin() as conn:
            if kill_switch_is_on(conn):
                return False
            row = self._take(conn, actions.c.state == "approved")
            if row is None:
                return False
            if stop := why_not(conn, row):
                move(conn, self.clock, row, *stop)
                return True
            row = self._lease_out(conn, row)
            self.at("send.before_claim_commit")
        self.at("send.claimed")

        with self.engine.begin() as conn:
            if not self._still_mine(conn, row):
                return True
            if kill_switch_is_on(conn):
                move(conn, self.clock, row, "approved", "kill switch")  # not called yet, so it can wait
                return False
        self.at("send.checked")

        port = self.ports[row.kind]
        # Awake too late? Then another worker may look this up while our call is on its way. Leave it to that worker.
        if self.lease_clock.now() + port.timeout >= row.lease_until:
            return True
        try:
            receipt = port.perform(row.intent_key, parse_action(row.payload))
        except NotAccepted as error:
            state, reason, saved = "voided", f"not accepted: {error}", None
        except Exception as error:  # nobody knows what happened: when the lease ends, `reconcile_one` asks the provider
            with self.engine.begin() as conn:
                trace(conn, self.clock, "send.unclear", action_id=row.id, run_id=row.run_id, reason=repr(error))
            return True
        else:
            state, reason, saved = "sent", None, {"provider_id": receipt.provider_id}
        self.at("send.returned")

        with self.engine.begin() as conn:
            if self._still_mine(conn, row):
                move(conn, self.clock, row, state, reason, saved)
            self.at("send.before_receipt_commit")
        self.at("send.saved")
        return True

    def reconcile_one(self) -> bool:
        """Settle one send whose worker is gone. Returns False when there was none."""
        with self.engine.begin() as conn:
            row = self._take(conn, actions.c.state == "sending", actions.c.lease_until <= self.lease_clock.now())
            if row is None:
                return False
            row = self._lease_out(conn, row)
        self.at("reconcile.claimed")
        try:
            receipt = self.ports[row.kind].look_up(row.intent_key)
        except CannotLookUp as error:
            state, reason, saved = "unknown", f"cannot look it up: {error}", None
        else:
            if receipt:
                state, reason, saved = "sent", "found at the provider", {"provider_id": receipt.provider_id}
            else:  # it goes back in line, so every check runs again before the send
                state, reason, saved = "approved", "not at the provider", None
        self.at("reconcile.looked_up")
        with self.engine.begin() as conn:
            if self._still_mine(conn, row):
                move(conn, self.clock, row, state, reason, saved)
            self.at("reconcile.before_commit")
        self.at("reconcile.saved")
        return True
