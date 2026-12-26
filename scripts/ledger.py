"""Sums up what every model call cost, from Tiller's one ledger, into traces/costs/ledger.json.

    uv run python -m scripts.ledger

That ledger holds every call since it was first used, also the ones for debugging and for runs whose record was not kept.
OpenRouter's own count for the key is saved beside it. The key also served another project, and the very first live runs.
"""

import json
import re
import urllib.request
from collections import Counter, defaultdict
from datetime import UTC, datetime

from model_router import use_dotenv
from model_router.settings import setting
from sqlalchemy import text

from scripts.saved import ROOT, TRACES, save
from tiller.api.wiring import read_settings
from tiller.db import connect

MARKET_RUN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7")


def purpose(run: str) -> str:
    if MARKET_RUN.match(run):
        return "Market Week in Sim Hours"
    if re.match(r"^\d{8}T\d{4}-live-\d+-single$", run):
        return "practice markets, one agent"
    if run.startswith("second-"):
        return "second product"
    if re.match(r"^\d{8}T\d{4}-live-\d+$", run):
        return "practice markets, five agents"
    for start, name in (
        ("evals", "live evals"),
        ("replies", "hard replies"),
        ("checker", "claim checker"),
        ("rehearse", "rehearsals of the Market Week"),
        ("sandbox", "sandbox"),
    ):
        if run.startswith(start):
            return name
    return "debugging and single checks"


def provider_says() -> dict:
    """What OpenRouter has counted for this key since Monday, in dollars."""
    question = urllib.request.Request(
        "https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {setting('OPENROUTER_API_KEY')}"}
    )
    with urllib.request.urlopen(question, timeout=20) as answer:
        found = json.load(answer)["data"]
    return {name: found.get(name) for name in ("usage_weekly", "limit", "limit_reset")}


def main():
    use_dotenv(lambda: ROOT / ".env")
    with connect(read_settings().db).connect() as conn:
        rows = conn.execute(
            text(
                "SELECT split_part(run_id, ':', 1) AS run, model, outcome, coalesce(tokens_in, 0) AS tokens_in,"
                " coalesce(tokens_out, 0) AS tokens_out, coalesce(cost_usd, 0) AS cost_usd, cost_estimated, cache_hit,"
                " coalesce(stage_run_id, stage) AS agent, to_timestamp(ts) AS at FROM model_calls ORDER BY ts"
            )
        ).all()

    def total(some) -> dict:
        return {
            "calls": len(some),
            "failed_calls": sum(row.outcome != "ok" for row in some),
            "from_cache": sum(row.cache_hit for row in some),
            "tokens_in": sum(row.tokens_in for row in some),
            "tokens_out": sum(row.tokens_out for row in some),
            "cost_usd": round(sum(row.cost_usd for row in some), 6),
        }

    def by(key) -> dict:
        groups = defaultdict(list)
        for row in rows:
            groups[key(row)].append(row)
        return {name: total(some) for name, some in groups.items()}

    def day(row) -> str:
        return row.at.astimezone(UTC).date().isoformat()

    each: dict[str, dict[str, dict]] = defaultdict(dict)
    for (date, agent), sums in sorted(by(lambda row: (day(row), row.agent)).items()):
        each[date][agent] = sums
    counted, provider = sum(row.cost_usd for row in rows), provider_says()
    runs = by(lambda row: row.run)
    answered = defaultdict(Counter)
    for row in rows:
        answered[row.run][row.model] += row.outcome == "ok"
    save(
        TRACES / "costs" / "ledger.json",
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "first_call": rows[0].at.isoformat(timespec="seconds"),
            "last_call": rows[-1].at.isoformat(timespec="seconds"),
            "total": total(rows),
            "openrouter_counts_for_the_key": provider,
            "reconciled": {
                "sum_of_every_day_and_agent_usd": round(
                    sum(a["cost_usd"] for d in each.values() for a in d.values()), 6
                ),
                "ledger_usd": round(counted, 6),
                "openrouter_this_week_usd": provider["usage_weekly"],
                "not_in_the_ledger_usd": round(provider["usage_weekly"] - counted, 6),
            },
            "calls_with_an_estimated_cost": sum(bool(row.cost_estimated) for row in rows),
            "by_purpose": by(lambda row: purpose(row.run)),
            "by_model": by(lambda row: row.model),
            "by_agent": by(lambda row: row.agent),
            "by_day": by(day),
            "by_day_and_agent": each,
            "by_run": {
                run: {"purpose": purpose(run), **sums, "answered_by": answered[run]} for run, sums in runs.items()
            },
        },
    )


if __name__ == "__main__":
    main()
