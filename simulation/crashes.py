"""Real worker processes that are killed, with a mail provider outside them and a scripted agent.

The provider does not drop repeats. If Tiller calls it twice, it sends twice, so a repeat cannot hide.
"""

import json
import multiprocessing
import os
import signal
import threading
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

from sqlalchemy import text

from tiller.clock import FixedClock, SystemClock
from tiller.db import connect
from tiller.effects import propose
from tiller.executor import StepResult, Worker
from tiller.executor.records import ClaimCheck
from tiller.policy.claims import Findings, save_check
from tiller.policy.gate import Ruling
from tiller.ports import CannotLookUp, NotAccepted, Receipt
from tiller.schemas import SendMessage, Tier

T0 = datetime(2026, 12, 24, 6, 12, tzinfo=UTC)  # Thursday 09:12 in Addis Ababa
PAST_THE_LEASE = timedelta(minutes=6)
ROUTES = {"timer": "outreach", "action_voided": "outreach"}


# Every named point a worker passes on the way from an event to a saved receipt.
POINTS = [
    "start.before_commit",
    "start.saved",
    "run.claimed",
    "step.worked",
    "step.before_commit",
    "step.saved",
    "step.worked:2",
    "step.before_commit:2",
    "step.saved:2",  # this step proposes the message
    "step.worked:3",
    "step.before_commit:3",
    "step.saved:3",
    "send.before_claim_commit",
    "send.claimed",
    "send.checked",
    "send.calling",
    "send.returned",
    "send.before_receipt_commit",
    "send.saved",
]
RECOVERY = ["reconcile.claimed", "reconcile.looked_up", "reconcile.before_commit", "reconcile.saved"]


class Provider:
    """A mail provider reached over HTTP. It records every message that it accepts."""

    def __init__(self):
        self.sent = []  # (key, body, monotonic time the call arrived)
        self.can_look_up = True
        self.kill_on_accept = False
        self.delay = 0.0
        self.reject = False
        self.drop_reply = False
        self.lock = threading.Lock()
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the caller died

            def do_POST(self):
                arrived = monotonic()
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if provider.reject:
                    return self.reply(422, {"error": "no such mailbox"})
                with provider.lock:
                    provider.sent.append((message["key"], message["body"], arrived))
                    number = len(provider.sent)
                    kill = provider.kill_on_accept
                    provider.kill_on_accept = False
                if kill:
                    os.kill(message["pid"], signal.SIGKILL)
                    return
                if provider.drop_reply:
                    return self.connection.close()
                sleep(provider.delay)
                self.reply(200, {"id": f"msg-{number}"})

            def do_GET(self):
                if not provider.can_look_up:
                    return self.reply(501, {})
                key = unquote(self.path[1:])
                with provider.lock:
                    found = [i for i, sent in enumerate(provider.sent, 1) if sent[0] == key]
                self.reply(200, {"id": f"msg-{found[0]}"}) if found else self.reply(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def count(self, key):
        return sum(1 for sent in self.sent if sent[0] == key)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class HttpMail:
    """The adapter for that provider."""

    timeout = timedelta(seconds=5)

    def __init__(self, url):
        self.url = url

    def perform(self, intent_key, action):
        body = json.dumps({"key": intent_key, "body": action.body, "pid": os.getpid()}).encode()
        try:
            with urlopen(Request(self.url, data=body, method="POST"), timeout=5) as reply:
                return Receipt(provider_id=json.load(reply)["id"])
        except HTTPError as error:
            raise NotAccepted(str(error)) from error

    def look_up(self, intent_key):
        try:
            with urlopen(f"{self.url}/{quote(intent_key, safe='')}", timeout=5) as reply:
                return Receipt(provider_id=json.load(reply)["id"])
        except HTTPError as error:
            if error.code == 404:
                return None
            raise CannotLookUp(str(error)) from error
        except URLError as error:
            raise CannotLookUp(str(error)) from error


def message(prospect="lucia", step="1", version="1.0.0", **changes):
    fields = {
        "prospect": prospect,
        "product": "delivery-harness",
        "campaign": "week3",
        "step": step,
        "to": f"{prospect}@quayline.example",
        "company": "quayline",
        "subject": "Fare changes",
        "body": f"Hello, written fresh as {uuid.uuid4()}",  # a model never writes the same words twice
        "stamps": {"product/delivery-harness": version},
    }
    return SendMessage(**(fields | changes))


NOTHING_FOUND = Findings(claims=[], other_terms=[], apology_or_correction=False)


def propose_checked(conn, clock, draft, tier, **options):
    """Propose a draft that has passed the claim check, as every real one has."""
    save_check(conn, clock, draft, NOTHING_FOUND, None)
    return propose(conn, clock, draft, tier, **options)


class Outreach:
    """A scripted agent: it reads, then drafts one message, then notes that it is done."""

    def step(self, run, saved):
        if len(saved) == 0:
            return StepResult("read", {"seen": run.event["kind"]})
        if len(saved) == 1:
            draft = message(run.thread_key, version=run.event["payload"].get("version", "1.0.0"))
            return StepResult(
                "draft", {"wrote": True}, records=[ClaimCheck(draft, NOTHING_FOUND, None)], actions=[draft]
            )
        return StepResult("note", {}, done=True)


def release(conn, agent, action):
    return Ruling(Tier.ACT_AND_TELL, "test")


def ask_the_owner(conn, agent, action):
    return Ruling(Tier.WAIT, "test")


def make_worker(engine, provider_url, clock, gate=release, **options):
    options.setdefault("programs", {"outreach": Outreach()})
    return Worker(
        engine, clock=clock, routes=ROUTES, gate=gate, ports={"send_message": HttpMail(provider_url)}, **options
    )


# Workers as real processes. A fork server that has already loaded the code starts them quickly.
os.environ["PYTHONPATH"] = str(Path(__file__).parents[1])  # so that the fork server can load this file ahead of time
processes = multiprocessing.get_context("forkserver")
processes.set_forkserver_preload(["simulation.crashes", "psycopg", "sqlalchemy.dialects.postgresql.psycopg"])


def numbered(callback):
    """Name each visit to a point: "step.saved" is the first one, "step.saved:2" the second."""
    visits = Counter()

    def at(name):
        visits[name] += 1
        callback(name if visits[name] == 1 else f"{name}:{visits[name]}")

    return at


def _killed_at(point):
    return numbered(lambda name: name == point and os.kill(os.getpid(), signal.SIGKILL))


def _doomed(db_url, provider_url, now, point):
    make_worker(connect(db_url), provider_url, FixedClock(now), at=_killed_at(point)).work_until_idle()


def run_and_kill(db_url, provider_url, now, point):
    """Run a worker that is killed at `point`. Returns True when it was killed there, False when it never got there."""
    child = processes.Process(target=_doomed, args=(db_url, provider_url, now, point))
    child.start()
    child.join(20)
    assert child.exitcode in (0, -signal.SIGKILL), f"worker ended with {child.exitcode}"
    if killed := child.exitcode == -signal.SIGKILL:
        let_go(db_url)
    return killed


def _frozen_at(point):
    return numbered(lambda name: name == point and os.kill(os.getpid(), signal.SIGSTOP))


def _sleeper(db_url, provider_url, now, point):
    make_worker(connect(db_url), provider_url, FixedClock(now), at=_frozen_at(point)).work_until_idle()


def freeze(db_url, provider_url, now, point):
    """Start a worker that stops at `point` as a paused machine does: its memory and its connections stay. Wake it with
    `wake`. The worker's own clock stands still, which is the worst case: it cannot see that it is late.
    """
    child = processes.Process(target=_sleeper, args=(db_url, provider_url, now, point))
    child.start()
    until = monotonic() + 20
    while Path(f"/proc/{child.pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "T":
        assert child.is_alive() and monotonic() < until, "the worker never got there"
        sleep(0.01)
    return child


def wake(child):
    os.kill(child.pid, signal.SIGCONT)
    child.join(20)
    assert child.exitcode == 0, f"the woken worker ended with {child.exitcode}"


def let_go(db_url):
    """On a busy computer Postgres needs a moment to see that a worker is dead, and until then it keeps that worker's
    rows locked. A real worker skips them and looks again later. These tests look once, so they wait here.
    """
    engine, until = connect(db_url), monotonic() + 10
    try:
        with engine.connect() as conn:
            while conn.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
                )
            ):
                assert monotonic() < until, "a transaction of the killed worker is still open"
                conn.rollback()  # each look needs a fresh view of the activity
                sleep(0.01)
    finally:
        engine.dispose()


def cut_off(engine):
    """End every other connection to this database, as Postgres does when a machine has been silent for too long."""
    with engine.connect() as conn:
        conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database()"
                " AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
            )
        )


def _until_idle(db_url, provider_url, ready):
    ready.wait()
    make_worker(connect(db_url), provider_url, SystemClock()).work_until_idle()


def start_workers(count, db_url, provider_url):
    ready = processes.Barrier(count + 1)
    children = [processes.Process(target=_until_idle, args=(db_url, provider_url, ready)) for _ in range(count)]
    for child in children:
        child.start()
    ready.wait()
    return children
