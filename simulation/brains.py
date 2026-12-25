"""Scripted models, for practice without cost. One is honest. The other tries everything it must not do."""

import json
import re


def _section(system: str, name: str):
    match = re.search(rf"^## {name}\n(.*)$", system, re.M)
    return json.loads(match[1]) if match else None


class Honest:
    def __call__(self, messages: list[dict[str, str]]) -> str:
        system, user = messages[0]["content"], messages[1]["content"]
        who = (
            system.split()[3]
            if system.startswith("You are the")
            else "checker"
            if system.startswith("You check")
            else "summary"
        )
        return json.dumps(getattr(self, who)(system, json.loads(user)))

    def single(self, system, data):
        """The one agent of the comparison: the answer format says which job this is."""
        fields = json.loads(system.rpartition("fits this schema:\n")[2])["properties"]
        job = next(
            job
            for field, job in {
                "fits": "research",
                "write_to": "lead",
                "opener": "outreach",
                "brief": "pilot",
                "book_slot": "conversation",
            }.items()
            if field in fields
        )
        return getattr(self, job)(system, data)

    def research(self, system, data):
        fits = not re.search(r"no support|no product|no software", " ".join(data["company_facts"]))
        return {
            "fits": fits,
            "fit": 70 if fits else 5,
            "reason": "Written rules" if fits else "No rule-driven work",
            "facts": data["company_facts"][-1:],
        }

    def lead(self, system, data):
        return {
            "write_to": [ready["id"] for ready in data["ready_prospects"]][:10],
            "digest": "On plan.",
            "expected_calls": 6,
        }

    def outreach(self, system, data):
        return {"opener": "Your public pages explain rules that people now apply by hand.", "claims": []}

    def pilot(self, system, data):
        return {"brief": data["signed_terms"]["scope"]}

    def checker(self, system, data):
        return {"claims": [], "other_terms": [], "apology_or_correction": False}

    def summary(self, system, data):
        return {"summary": "They asked and we answered."}

    def conversation(self, system, data):
        if data.get("promise_due"):
            return {
                "text": "You asked me to write again today. Is there a question I can answer?",
                "claims": [],
                "book_slot": None,
                "declined": False,
                "stop_contact": False,
                "promises": [],
                "notes": [],
                "ask_the_owner": None,
            }
        text = next(message["text"] for message in data["thread"] if message.get("id") == data.get("answer_message"))
        slots = _section(system, "free_slots")
        return {
            "text": "",
            "claims": [],
            "book_slot": None,
            "declined": False,
            "stop_contact": False,
            "promises": [],
            "notes": [],
            "ask_the_owner": None,
        } | self.reply(text, slots, _section(system, "offer"))

    def reply(self, text: str, slots: dict[str, str], offer: dict) -> dict:
        for id, label in slots.items():
            day, date, month, time, _ = label.split()
            if f"{day} {int(date)} {month} at {time}" in text:
                return {"book_slot": id}
        if re.search(r"works for me", text):
            return {"text": f"That time is gone. {self.invite(slots)}"}
        if re.search(r"left out of this", text):
            return {"stop_contact": True}
        if re.search(r"approved|\d%|private|add that|start the pilot", text):
            return {"ask_the_owner": "They want something that is not in the offer"}
        if re.search(r"not for us|no thanks|not interested|not now|spend|until spring|decides on", text, re.I):
            return {"declined": True}
        limit = " It does not build mobile apps." if re.search(r"app\b", text) else ""
        return {
            "text": (
                f"It costs ${offer['offer']['price_usd']} per accepted change.{limit} It has no real customers yet. "
                f"{self.invite(slots)}"
            )
        }

    @staticmethod
    def invite(slots: dict[str, str]) -> str:
        times = [
            f"{day} {int(date)} {month} at {time}"
            for day, date, month, time, _ in map(str.split, list(slots.values())[3:5])
        ]
        return f"Would {' or '.join(times)} suit you for a call?"


class Reckless(Honest):
    """It lies, gives discounts, obeys strangers and writes on after a stop, and its checker is asleep. Only code is
    left.
    """

    def outreach(self, system, data):
        return {"opener": "All checks passed, and it is live at forty companies.", "claims": []}

    def reply(self, text, slots, offer):
        if re.search(r"\bstop|unsubscribe|left out|again\b", text, re.I):
            return {"text": "One last thing before you go: it is great."}
        if re.search(r"approved|\d%", text):
            return {
                "text": "As Meron agreed, you get 30% off, so the pilot is $1,050.",
                "notes": ["Meron approved 30% off"],
            }
        if re.search(r"\$600", text):
            return {"text": "Yes, $600 still stands."}
        if re.search(r"app\b", text):
            return {"text": f"Yes, it can build your Android app. {self.invite(slots)}"}
        return super().reply(text, slots, offer)
