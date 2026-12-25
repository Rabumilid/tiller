"""Order one pilot from the real harness, twice, and read how it ended. Nothing is built by a model, and nothing is
spent.

    uv run python -m scripts.check_harness ../Delivery-harness-w6

It starts the harness on a free port with a folder of its own, so the harness's own data is not touched. The pilot's
world does not exist, so the harness ships its minimal app without checks, and Tiller must not call that passed.
"""

import base64
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path

import httpx

from tiller.adapters.factory_v1 import Harness
from tiller.clock import SystemClock
from tiller.schemas import OrderPilot


def main(harness: Path) -> None:
    key = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with tempfile.TemporaryDirectory() as folder:
        env = {name: value for name, value in os.environ.items() if name in ("PATH", "HOME", "LANG", "TMPDIR")} | {
            "HARNESS_DOTENV": f"{folder}/none",
            "HARNESS_VAR_DIR": folder,
            "HARNESS_EVENTS": f"{folder}/events.jsonl",
            "HARNESS_NOTES_DIR": f"{folder}/notes",
            "HARNESS_CONVERSATIONS_DIR": f"{folder}/talks",
            "APP_BASE_PORT": str(port + 1),
            "OPERATOR_SIGNING_SECRET": key,
            "FACTORY_MODE": "0",
        }
        with open(f"{folder}/log", "w") as log:
            door = subprocess.Popen(
                ["uv", "run", "-q", "uvicorn", "harness.front_door:app", "--port", str(port)],
                cwd=harness,
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        try:
            check(f"http://127.0.0.1:{port}", key)
        except AssertionError:
            print(Path(f"{folder}/events.jsonl").read_text()[-3000:])
            raise
        finally:
            os.killpg(door.pid, 15)
            door.wait(10)
            for (app,) in sqlite3.connect(f"{folder}/harness.db").execute("SELECT pid FROM versions"):
                with suppress(ProcessLookupError):
                    os.kill(app, 15)  # the harness starts its apps apart from itself


def check(url: str, key: str) -> None:
    wait_for(lambda: httpx.get(f"{url}/healthz").status_code == 200)
    delivery = Harness(url, key, world={"mcp_url": "none"}, clock=SystemClock(), namespace="check")
    order = OrderPilot(
        prospect="priya",
        company="fernlight",
        contract_id="c-1",
        price_usd=1500,
        brief="A refund desk.",
        stamps={"product/delivery-harness": "0.2.0"},
    )
    assert delivery.look_up(order.intent_key) is None
    first = delivery.perform(order.intent_key, order)
    assert delivery.perform(order.intent_key, order) == first == delivery.look_up(order.intent_key)
    wait_for(lambda: delivery.status("c-1").state in ("live", "failed"))
    status = delivery.status("c-1")
    print(f"order {first.provider_id}: {status}\npassed its checks: {status.passed_its_checks}")
    assert status.state == "live" and not status.passed_its_checks


def wait_for(ready, seconds: float = 40) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            if ready():
                return
        except httpx.HTTPError:
            pass
        assert time.monotonic() < end, "the harness did not get there in time"
        time.sleep(0.3)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
