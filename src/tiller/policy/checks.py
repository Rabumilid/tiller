"""The code behind the enforced rules. The dispatcher runs every check, in this order, just before each send."""

from collections.abc import Callable
from typing import NamedTuple

from sqlalchemy import Connection, Row, select

from ..db.tables import approvals
from ..db.tables import registry_versions as versions
from ..schemas import Action, Tier
from .opt_outs import opted_out


class Stop(NamedTuple):
    state: str  # refused: never send this. voided: write it again.
    reason: str


def unchanged(conn: Connection, row: Row, action: Action) -> Stop | None:
    if action.content_hash != row.content_hash or action.intent_key != row.intent_key:
        return Stop("voided", "changed after it was proposed")


def not_opted_out(conn: Connection, row: Row, action: Action) -> Stop | None:
    if opted_out(conn, person=getattr(action, "to", None), company=action.company):
        return Stop("refused", "opted out")


def versions_are_live(conn: Connection, row: Row, action: Action) -> Stop | None:
    """The price, terms and rules the draft was written from are still the live ones."""
    for stamp, version in action.stamps.items():
        kind, id = stamp.split("/")
        body = conn.scalar(select(versions.c.body).where(
            versions.c.kind == kind, versions.c.id == id, versions.c.version == version, versions.c.live))
        if body is None or body.get("status", "live") != "live":
            return Stop("voided", f"stale: {stamp} {version} is not live")


def owner_approved(conn: Connection, row: Row, action: Action) -> Stop | None:
    """An approval covers one revision with one content. Nothing but the approvals table counts."""
    if row.tier in (Tier.ACT, Tier.ACT_AND_TELL):
        return None
    approved = conn.scalar(select(approvals.c.id).where(
        approvals.c.action_id == row.id, approvals.c.revision == row.revision,
        approvals.c.content_hash == action.content_hash, approvals.c.decision == "approved"))
    if approved is None:
        return Stop("voided", "no approval covers this draft")


CHECKS: dict[str, Callable[[Connection, Row, Action], Stop | None]] = {
    check.__name__: check for check in (unchanged, not_opted_out, versions_are_live, owner_approved)
}
CHECK_NAMES = {*CHECKS, "kill_switch"}  # the kill switch stops everything, so it is not asked per action
