import re
from datetime import datetime
from typing import Annotated

from pydantic import Field

from ..executor.records import Hold, Move, Note, OptOut
from ..schemas import KEEPS_A_PROMISE, BookCall, Id, Promise, SendMessage, Strict, Text
from .program import AgentProgram, Plan, Rejected

_WE_WILL_BE_SILENT = re.compile(
    r"\b(?:will not|won['’]t|will never|not going to|will stop|will no longer)\b[^.!?\n]{0,25}"
    r"\b(?:writ(?:e|ing)|contact(?:ing)?|e-?mail(?:ing)?|messag(?:e|ing))\b",
    re.I,
)
_IF_THEY_SAY_SO = re.compile(
    r"\bif you\b|\bif I hear\b|\bsay so\b|\btell (?:me|us)\b|\blet (?:me|us) know\b"
    r"|\b(?:before|until|till)\b(?! you\b)",
    re.I,
)  # "not before the 14th" is a date, not silence
_WE_WILL_DO_IT = re.compile(
    r"\b(?:I|we)(?:['’]ll| will)(?! (?:not|never)\b)(?: \w+)? (?:send|share|get back|come back|be back|find"
    r" out|check|ask|confirm|write"
    r"|follow up|let you know|remind|reach out|prepare|put together|look into|be in touch)\b",
    re.I,
)
_IT_DEPENDS_ON_THEM = re.compile(
    r"\b(?:if|once|when|whenever|unless|as soon as|tell (?:me|us)|let (?:me|us) know|pick|which)\b", re.I
)


def promises_silence(text: str) -> bool:
    """True for "we will not write again", and not for "tell me to stop, and we will not write again"."""
    return any(
        _WE_WILL_BE_SILENT.search(sentence) and not _IF_THEY_SAY_SO.search(sentence) for sentence in _sentences(text)
    )


def says_we_will(text: str) -> str | None:
    """The first sentence that promises we do something later, such as "I will find out", and not "tell me, and I will
    check".
    """
    return next(
        (
            sentence
            for sentence in _sentences(text)
            if _WE_WILL_DO_IT.search(sentence) and not _IT_DEPENDS_ON_THEM.search(sentence)
        ),
        None,
    )


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+|\n+", text.strip())


class Reply(Strict):
    text: str = Field(
        max_length=1800,
        description=(
            "The reply. Empty when they accept a slot, decline, ask us to stop, or when the owner must take over"
        ),
    )
    claims: list[Id] = Field(description="The ids of the approved claims that the reply uses")
    book_slot: Id | None = Field(description="The id of a free slot, only when they clearly accepted that time")
    declined: bool = Field(description="They are not interested, or say that somebody else decides")
    stop_contact: bool = Field(
        description=(
            "They ask that they, a colleague or their company get no more mail, in any words. "
            "Asking it only for others counts too: one stop covers the whole company. A plain no to the "
            "offer, such as 'not for us', is declined and not a stop"
        )
    )
    promises: list[Promise] = Field(
        max_length=3,
        description="Each thing the reply says we will do later, with its date. You are woken on that day to keep it",
    )
    notes: list[Annotated[Text, Field(max_length=300)]] = Field(
        max_length=5, description="New facts they gave about their needs"
    )
    ask_the_owner: str | None = Field(description="Why a person must take over. Null when the reply answers them")


class Conversation(AgentProgram):
    """Owns a thread from the first reply on: questions, objections, the booking and its confirmation."""

    id, answer = "conversation", Reply

    def by_code(self, run):
        who = self.prospect(run)
        if who.state in ("opted_out", "with_owner"):
            return Plan()  # nobody writes to the first, and a person has the second
        if run.event["kind"] == "call_booked":
            starts = datetime.fromisoformat(run.event["payload"]["starts"])
            return Plan(
                [
                    self.from_template(
                        who,
                        "call-confirmed",
                        campaign="call",
                        step="confirmed",
                        values={"call_time": f"{starts:%A %d %B, %H:%M} (UTC{starts:%z})"},
                    )
                ]
            )
        return None

    def plan(self, run, answer, stamps):
        who = self.prospect(run)
        if run.event["kind"] == "promise_due":
            return self._keep(run, who, answer, stamps)
        records = self._notes(who, run, answer)
        if answer.stop_contact:
            return Plan(records=[*records, OptOut(who.email, source=f"event:{run.event['id']}")])
        if promises_silence(answer.text):  # words alone stop nothing
            raise Rejected(
                "the text promises that we will not write again. If they asked for that, set stop_contact to true. "
                "If they did not, leave that promise out.",
                otherwise=Plan(records=[*records, OptOut(who.email, source=f"event:{run.event['id']}")]),
            )
        if run.event["kind"] == "message_from_colleague":  # we do not know this address, so nothing goes out to it
            return Plan(records=[*records, Hold(who.company, "somebody at the company wrote from another address")])
        if answer.ask_the_owner and answer.text.strip():
            raise Rejected(
                "there is a reply and also a question for the owner. If the reply answers them, set ask_the_owner to "
                "null. If it does not, leave the text empty.",
                otherwise=Plan(
                    [self._reply(run, who, answer, stamps)],
                    [*records, Move(who.id, "with_owner", answer.ask_the_owner)],
                ),
            )
        if answer.ask_the_owner:
            return Plan(records=[*records, Move(who.id, "with_owner", answer.ask_the_owner)])
        if answer.book_slot and who.state == "call_booked":
            return Plan(records=[*records, Move(who.id, "with_owner", "they want to change the booked call")])
        if answer.book_slot:
            return Plan([self._call(who, answer.book_slot, stamps)], records)
        if answer.declined:
            return Plan(records=[*records, Move(who.id, "declined", "they said no")])
        if not answer.text.strip():
            raise Rejected("the reply is empty")
        if not answer.promises and not self._promises(run) and (said := says_we_will(answer.text)):
            raise Rejected(
                "the text says that we will do something later, and promises is empty. List it there with its date, or "
                "leave it out.",
                otherwise=Plan(
                    [self._reply(run, who, answer.model_copy(update={"promises": [Promise(text=said)]}), stamps)],
                    records,
                ),
            )
        return Plan([self._reply(run, who, answer, stamps)], records)

    def _notes(self, who, run, answer) -> list[Note]:
        return [Note("prospect", who.id, note, source=f"event:{run.event['id']}") for note in answer.notes]

    def _product_of(self, who, answer) -> str:
        return who.product

    def _keep(self, run, who, answer, stamps) -> Plan:
        """Nobody has just written: something we promised is due. A message keeps it, or the owner hears of it today."""
        promise = run.event["payload"]
        owner = Plan(records=[Move(who.id, "with_owner", f"we promised them: {promise['promised']}")])
        if answer.ask_the_owner or not answer.text.strip():
            return owner
        if answer.promises or promises_silence(answer.text) or says_we_will(answer.text):
            raise Rejected(
                "a promise is due today, and the text only promises again. Do now what was promised, or set"
                " ask_the_owner and leave the text empty.",
                otherwise=owner,
            )
        return Plan(
            [
                self._reply(
                    run,
                    who,
                    answer,
                    stamps,
                    campaign=KEEPS_A_PROMISE,
                    step=str(promise["promise"]),
                    in_reply_to=promise["message"],
                )
            ]
        )

    def _reply(self, run, who, answer, stamps, **changes) -> SendMessage:
        return SendMessage(
            **{
                "prospect": who.id,
                "company": who.company,
                "to": who.email,
                "product": self._product_of(who, answer),
                "campaign": "thread",
                "step": f"reply-{run.event['id']}",
                "subject": self._subject(run),
                "body": answer.text,
                "claims": answer.claims,
                "promises": answer.promises,
                "in_reply_to": run.event["id"],
                "stamps": dict(stamps),
            }
            | changes
        )

    def _call(self, who, slot_id: str, stamps) -> BookCall:
        for slot in self.office.sources.calendar.free_slots():
            if slot.id == slot_id:
                return BookCall(
                    prospect=who.id,
                    company=who.company,
                    to=who.email,
                    slot=slot.id,
                    starts=slot.starts,
                    stamps=dict(stamps),
                )
        raise Rejected(f"slot {slot_id} is not free")

    @staticmethod
    def _subject(run) -> str:
        subject = run.event["payload"].get("subject") or "Your message"
        return subject if subject.lower().startswith("re:") else f"Re: {subject}"
