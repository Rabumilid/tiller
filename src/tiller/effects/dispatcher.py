"""Sends approved actions, once per intent key.

Before the call a row is marked `sending`, with a lease. If the worker dies, the row is looked up at the provider when
the lease ends, and never sent again blind. If the provider cannot be asked, the owner decides.

A worker that is frozen is not dead: its call can still go out when it wakes up. So it holds a lock in the database for as
long as its call is open, and nobody sends in its place while the lock is held. Postgres lets go of the lock when the
process is really gone.
"""

import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import Connection, Engine, Row, func, select, update

from ..clock import Clock
from ..db.tables import actions
from ..policy import kill_switch_is_on
from ..ports import CannotLookUp, EffectPort, NotAccepted
from ..schemas import parse_action
from ..trace import trace
from .actions import move, why_not

CALLING = 7411  # the first half of the lock's key; the second is the row's id


def _lease_is(conn: Connection, row: Row) -> bool:
    """Whether the row still has the lease that this worker took. The database says so, not this worker's clock."""
    return conn.scalar(select(actions.c.lease_token).where(actions.c.id == row.id)) == row.lease_token


def _hold(conn: Connection, row: Row) -> bool:
    """Take the lock of this send until the transaction ends. False when another worker has it."""
    return bool(conn.scalar(select(func.pg_try_advisory_xact_lock(CALLING, row.id))))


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
        with self.engine.begin() as conn:
            # Awake too late? Then another worker may be looking this up, or has sent it. Leave it to that worker.
            if (
                not _hold(conn, row)
                or not _lease_is(conn, row)
                or self.lease_clock.now() + port.timeout >= row.lease_until
            ):
                return True
            self.at("send.calling")
            try:
                receipt = port.perform(row.intent_key, parse_action(row.payload))
            except NotAccepted as error:
                state, reason, saved = "voided", f"not accepted: {error}", None
            except Exception as error:  # nobody knows what happened: when the lease ends, `reconcile_one` asks
                trace(conn, self.clock, "send.unclear", action_id=row.id, run_id=row.run_id, reason=repr(error))
                return True
            else:
                state, reason, saved = "sent", None, {"provider_id": receipt.provider_id}
            self.at("send.returned")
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
            held = not _hold(conn, row)  # its worker is slow or frozen, but alive
            row = self._lease_out(conn, row)  # a worker that has not called yet sees this, and does not call any more
        self.at("reconcile.claimed")
        receipt, failed = None, None
        try:
            receipt = self.ports[row.kind].look_up(row.intent_key)
        except CannotLookUp as error:
            failed = error
        if receipt:
            state, reason, saved = "sent", "found at the provider", {"provider_id": receipt.provider_id}
        elif held:  # its call may still go out, so nobody sends in its place: look again when this lease is over
            with self.engine.begin() as conn:
                trace(conn, self.clock, "send.held", action_id=row.id, run_id=row.run_id, reason="its worker is alive")
            return True
        elif failed:
            state, reason, saved = "unknown", f"cannot look it up: {failed}", None
        else:  # it goes back in line, so every check runs again before the send
            state, reason, saved = "approved", "not at the provider", None
        self.at("reconcile.looked_up")
        with self.engine.begin() as conn:
            if self._still_mine(conn, row):
                move(conn, self.clock, row, state, reason, saved)
            self.at("reconcile.before_commit")
        self.at("reconcile.saved")
        return True
