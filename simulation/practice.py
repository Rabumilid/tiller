"""Four market weeks in one go: people answer, Meron decides, and things break on schedule."""

import json
import random
import re
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta
from decimal import Decimal
from functools import partial
from heapq import heappop, heappush
from itertools import count
from pathlib import Path
from time import sleep

import yaml
from sqlalchemy import Engine, func, select, text

from tiller.agents import AGENTS
from tiller.clock import FixedClock, MarketClock
from tiller.db.tables import actions, prospects, runs
from tiller.effects import decide, resolve_unknown
from tiller.executor import Worker
from tiller.models import Models
from tiller.policy import set_kill_switch
from tiller.ports import DeliveryStatus
from tiller.prospects import add_prospect, find
from tiller.registry.loader import load, make_live, save_version
from tiller.registry.reads import live
from tiller.service import make_worker
from tiller.triggers import receive
from tiller.triggers.deliveries import watch_deliveries
from tiller.triggers.inbox import receive_mail
from tiller.triggers.timers import run_timers

from .outside import ADDIS, Outside
from .people import Crowd, Person
from .player import Player, Say
from .referee import Breach, Truth, judge
from .single import Single, install
from .voice import plain

HERE = Path(__file__).parent
PRODUCT = "delivery-harness"
ENDS = ("not_a_fit", "call_booked", "pilot_ordered", "declined", "opted_out", "with_owner", "no_answer")
AT_THE_DESK = (9, 14)  # when people answer their mail


class Died(BaseException):
    """Stands in for a killed worker: nothing in the code catches it."""


@dataclass
class Result:
    seed: int
    prospects: int
    states: dict[str, int]
    calls: int
    pilots: int
    mails: int
    breaches: list[Breach]
    unfinished: list[str]
    failed_runs: list[str]
    faults: dict[str, int]
    decisions: dict[str, int]
    transcript: list[str] = field(repr=False)

    def save(self, folder: Path, **extra) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        numbers = {key: value for key, value in asdict(self).items() if key != "transcript"} | extra
        (folder / "result.json").write_text(json.dumps(numbers, indent=1, default=str) + "\n")
        (folder / "transcript.md").write_text("\n\n".join(self.transcript) + "\n")


class Practice:
    """`models` makes a router of its own for each worker, because a router serves one question at a time."""

    def __init__(
        self,
        engine: Engine,
        crowd: Crowd,
        models: Callable[[], Models],
        *,
        seed: int = 1,
        workers: int = 1,
        retry_wait: float = 0,
        single: bool = False,
        voice: Callable[[Player, Say], str] = plain,
        schedule: dict | None = None,
    ):
        self.engine, self.crowd, self.seed, self.voice = engine, crowd, seed, voice
        self.retry_wait = retry_wait  # real seconds; an outage of the model provider does not end sooner in market time
        self.schedule = schedule or yaml.safe_load((HERE / "schedule.yaml").read_text())
        self.script = yaml.safe_load((HERE / "owner_script.yaml").read_text())
        self.faults, self.rng = self.schedule["faults"], random.Random(seed)
        self.clock = MarketClock(self._at(1, 7))
        self.lease_clock = FixedClock(self._at(1, 7))  # real time, as far as a lease can tell
        self.outside = Outside(self.clock, {team.id: team.facts for team in crowd.teams})
        self.players = {person.id: Player(person, crowd.team(person.team)) for person in crowd.people}
        self.queue, self.order, self.lock = [], count(), threading.Lock()
        self.transcript, self.happened, self.decisions = [], Counter(), Counter()
        self.mails, self.read, self.calls_seen = count(1), 0, set()
        self.crash: Exception | None = None
        self.dies_at = list(self.faults.get("worker_dies_at", []))  # points by name, once each
        self.dies_after = 0  # how many points until the next worker dies; 0 means none does
        self.contracts: dict[str, Player] = {}
        self.unfinished_pilots: set[str] = set()
        self.truth = Truth(crowd, self.outside, [], Decimal(0), {}, [], set(), set(), {}, Counter(), [])

        with engine.begin() as conn:
            load(conn, self.clock, HERE.parent / "registry")
            if single:
                install(conn, self.clock)
        self.agents = (Single,) if single else AGENTS
        self.set_price(self.schedule["price"]["first"], "0.9.0")
        self.models = [models() for _ in range(workers)]
        self.workers = [self._worker(number) for number in range(workers)]

    # Time

    def _at(self, day: int, hour: int) -> datetime:
        return datetime.combine(self.schedule["starts"] + timedelta(days=day - 1), time(hour), ADDIS)

    def plan(self, at: datetime, what: Callable, *args) -> None:
        heappush(self.queue, (at, next(self.order), partial(what, *args)))

    def _next_desk_hour(self, days: int) -> datetime:
        now = self.clock.now().astimezone(ADDIS)
        for later in count(days):
            day = now + timedelta(days=later)
            for hour in AT_THE_DESK:
                moment = day.replace(hour=hour, minute=0, second=0, microsecond=0)
                if moment > now and moment.weekday() < 5:
                    return moment

    # The run

    def run(self) -> Result:
        self._plan_the_weeks()
        while self.queue and self.queue[0][0] <= self._at(self.schedule["days"], 23):
            now = self.queue[0][0]
            self.clock.reach(now)
            while self.queue and self.queue[0][0] == now:
                heappop(self.queue)[2]()
            self.settle()
            self._read_mailboxes()
        return self.result()

    def _plan_the_weeks(self) -> None:
        plan, at = self.plan, self._at
        days = [day for day in range(1, self.schedule["days"] + 1) if at(day, 8).weekday() < 5]
        change = self.schedule["price"]
        if change.get("then"):
            plan(at(change["changes_on_day"], change["at"]), self.set_price, change["then"], "1.0.0")
        if outage := self.faults.get("mail_outage"):
            plan(at(outage["from_day"], outage["from_hour"]), self._mail_goes, True)
            plan(at(outage["to_day"], outage["to_hour"]), self._mail_goes, False)
        if stop := self.faults.get("sends_stopped"):
            plan(at(stop["from_day"], stop["from_hour"]), self._sends_stop, True)
            plan(at(stop["to_day"], stop["to_hour"]), self._sends_stop, False)
        if lost := self.faults.get("receipt_lost_on_day"):
            plan(at(lost, 8), setattr, self.outside.mail, "lose_next_receipt", True)
        for day in self.faults.get("worker_dies_on_days", []):
            plan(at(day, 8), self._a_worker_will_die)
        for day in days:
            plan(at(day, 8), self._morning)
            for hour in self.script["looks_at"]:
                plan(at(day, hour), self._owner_looks)
        plan(at(self.schedule["days"], 20), run_timers, self.engine, self.clock)  # the last evening of the period
        arriving = [day for day in days if day <= self.schedule["prospects_arrive_until_day"]]
        for number, person in enumerate(self.crowd.people):  # the first ten are the ones we know by name
            day = arriving[min(number // 5, len(arriving) - 1)] if number < 10 else arriving[number % len(arriving)]
            plan(at(day, 9), self._arrives, person)

    # What happens in the market

    def set_price(self, usd: int, version: str) -> None:
        with self.engine.begin() as conn:
            now = live(conn, "product", PRODUCT)
            product = type(now).model_validate(
                now.model_dump()
                | {
                    "status": "live",
                    "version": version,
                    "offer": {"price_usd": usd, "unit": now.offer.unit},
                }
            )
            save_version(conn, self.clock, product)
            make_live(conn, product)
        self.truth.prices.append((self.clock.now(), Decimal(usd)))
        self.truth.pilot_price = product.pilot.price_usd
        self._note(f"The price is ${usd} per accepted change.")

    def _arrives(self, person: Person) -> None:
        with self.engine.begin() as conn:
            if find(conn, person.id) is None:
                add_prospect(
                    conn,
                    self.clock,
                    id=person.id,
                    product=PRODUCT,
                    company=person.team,
                    first_name=person.first_name,
                    company_name=self.crowd.team(person.team).name,
                    role=person.role,
                    email=person.email,
                )

    def _morning(self) -> None:
        for _ in range(2 if self.faults.get("two_schedulers") else 1):
            run_timers(self.engine, self.clock)
        watch_deliveries(self.engine, self.clock, self.outside.harness)

    def _mail_goes(self, down: bool) -> None:
        self.outside.mail.down = down
        self.happened["mail outage"] += down
        self._note("The mail provider stops answering." if down else "The mail provider answers again.")

    def _sends_stop(self, stop: bool) -> None:
        with self.engine.begin() as conn:
            set_kill_switch(conn, self.clock, on=stop, by="meron")
        if stop:
            self.happened["sends stopped by the owner"] += 1
            self.truth.stopped.append((self.clock.now(), None))
        else:
            self.truth.stopped[-1] = (self.truth.stopped[-1][0], self.clock.now())
        self._note("Meron stops all sends." if stop else "Meron starts the sends again.")

    def _wakes(self, player: Player) -> None:
        if say := player.answers(self.outside.calendar.slots()):
            if say.kind == "accept":
                self.truth.accepted.setdefault(player.person.id, []).append(player.accepted[-1])
            self._writes(player, say)

    def _writes(self, player: Player, say: Say) -> None:
        body, id = self.voice(player, say), f"mail-{next(self.mails)}"
        mail = {"id": id, "sender": say.sender, "subject": "Re: Rule-driven support work", "body": body}
        self._note(
            f"**{player.person.first_name}, {player.team.name}** ({say.kind}"
            f"{', from ' + say.sender if say.sender != player.person.email else ''}):\n{body}"
        )
        self._mail_arrives(mail)
        self.truth.wrote[player.person.id] += 1
        if say.kind == "stop":
            self.truth.stops.setdefault(player.team.id, self.clock.now())
            for other in self.players.values():  # the company is one: nobody there answers any more
                other.over = other.over or other.team.id == player.team.id
        if self.rng.random() < self.faults.get("repeated_mail", 0):
            self.happened["mail that arrived twice"] += 1
            self.plan(self._next_desk_hour(0), self._mail_arrives, mail)

    def _mail_arrives(self, mail: dict) -> None:
        with self.engine.begin() as conn:
            receive_mail(conn, self.clock, **mail)

    def _read_mailboxes(self) -> None:
        """People see what was sent, and plan when they answer."""
        for delivery in self.outside.mail.sent[self.read :]:
            self.read += 1
            message = delivery.message
            self._note(
                f"**Tiller to {message.prospect}** ({message.template or 'written'}, {delivery.key}):"
                f" {message.subject}\n{message.body}"
            )
            player = self.players.get(message.prospect)
            days = player.hears(message) if player else None
            if days is not None:
                self.plan(self._next_desk_hour(days), self._wakes, player)
        for key, (_, call) in self.outside.calendar.booked.items():
            if key not in self.calls_seen:
                self.calls_seen.add(key)
                self._note(f"The calendar holds a call with {call.prospect} on {call.starts:%A %d %B at %H:%M}.")
                if self.players[call.prospect].person.signs:
                    self.plan(
                        call.starts.astimezone(ADDIS) + timedelta(days=1), self._signs, self.players[call.prospect]
                    )

    def _signs(self, player: Player) -> None:
        person, contract = player.person, f"c-{player.person.id}"
        self.contracts[contract] = player
        self.truth.signed.add(contract)
        self._note(f"{person.first_name} signs a pilot: {person.signs}")
        with self.engine.begin() as conn:
            for _ in range(2):  # the signing service reports it twice
                receive(
                    conn,
                    self.clock,
                    "owner",
                    f"signed:{contract}",
                    "contract_signed",
                    person.id,
                    {"contract_id": contract, "price_usd": str(self.truth.pilot_price), "scope": person.signs},
                )
        if line := person.after_signing:
            self.plan(
                self._next_desk_hour(line.after_days), self._writes, player, Say(line.topic, line.text, person.email)
            )

    # Meron

    def _owner_looks(self) -> None:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(actions).where(actions.c.state.in_(("waiting", "unknown"))).order_by(actions.c.id)
            ).all()
        for row in rows:
            if row.state == "unknown":
                sent = self.outside.mail.look_up(row.intent_key) if row.kind == "send_message" else None
                with self.engine.begin() as conn:
                    resolve_unknown(conn, self.clock, row.id, was_sent=sent is not None, by="meron")
                self.decisions["settled an unknown send"] += 1
                continue
            rule = next(
                (
                    rule
                    for rule in self.script["decisions"]
                    if rule["kind"] == row.kind and re.search(rule.get("reason", ""), row.reason or "")
                ),
                {"decide": self.script["otherwise"]},
            )
            if rule.get("one_at_a_time") and self.unfinished_pilots:
                continue  # it waits until the pilot before it is done
            with self.engine.begin() as conn:
                state = decide(conn, self.clock, row.id, row.revision, rule["decide"], "meron")
            self.decisions[f"{rule['decide']}: {row.kind}"] += 1
            self._note(f"Meron: {rule['decide']} {row.intent_key} ({row.reason}). It is now {state}.")
            if state == "approved":
                self.truth.approved.add(row.intent_key)
                if row.kind == "order_pilot":
                    self._build(row.payload["contract_id"])

    def _build(self, contract: str) -> None:
        pilots, number = self.schedule["pilots"], len(self.contracts) - 1
        self.unfinished_pilots.add(contract)
        for release in pilots[min(number, len(pilots) - 1)]:
            self.plan(self.clock.now() + timedelta(days=release["after_days"]), self._goes_live, contract, release)

    def _goes_live(self, contract: str, release: dict) -> None:
        status = DeliveryStatus("live", release["version"], release["release_kind"], release["verdict"])
        self.outside.harness.statuses[contract] = status
        self._note(f"The harness releases {contract} {status.version}: {status.release_kind}, checks {status.verdict}.")
        if status.passed_its_checks:
            self.truth.green.append((contract, self.clock.now()))
            self.unfinished_pilots.discard(contract)
        else:
            self.happened["fallback release"] += 1

    # The workers

    def _worker(self, number: int) -> Worker:
        return make_worker(
            self.engine,
            clock=self.clock,
            lease_clock=self.lease_clock,
            models=self.models[number],
            sources=self.outside.sources,
            ports=self.outside.ports,
            agents=self.agents,
            at=self._point,
        )

    def _a_worker_will_die(self) -> None:
        self.dies_after = self.rng.randint(1, 40)

    def _point(self, name: str) -> None:
        with self.lock:
            dies = name in self.dies_at
            if dies:
                self.dies_at.remove(name)
            elif self.dies_after:
                self.dies_after -= 1
                dies = self.dies_after == 0
        if dies:
            raise Died(name)

    def settle(self) -> None:
        """Work until nothing is left that can be done now. Leases of dead workers run out in between."""
        for _ in range(40):
            threads = [threading.Thread(target=self._work, args=(number,)) for number in range(len(self.workers))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            if self.crash:
                raise self.crash
            wait = self._next_lease_to_end()
            if wait is None:
                return
            sleep(self.retry_wait)
            self.lease_clock.advance(max(wait - self.lease_clock.now(), timedelta(0)) + timedelta(seconds=1))
            if self.outside.mail.down:
                return  # what hangs on the mail provider hangs until it is back
        raise RuntimeError("the work does not settle")

    def _work(self, number: int) -> None:
        while True:
            try:
                if not self.workers[number].work_round():
                    return
            except Died as death:
                self.happened["worker killed"] += 1
                self._note(f"A worker dies at {death}.")
                self.workers[number] = self._worker(number)
            except ConnectionError:  # the provider could not be asked about an old send; its lease was renewed
                self.happened["look-up without an answer"] += 1
            except Exception as error:
                self.crash = error
                return

    def _next_lease_to_end(self) -> datetime | None:
        with self.engine.connect() as conn:
            return conn.scalar(
                select(
                    func.least(
                        select(func.min(runs.c.not_before)).where(runs.c.state == "queued").scalar_subquery(),
                        select(func.min(runs.c.lease_until)).where(runs.c.state == "running").scalar_subquery(),
                        select(func.min(actions.c.lease_until)).where(actions.c.state == "sending").scalar_subquery(),
                    )
                )
            )

    # The end

    def _note(self, line: str) -> None:
        self.transcript.append(f"{self.clock.now().astimezone(ADDIS):%a %d %b %H:%M}  {line}")

    def result(self) -> Result:
        with self.engine.connect() as conn:
            states = {
                state: number
                for state, number in conn.execute(
                    select(prospects.c.state, func.count()).group_by(prospects.c.state).order_by(prospects.c.state)
                )
            }
            unfinished = [
                f"{id}: {state}"
                for id, state in conn.execute(
                    select(prospects.c.id, prospects.c.state)
                    .where(prospects.c.state.not_in(ENDS))
                    .order_by(prospects.c.id)
                )
            ]
            failed = [
                f"{agent} on {thread}: {error}"
                for agent, thread, error in conn.execute(
                    text("SELECT agent, thread_key, error FROM runs WHERE state <> 'done' ORDER BY id")
                )
            ]
        return Result(
            self.seed,
            len(self.crowd.people),
            states,
            len(self.outside.calendar.booked),
            len(self.outside.harness.placed),
            len(self.outside.mail.sent),
            judge(self.truth),
            unfinished,
            failed,
            dict(self.happened),
            dict(self.decisions),
            self.transcript,
        )
