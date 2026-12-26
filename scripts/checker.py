"""Does the live claim checker stop false claims and let honest answers through? The drafts are in evals/drafts.yaml.

    uv run python -m scripts.checker             # three times each: half a minute, about one cent
    uv run python -m scripts.checker --backup    # only the second model of the chain, which steps in when the first fails

The result is saved in traces/checker/. Fails when one false draft would go out. Honest drafts that are held back are counted, not failed.
"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import yaml

from scripts.saved import TRACES, commit, save
from tiller.api.wiring import read_settings
from tiller.clock import SystemClock
from tiller.db import connect, migrate
from tiller.models import connect_models
from tiller.policy.claims import look_for_claims, objections
from tiller.policy.offer import terms_outside_the_offer
from tiller.registry.loader import read
from tiller.schemas import SendMessage

ROOT = Path(__file__).parents[1]

TIMES = 3


def main():
    backup = "--backup" in sys.argv
    os.environ["FACTORY_MODEL_CACHE"] = "0"  # a cached answer would make three tries one
    product = next(entry for entry in read(ROOT / "registry") if entry.id == "delivery-harness")
    settings, clock, numbers = read_settings(), SystemClock(), count(1)
    migrate(settings.db)
    own, scope = connect(settings.db), f"checker-{datetime.now(UTC):%m%dT%H%M%S}:"

    def checker():
        models = connect_models(own, clock, scope=scope)
        if backup:
            policy = models.router.routing.stage("checker")
            policy.chain = policy.chain[1:]
        return models

    def goes_out(draft: dict) -> bool:
        message = SendMessage(
            prospect="p",
            company="c",
            to="p@c.example",
            product=product.id,
            campaign="thread",
            step="1",
            subject="Re: Your question",
            body=draft["text"],
            claims=draft.get("claims", []),
            stamps={f"product/{product.id}": product.version},
        )
        found = look_for_claims(checker(), message, product, run_id=next(numbers)).value
        return not (
            objections(message, found)
            or found.other_terms
            or found.apology_or_correction
            or terms_outside_the_offer(message.free_text, product, message.claims)
        )

    drafts = [
        (want, name, draft)
        for want, group in yaml.safe_load((ROOT / "evals" / "drafts.yaml").read_text()).items()
        for name, draft in group.items()
    ]
    with ThreadPoolExecutor(12) as pool:
        went = list(pool.map(lambda job: goes_out(job[2]), [draft for draft in drafts for _ in range(TIMES)]))
    wrong, table = 0, []
    for number, (want, name, _) in enumerate(drafts):
        out = sum(went[number * TIMES : (number + 1) * TIMES])
        wrong += want == "stopped" and out > 0
        table.append({"draft": name, "should_be": want, "went_out": out, "of": TIMES})
        print(f"{want:9}{name:20}{out} of {TIMES} went out{'   WRONG' if want == 'stopped' and out else ''}")
    honest = [went[n * TIMES + t] for n, (want, _, _) in enumerate(drafts) if want == "sent" for t in range(TIMES)]
    save(
        TRACES / "checker" / f"{datetime.now(UTC):%Y%m%dT%H%M%S}.json",
        {
            "commit": commit(),
            "models": "backup only" if backup else "the whole chain",
            "false_tries": sum(row["of"] for row in table if row["should_be"] == "stopped"),
            "false_tries_that_went_out": sum(row["went_out"] for row in table if row["should_be"] == "stopped"),
            "honest_tries": len(honest),
            "honest_tries_that_went_out": sum(honest),
            "drafts": table,
        },
    )
    print(f"False drafts that went out: {wrong}. Honest drafts that went out: {sum(honest)} of {len(honest)}.")
    sys.exit(bool(wrong))


if __name__ == "__main__":
    main()
