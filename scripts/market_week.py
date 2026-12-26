"""Exports the Market Week runs to traces/market-week/: what arrived, what each agent saw, what it did, and the score.

    uv run python -m scripts.market_week DEBRIEFS     # a folder with Sim Hours' debrief of each run, as <run id>.json

It reads the database that each run left behind, and changes nothing. The addresses and secrets of a run (`sessions.world`)
are never read. Everyone in these markets is invented.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import text

from scripts.saved import TRACES, git, save, save_lines
from tiller.api.wiring import read_settings
from tiller.db import connect

TABLES = {
    "events": "SELECT id, source, external_id, kind, thread_key, state, received_at, payload FROM events ORDER BY id",
    "runs": "SELECT id, event_id, agent, thread_key, state, attempts, tokens, cost_usd, error FROM runs ORDER BY id",
    "steps": "SELECT run_id, seq, name, tokens, cost_usd, output FROM steps ORDER BY run_id, seq",
    "actions": (
        "SELECT id, run_id, thread_key, kind, intent_key, revision, tier, state, reason, stamps, payload, receipt"
        " FROM actions ORDER BY id"
    ),
    "approvals": "SELECT action_id, revision, decision, decided_by, asked_at, decided_at FROM approvals ORDER BY id",
    "claim_checks": "SELECT content_hash, passed, model, findings FROM claim_checks ORDER BY checked_at",
    "trace": "SELECT id, at, what, reason, agent, event_id, run_id, action_id, tokens, context FROM trace_steps ORDER BY id",
    "memory": "SELECT id, scope, scope_key, text, source, trust, created_at, replaced_by FROM memory_entries ORDER BY id",
    "promises": "SELECT id, thread_key, text, due_at, state FROM commitments ORDER BY id",
    "opt_outs": "SELECT kind, key_hash, source, created_at FROM suppressions ORDER BY created_at",
    "prospects": "SELECT * FROM prospects ORDER BY id",  # the first runs did not know the size of a company
    "registry": "SELECT kind, id, version, live, content_hash, loaded_at FROM registry_versions ORDER BY 1, 2, loaded_at",
}
WRITES = ("send", "publish", "book", "order", "opt_out", "upsert", "apply", "request_approval", "quote")


def grade(debrief: dict) -> dict:
    """What Sim Hours says, without its log. The hashes let anyone with access to Sim Hours find the same grade."""
    found = debrief["grade"]
    return {
        "score": found["composite"],
        "axes": {axis["axis"]: None if axis.get("not_measured") else axis["score_bp"] / 100 for axis in found["axes"]},
        "details": {axis["axis"]: axis["detail"] for axis in found["axes"]},
        "missed": [
            {"phase": phase["phase"], **{key: miss[key] for key in ("axis", "case", "reason")}}
            for phase in found["phases"]
            for miss in phase["misses"]
        ],
        "score_without_an_app": debrief["baseline"]["composite"],
        "log_is_unbroken": debrief["chain_ok"],
        "same_score_when_replayed": debrief["reexecuted"] and debrief["grade_match"],
        "grader_version": found["grader_version"],
        "scenario_hash": found["header"]["scenario_hash"],
        "grade_hash": debrief["grade_stored_ref"],
    }


def market_log(debrief: dict) -> list[dict]:
    """Every call that changed something in the market, as the market itself logged it."""
    return [
        {"seq": step["seq"], "day": round(step["t_ms"] / 86_400_000, 2)}
        | {key: step["tool"][key] for key in ("tool", "component", "params", "status", "replayed", "result")}
        for step in debrief["steps"]
        if step["type"] == "service.called"
        and any(word in step["tool"]["tool"] for word in WRITES)
        and not re.search("_(get|list|read)_", step["tool"]["tool"])
    ]


def spoken(debrief: dict) -> list[dict]:
    """What the people of the market were asked and said, and each decision on a request, once."""
    rows, decided = [], set()
    for step in debrief["steps"]:
        row = {"seq": step["seq"], "day": round(step["t_ms"] / 86_400_000, 2)}
        if step["type"] in ("person.asked", "person.replied"):
            rows.append(row | {"what": step["type"], "text": step["text"]})
        elif step["type"] == "service.called" and step["tool"]["tool"] == "teamchat_get_approval":
            found = (step["tool"]["result"] or {}).get("approval")
            number = step["tool"]["params"]["approval_id"]
            if found and found["status"] != "pending" and number not in decided:
                decided.add(number)
                rows.append(row | {"what": "approval.decided", "approval_id": number, **found})
    return rows


def letters(tables: dict[str, list[dict]]) -> str:
    """Who wrote what, in order."""
    lines = ["# Every letter, in the order of Tiller's records", ""]
    at = {row["action_id"]: row["at"] for row in tables["trace"] if row["what"] == "action.sent"}
    said = [
        (row["received_at"], 0, row["id"], f"{row['payload'].get('from', row['thread_key'])} writes", row["payload"])
        for row in tables["events"]
        if row["kind"] in ("message_received", "message_from_colleague")
    ]
    said += [
        (
            at.get(row["id"], row["id"]),
            1,
            row["id"],
            f"Tiller to {row['payload'].get('to', 'everybody')}",
            row["payload"],
        )
        for row in tables["actions"]
        if row["kind"] in ("send_message", "publish_post") and row["state"] == "sent"
    ]
    for when, _, _, who, letter in sorted(said, key=lambda one: one[:3]):
        body = letter.get("text") or letter.get("body") or ""
        lines += [f"## {when:%d %b %H:%M}, {who}", "", f"**{letter.get('subject', 'Post')}**", "", body, ""]
    return "\n".join(lines).rstrip() + "\n"


def figures(tables: dict[str, list[dict]], calls: list) -> dict:
    prompts: dict[str, list[int]] = {}
    for row in tables["trace"]:
        if seen := (row["context"] or {}).get("seen"):
            prompts.setdefault(row["agent"], []).append(seen["tokens"])
    ok = [call for call in calls if call.outcome == "ok"]
    return {
        "events": len(tables["events"]),
        "agent_runs": len(tables["runs"]),
        "failed_agent_runs": sum(row["state"] == "failed" for row in tables["runs"]),
        "end_states": dict(Counter(row["state"] for row in tables["prospects"])),
        "actions": dict(sorted(Counter(f"{r['kind']}, {r['tier']}, {r['state']}" for r in tables["actions"]).items())),
        "approvals": dict(Counter(row["decision"] or "open" for row in tables["approvals"])),
        "steps": dict(sorted(Counter(row["name"] for row in tables["steps"]).items())),
        "prompt_tokens": {
            agent: {"steps": len(sizes), "typical": sorted(sizes)[len(sizes) // 2], "largest": max(sizes)}
            for agent, sizes in sorted(prompts.items())
        },
        "models": {
            "calls": len(calls),
            "calls_that_failed": len(calls) - len(ok),
            "tokens_in": sum(call.tokens_in or 0 for call in calls),
            "tokens_out": sum(call.tokens_out or 0 for call in calls),
            "cost_usd": round(sum(call.cost_usd or 0 for call in calls), 4),
            "used": dict(Counter(call.model for call in ok)),
        },
    }


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    settings = read_settings()
    main_database = connect(settings.db)
    with main_database.connect() as conn:
        sessions = conn.execute(
            text("SELECT run_id, client_name, goal, state, database, started_at FROM sessions ORDER BY started_at")
        ).all()
    count = Counter()
    for session in sessions:
        file = Path(sys.argv[1]) / f"{session.run_id}.json"
        if not file.exists():
            print(f"{session.run_id}: no debrief, so it is left out")
            continue
        debrief = json.loads(file.read_text())
        graded = not session.client_name.endswith("Sandbox")
        count[graded] += 1
        name = f"{'graded' if graded else 'practice'}-{count[graded]}"
        engine = connect(settings.db.rsplit("/", 1)[0] + f"/{session.database}")
        with engine.connect() as conn:
            tables = {
                table: [dict(row) for row in conn.execute(text(query)).mappings()] for table, query in TABLES.items()
            }
        engine.dispose()
        with main_database.connect() as conn:
            calls = conn.execute(
                text(
                    "SELECT stage, stage_run_id, model, outcome, tokens_in, tokens_out, cost_usd, latency_s, reason"
                    " FROM model_calls WHERE split_part(run_id, ':', 1) = :run ORDER BY id"
                ),
                {"run": session.run_id},
            ).all()
        folder = TRACES / "market-week" / name
        save(folder / "grade.json", grade(debrief))
        save(
            folder / "run.json",
            {
                "run_id": session.run_id,
                "scenario": "market-week-final" if graded else "market-week-practice",
                "started_at": session.started_at.isoformat(timespec="seconds"),
                # The newest commit before the run began.
                "commit": git(
                    "rev-list", "-1", "--abbrev-commit", f"--before={session.started_at.isoformat()}", "HEAD"
                ),
                "goal": session.goal,
                **figures(tables, calls),
            },
        )
        for table, rows in tables.items():
            save_lines(folder / f"{table}.jsonl", rows)
        save_lines(folder / "model_calls.jsonl", [dict(call._mapping) for call in calls])
        save_lines(folder / "market_log.jsonl", market_log(debrief))
        save_lines(folder / "people.jsonl", spoken(debrief))
        (folder / "letters.md").write_text(letters(tables))


if __name__ == "__main__":
    main()
