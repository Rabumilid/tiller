from datetime import datetime
from typing import Annotated

from pydantic import Field

from ..executor.records import Move, Note, OptOut
from ..schemas import BookCall, Id, Promise, SendMessage, Strict, Text
from .program import AgentProgram, Plan, Rejected


class Reply(Strict):
    text: str = Field(max_length=1800, description="The reply. Empty when they accept a slot, decline, ask us to stop, "
                                              "or when the owner must take over")
    claims: list[Id] = Field(description="The ids of the approved claims that the reply uses")
    book_slot: Id | None = Field(description="The id of a free slot, only when they clearly accepted that time")
    declined: bool = Field(description="They are not interested")
    stop_contact: bool = Field(description="They ask that they or their company are not written to again, in any words")
    promises: list[Promise] = Field(max_length=3, description="What this reply promises that we will do")
    notes: list[Annotated[Text, Field(max_length=300)]] = Field(max_length=5, description="New facts they gave about their needs")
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
            return Plan([self.from_template(who, "call-confirmed", campaign="call", step="confirmed",
                                            values={"call_time": f"{starts:%A %d %B, %H:%M} (UTC{starts:%z})"})])
        return None

    def plan(self, run, answer, stamps):
        who = self.prospect(run)
        records = [Note("prospect", who.id, note, source=f"event:{run.event['id']}") for note in answer.notes]
        if answer.stop_contact:
            return Plan(records=[*records, OptOut(who.email, source=f"event:{run.event['id']}")])
        if answer.ask_the_owner and answer.text.strip():
            raise Rejected("there is a reply and also a question for the owner. If the reply answers them, set ask_the_owner to "
                           "null. If it does not, leave the text empty.")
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
        return Plan([SendMessage(
            prospect=who.id, company=who.company, to=who.email, product=who.product, campaign="thread",
            step=f"reply-{run.event['id']}", subject=self._subject(run), body=answer.text, claims=answer.claims,
            promises=answer.promises, in_reply_to=run.event["id"], stamps=dict(stamps))], records)

    def _call(self, who, slot_id: str, stamps) -> BookCall:
        for slot in self.office.sources.calendar.free_slots():
            if slot.id == slot_id:
                return BookCall(prospect=who.id, company=who.company, to=who.email, slot=slot.id, starts=slot.starts,
                                stamps=dict(stamps))
        raise Rejected(f"slot {slot_id} is not free")

    @staticmethod
    def _subject(run) -> str:
        subject = run.event["payload"].get("subject") or "Your message"
        return subject if subject.lower().startswith("re:") else f"Re: {subject}"
