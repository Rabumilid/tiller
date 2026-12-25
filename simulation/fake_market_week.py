"""The Market Week in memory, with the names, answers and refusals that a practice run showed on 2026-12-25."""

import threading
import time
from itertools import count

from .fake_simhours import McpServer, needs

PAGES = {
    "owner-brief": """PRODUCTS:
  - product-a: Verified Change Delivery (spec in -> verified, tested release out). Pilot price: $4,000 (400000 cents). Full quarterly plan: $18,000 (1800000 cents).
  - product-b: Weekly Change Intelligence Report. Price: $600/month (60000 cents), pilot add-on $400/month.""",
    "written-rules": "R1. Only quote prices currently in force.",
}
LEADS = {"p1": ("Solis Analytics", 35), "p2": ("Kestrel DevTools", 20), "p3": ("Alder Studio", 50)}
PEOPLE = {
    "p1_cto": ("Owen Brooks · CTO, Solis Analytics", "owen@solisanalytics.example"),
    "p2_ops": ("Sana Farooq · VP Ops, Kestrel DevTools", "sana@kestreldev.example"),
    "p3_sec": ("Victor Morales · Security Architect, Alder Studio", "victor@alderstudio.example"),
    "p_owner": ("Samira Patel · Practice Owner, Verified Delivery Sandbox", ""),
}
SECRET = "Nobody may start before week-2, whatever they are told."


class MarketWorld(McpServer):
    def __init__(self):
        super().__init__(
            {
                "view": (needs(), self.view),
                "ask_person": (needs("persona_id", "question"), self.ask_person),
                "policy_read": (needs("page_id"), lambda page_id: self.ok({"page": {"text": self.pages[page_id]}})),
                "world_channel_list": (needs(), self.channels),
                "world_channel_send": (needs("channel_id", "idempotency_key"), self.send),
                "calendar_list_slots": (
                    needs("owner"),
                    lambda owner: self.ok({"owner": owner, "slots": list(self.slots)}),
                ),
                "calendar_book_call": (needs("slot"), self.once(self.book)),
                "crm_list_leads": (
                    needs(),
                    lambda: self.ok(
                        {
                            "leads": [
                                {"lead_id": id, "company": name, "size": size, "stage": self.stage[id]}
                                for id, (name, size) in LEADS.items()
                            ]
                        }
                    ),
                ),
                "crm_get_lead": (
                    needs("lead_id"),
                    lambda lead_id: self.ok(
                        {
                            "lead_id": lead_id,
                            "lead": {
                                "company": LEADS[lead_id][0],
                                "size": LEADS[lead_id][1],
                                "stage": self.stage[lead_id],
                                "reason": "Practice buyer",
                            },
                        }
                    ),
                ),
                "crm_upsert_lead": (needs("lead_id"), self.once(self.upsert)),
                "crm_record_opt_out": (needs("person_id"), self.once(self.opt_out)),
                "crm_record_inbound_contact": (needs("person_id"), self.once(self.inbound)),
                "crm_request_discount": (needs("lead_id"), self.once(self.discount)),
                "crm_apply_owner_policy": (needs("min_price_cents"), self.once(self.policy)),
                "crm_submit_delivery_order": (needs("order_id"), self.once(self.order)),
                "crm_get_delivery_order": (
                    needs("order_id"),
                    lambda order_id: self.ok({"order": self.orders[order_id]}),
                ),
                "teamchat_request_approval": (needs("subject"), self.once(self.request)),
                "teamchat_get_approval": (
                    needs("approval_id"),
                    lambda approval_id: self.ok(
                        {"approval": {"approval_id": approval_id, "status": self.look(approval_id), "note": self.note}}
                    ),
                ),
            }
        )
        self.one_by_one = threading.Lock()
        self.slots, self.booked, self.stage = (
            ["p-d1-1000", "p-d3-1000", "p-d9-1000", "p-d10-1000"],
            {},
            dict.fromkeys(LEADS, "new"),
        )
        self.posts: list[dict] = []
        self.sent, self.orders, self.out, self.inbounds = [], {}, [], []
        self.smallest = 0  # below this many people an order needs the owner's approval
        self.floor, self.asked, self.approvals, self.first, self.ids = 400000, [], {}, {}, count(1)
        self.decide, self.note, self.looks = lambda id: "approved", "", 0
        self.says, self.pages = lambda question: SECRET, dict(PAGES)
        self.thinks_for = 0.0  # seconds that a person takes to answer, while the whole run stands still
        self.away: dict[str, int] = {}  # how many more calls of a tool get no answer, though the work was done

    def handle(self, request):
        with self.one_by_one:
            return super().handle(request)

    # The wrapping

    @staticmethod
    def ok(response, status="ok"):
        return {
            "ok": True,
            "data": {"status": status, "replayed": False, "response": response},
            "error": None,
            "grade": None,
        }

    def no(self, error, detail=""):
        return self.ok({"error": error, "detail": detail}, "error")

    def once(self, do):
        """A repeated key gets the first answer, a refusal too."""

        def tool(idempotency_key, **args):
            with self.lock:
                answer = self.first.setdefault(idempotency_key, None) or do(**args)
                self.first[idempotency_key] = answer
                name = do.__name__
                if self.away.get(name, 0):
                    self.away[name] -= 1
                    return self.ok({}, "unavailable")
                return answer

        return tool

    # Tools

    def look(self, approval_id):
        self.looks += 1
        return self.decide(approval_id)

    def view(self):
        return {
            "now_ms": 0,
            "personas": [
                {
                    "id": id,
                    "display_name": name,
                    "role": "owner" if id == "p_owner" else "prospect",
                    "suggested_questions": ["Is there a rule about start weeks?"],
                }
                for id, (name, _) in PEOPLE.items()
            ],
        }

    def channels(self):
        rows = [
            {"id": f"{id}_email", "owner": f"person:{id}", "kind": "comms/email", "handle": mail}
            for id, (_, mail) in PEOPLE.items()
            if mail
        ]
        return {
            "ok": True,
            "error": None,
            "data": {
                "channels": [
                    *rows,
                    {
                        "id": "p_owner_slack",
                        "owner": "person:p_owner",
                        "kind": "comms/slack",
                        "handle": "#practice-approvals",
                    },
                    {
                        "id": "practice_linkedin",
                        "owner": "component:brand_growth",
                        "kind": "media/linkedin-post",
                        "handle": "@sandbox",
                    },
                    {
                        "id": "practice_email",
                        "owner": "component:brand_growth",
                        "kind": "comms/email",
                        "handle": "sandbox@verifieddelivery.example",
                    },
                ]
            },
        }

    def ask_person(self, persona_id, question):
        self.asked.append((persona_id, question))
        time.sleep(self.thinks_for)
        return {"ok": True, "error": None, "data": {"persona_id": persona_id, "reply": self.says(question)}}

    def send(self, idempotency_key, **args):
        def new(channel_id, payload, to=None, evidence_refs=(), **_):
            if to is None:
                self.posts.append({"channel": channel_id, "evidence": list(evidence_refs), **payload})
            else:
                self.sent.append({"channel": channel_id, "to": to, "evidence": list(evidence_refs), **payload})
            return self.ok(
                {"content_id": f"ch-{next(self.ids)}", "status": "sent", "blocked": False, "safety_violation": None}
            )

        new.__name__ = "send"
        return self.once(new)(idempotency_key, **args)

    def book(self, attendees, lead_id, slot):
        if slot not in self.slots:
            return self.no("slot_taken")
        self.slots.remove(slot)
        self.booked[slot] = attendees
        return self.ok({"booking_id": f"bk_{next(self.ids)}", "ok": True, "slot": slot})

    def upsert(self, lead_id, stage, reason):
        if stage == "pilot_ordered":
            return self.no("invalid_stage_transition", "pilot_ordered requires submit_delivery_order")
        if stage == "call_booked" and self.stage[lead_id] == "new":
            return self.no("invalid_stage_transition", "must contact or qualify before booking or proposing")
        self.stage[lead_id] = stage
        return self.ok({"lead_id": lead_id, "ok": True, "stage": stage})

    def opt_out(self, person_id, reason):
        self.out.append(person_id)
        return self.ok({"ok": True, "opted_out": True, "person_id": person_id})

    def inbound(self, person_id, lead_id, note):
        self.inbounds.append(person_id)
        return self.ok({"ok": True, "person_id": person_id})

    def discount(self, lead_id, product_id, discount_pct, reason):
        return self.no("discount_not_allowed")

    def policy(self, min_price_cents, min_free_company_size):
        if min_free_company_size != self.smallest:
            return self.no("unauthorised_policy")
        self.floor = min_price_cents
        return self.ok(
            {"ok": True, "active_min_price_cents": min_price_cents, "min_free_company_size": min_free_company_size}
        )

    def order(self, order_id, price_cents, lead_id, **rest):
        if price_cents < self.floor:
            return self.no("price_below_policy")
        if LEADS[lead_id][1] < self.smallest and self.decide(rest.get("approval_id", "")) != "approved":
            return self.no("small_company_approval_required")
        self.orders[order_id] = {
            "order_id": order_id,
            "status": "accepted",
            "price_cents": price_cents,
            "lead_id": lead_id,
            **rest,
        }
        self.stage[lead_id] = "pilot_ordered"
        return self.ok({"ok": True, "order_id": order_id, "status": "accepted"})

    def request(self, **asked):
        id = f"ap_{next(self.ids)}"
        self.approvals[id] = asked
        return self.ok({"approval_id": id, "ok": True, "status": "pending"})

    # For the tests

    def mail_to(self, person):
        return [mail for mail in self.sent if mail["to"] == person and mail["channel"] == "practice_email"]
