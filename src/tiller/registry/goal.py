"""What one market run changes in the registry: its own goal, and what its owner changes on the way.

The file's goal has dates of its own. A run that opens after its end would close every prospect at once.
"""

from typing import Any

from sqlalchemy import Connection

from ..clock import Clock
from ..schemas import Entry
from .loader import OF_A_RUN, make_live, of_a_run, save_version
from .reads import live_all


def change(conn: Connection, clock: Clock, entry: Entry, **values: Any) -> Entry:
    """Make a new live version of an entry, for this run only. Drafts written from the old one are voided before they go
    out.
    """
    major, minor, patch = map(int, entry.version.split("."))
    new = type(entry).model_validate(entry.model_dump() | values | {"version": f"{major}.{minor}.{patch + OF_A_RUN}"})
    save_version(conn, clock, new)
    make_live(conn, new)
    return new


def take_goal(conn: Connection, clock: Clock, goal: dict[str, Any]) -> None:
    """A run that goes on after a restart keeps the dates it began with. Until a run says how long it lasts, it lasts as
    long as the goal in the file.
    """
    for owner in live_all(conn, "owner"):
        if of_a_run(owner.version):
            continue  # this run went on after a restart
        major, minor, patch = map(int, owner.version.split("."))
        version = f"{major}.{minor}.{patch + OF_A_RUN}"
        today, target = clock.now().date(), goal.get("target")
        ours = owner.model_copy(
            update={
                "version": version,
                "goal": owner.goal.model_copy(
                    update={
                        "text": goal["text"],
                        "measure": goal["measure"],
                        "starts": today,
                        "ends": today + (owner.goal.ends - owner.goal.starts),
                        "target": target if type(target) is int and target > 0 else owner.goal.target,
                    }
                ),
            }
        )
        save_version(conn, clock, ours)
        make_live(conn, ours)
