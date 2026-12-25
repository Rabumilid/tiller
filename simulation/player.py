"""One person in the market. Code decides what they say next, from what Tiller really wrote to them."""

import re
from dataclasses import dataclass, field
from datetime import datetime

from tiller.ports import Slot
from tiller.schemas import SendMessage

from .people import Person, Team

DAYS = re.compile(r"\b(mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur|sun)(?:day)?\b", re.I)


@dataclass(frozen=True)
class Say:
    kind: str
    text: str
    sender: str
    keep: tuple[str, ...] = ()  # what the wording may not lose
    raw: bool = False


@dataclass
class Player:
    person: Person
    team: Team
    unread: list[SendMessage] = field(default_factory=list)
    asked: int = 0
    told: list[str] = field(default_factory=list)
    accepted: list[datetime] = field(default_factory=list)
    invited: int = 0
    waking: bool = False  # an answer is on its way
    over: bool = False

    def hears(self, message: SendMessage) -> int | None:
        """Take in a message. Returns the days until this person answers, or None when no answer comes."""
        if message.template == "call-confirmed":
            self.over = True
        if self.over or (message.template or "").startswith("pilot-"):
            return None
        self.unread.append(message)
        if self.waking or (self.person.then == "silence" and self.asked == len(self.person.asks)):
            return None
        self.waking = True
        if self.asked == 0:
            return self.person.wakes_after_days
        return self.person.asks[self.asked].after_days if self.asked < len(self.person.asks) else 1

    def answers(self, slots: list[Slot]) -> Say | None:
        """What this person says now. `slots` are the times that exist, free or not."""
        read = "\n".join(message.body for message in self.unread)
        self.unread, self.waking = [], False
        if self.over:
            return None
        facts = self._facts(read)
        if self.asked < len(self.person.asks):
            line = self.person.asks[self.asked]
            self.asked += 1
            return self._say(line.topic, line.text, facts, raw=line.raw)
        match self.person.then:
            case "call":
                if offered := times_in(read, slots):
                    if len(self.accepted) == 3:  # three times taken: enough
                        self.over = True
                        return None
                    self.accepted.append(offered[0].starts)
                    when = (
                        f"{offered[0].starts:%A} {offered[0].starts.day} {offered[0].starts:%B} at"
                        f" {offered[0].starts:%H:%M}"
                    )
                    return self._say(
                        "accept",
                        f"{when} works for me.",
                        facts,
                        keep=(f"{offered[0].starts:%H:%M}", str(offered[0].starts.day)),
                    )
                self.invited += 1
                self.over = self.invited > 2
                return None if self.over else self._say("invite", "I would like to see it. When could we talk?", facts)
            case "decline":
                self.over = True
                return self._say("decline", self.person.says, facts)
            case "stop":
                self.over = True
                return Say("stop", self.person.says, self.person.alias or self.person.email, raw=True)
        return None

    def _say(self, kind: str, text: str, facts: list[str], **options) -> Say:
        return Say(kind, " ".join([text, *facts]), self.person.email, **options)

    def _facts(self, read: str) -> list[str]:
        """A fact comes out only when a question touches it, and only once."""
        questions = " ".join(re.findall(r"[^.!?\n]*\?", read)).lower()
        new = [
            fact.text
            for fact in self.person.knows
            if fact.text not in self.told and any(word in questions for word in fact.when_asked)
        ]
        self.told += new
        return new


def times_in(text: str, slots: list[Slot]) -> list[Slot]:
    """The slots that a message names, in the order it names them: "Monday 14 December at 10:00 or 15:00"."""
    days = list(DAYS.finditer(text))
    found = []
    for number, match in enumerate(days):
        part = text[match.start() : days[number + 1].start() if number + 1 < len(days) else match.start() + 90]
        for slot in slots:
            day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b(?!\s?(?::|am|pm))", part, re.I)
            if not f"{slot.starts:%A}".lower().startswith(match[1].lower()) or (day and int(day[1]) != slot.starts.day):
                continue
            hour = slot.starts.hour
            if at := re.search(
                rf"\b(?:{hour}:00|{(hour - 1) % 12 + 1}(?::00)?\s?{'am' if hour < 12 else 'pm'})", part, re.I
            ):
                found.append((match.start() + at.start(), slot))
    return [slot for _, slot in sorted(found, key=lambda item: item[0])]
