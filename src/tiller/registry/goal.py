"""The goal of one market run, in place of the one in the owner's file.

The file's goal has dates of its own. A run that opens after its end would close every prospect at once.
"""

from typing import Any

from sqlalchemy import Connection, select

from ..clock import Clock
from ..db.tables import registry_versions as versions
from ..registry_reads import live_all
from .loader import make_live, save_version

OF_A_RUN = 1000  # added to the patch number, so that a run's goal never takes the version of an owner's file


def take_goal(conn: Connection, clock: Clock, goal: dict[str, Any]) -> None:
    """A run that goes on after a restart keeps the dates it began with. Until a run says how long it lasts, it lasts as long as
    the goal in the file."""
    for owner in live_all(conn, "owner"):
        major, minor, patch = map(int, owner.version.split("."))
        version = f"{major}.{minor}.{patch % OF_A_RUN + OF_A_RUN}"
        today, target = clock.now().date(), goal.get("target")
        ours = owner.model_copy(update={"version": version, "goal": owner.goal.model_copy(update={
            "text": goal["text"], "measure": goal["measure"], "starts": today,
            "ends": today + (owner.goal.ends - owner.goal.starts),
            "target": target if type(target) is int and target > 0 else owner.goal.target})})
        if conn.scalar(select(versions.c.id).where(
                versions.c.kind == "owner", versions.c.id == owner.id, versions.c.version == version)) is None:
            save_version(conn, clock, ours)
        make_live(conn, ours)
