"""The record of every outgoing action, from the proposal to the receipt."""

from sqlalchemy import Connection, Row, select, update
from sqlalchemy.dialects.postgresql import insert

from ..clock import Clock
from ..db.tables import actions, approvals
from ..policy import require_owner
from ..policy.checks import CHECKS
from ..schemas import BY_CODE, Action, Tier, parse_action
from ..trace import trace
from ..triggers import receive
from .after import after_sending, whose

MAX_FREE_REVISIONS = 5


def propose(
    conn: Connection,
    clock: Clock,
    action: Action,
    tier: Tier,
    *,
    reason: str | None = None,
    run_id: int | None = None,
    thread_key: str | None = None,
) -> int:
    """Record an action, in the caller's transaction. Returns its id.

    One intent has one row. A second proposal changes nothing, unless the first was voided: a voided action never went
    out, so the new draft takes over its row as the next revision.
    """
    now = clock.now()
    draft = {
        "kind": action.kind,
        "payload": action.model_dump(mode="json"),
        "content_hash": action.content_hash,
        "stamps": action.stamps,
        "tier": tier,
        "state": "proposed",
        "reason": reason,
        "run_id": run_id,
        "thread_key": thread_key,
        "updated_at": now,
    }
    row = conn.execute(
        insert(actions)
        .values(intent_key=action.intent_key, created_at=now, **draft)
        .on_conflict_do_update(
            constraint="one_action_per_intent",
            where=actions.c.state == "voided",
            set_={**draft, "revision": actions.c.revision + 1},
        )
        .returning(actions)
    ).one_or_none()
    if row is None:
        return conn.scalar(select(actions.c.id).where(actions.c.intent_key == action.intent_key))

    if tier in (Tier.ACT, Tier.ACT_AND_TELL) and row.revision > MAX_FREE_REVISIONS:
        # A person should look at a draft of an agent. Of code's own notes the owner can decide nothing.
        tier, reason = Tier.NEVER if action.kind in BY_CODE else Tier.WAIT, f"cancelled {row.revision - 1} times"
        conn.execute(update(actions).values(tier=tier).where(actions.c.id == row.id))
    if tier is Tier.NEVER:
        move(conn, clock, row, "refused", reason or "never allowed")
    elif tier is Tier.WAIT:
        conn.execute(
            approvals.insert().values(
                action_id=row.id, revision=row.revision, content_hash=row.content_hash, stamps=row.stamps, asked_at=now
            )
        )
        move(conn, clock, row, "waiting", reason)
    else:
        move(conn, clock, row, "approved")
    return row.id


def move(
    conn: Connection, clock: Clock, row: Row, state: str, reason: str | None = None, receipt: dict | None = None
) -> None:
    """Change the state of a row the caller has locked, and leave a trace. The lease ends here."""
    conn.execute(
        update(actions)
        .where(actions.c.id == row.id)
        .values(state=state, reason=reason, receipt=receipt, lease_token=None, lease_until=None, updated_at=clock.now())
    )
    trace(conn, clock, f"action.{state}", action_id=row.id, run_id=row.run_id, reason=reason)
    if state in ("voided", "refused") and row.kind not in BY_CODE:  # its agent hears about it as an event
        receive(
            conn,
            clock,
            "tiller",
            f"{state}:{row.id}:{row.revision}",
            f"action_{state}",
            row.thread_key or row.intent_key,
            {"action_id": row.id, "intent_key": row.intent_key, "reason": reason, **whose(conn, row)},
        )
    if state == "sent":
        after_sending(conn, clock, row)


def _locked(conn: Connection, action_id: int, state: str) -> Row:
    row = conn.execute(select(actions).where(actions.c.id == action_id).with_for_update()).one()
    if row.state != state:
        raise ValueError(f"action {action_id} is {row.state}, not {state}")
    return row


def decide(
    conn: Connection, clock: Clock, action_id: int, revision: int, decision: str, by: str, note: str = ""
) -> str:
    """Record the owner's decision on one draft. Returns the state it led to: a yes to a stale draft voids it."""
    require_owner(conn, by)
    row = _locked(conn, action_id, "waiting")
    if row.revision != revision:
        raise ValueError(f"action {action_id} is at revision {row.revision}, not {revision}")
    conn.execute(
        update(approvals)
        .where(approvals.c.action_id == action_id, approvals.c.revision == revision)
        .values(decision=decision, decided_by=by, decided_at=clock.now())
    )
    if decision == "refused":
        state, reason = "refused", f"refused by {by}" + (f": {note[:400]}" if note else "")
    else:
        state, reason = why_not(conn, row) or ("approved", None)
    move(conn, clock, row, state, reason)
    return state


def why_not(conn: Connection, row: Row) -> tuple[str, str] | None:
    """The first check that stops this action, or None when it may go out now."""
    try:
        action = parse_action(row.payload)
    except ValueError:
        return "voided", "changed after it was proposed"
    return next((stop for check in CHECKS.values() if (stop := check(conn, row, action))), None)


def resolve_unknown(conn: Connection, clock: Clock, action_id: int, *, was_sent: bool, by: str) -> None:
    """The owner settles a send that the provider could not explain."""
    require_owner(conn, by)
    row = _locked(conn, action_id, "unknown")
    if was_sent:
        move(conn, clock, row, "sent", f"confirmed by {by}", receipt={"confirmed_by": by})
    else:
        move(conn, clock, row, "approved", f"not sent, says {by}")
