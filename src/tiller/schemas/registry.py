"""The registry's entries. Each class refuses what can be seen in the entry alone; the loader checks the rest."""

from datetime import date
from decimal import Decimal
from string import Formatter
from typing import ClassVar, Literal

from pydantic import Field, model_validator

from .actions import Tier
from .base import Id, Strict, Text, Version


class Entry(Strict):
    kind: ClassVar[str]
    id: Id
    version: Version


class Goal(Strict):
    text: Text
    measure: Text
    target: int = Field(gt=0)
    starts: date
    ends: date


class ApprovalLimits(Strict):
    max_order_usd: Decimal = Field(ge=0)
    ask_below_people: int = Field(0, ge=0)
    """The owner decides first about an order from a company with fewer people than this, and about writing to it first."""


class Owner(Entry):
    kind = "owner"
    name: Text
    contacts: list[Text] = Field(min_length=1)
    goal: Goal
    approval_limits: ApprovalLimits
    stand_ins: list[Id]
    tone: Text
    opt_out_covers: Literal["company", "person"] = "company"
    """Whom one person's stop covers. With `person`, a colleague who writes to us is answered, and nobody else there is written to."""
    answers_after_handoff: bool = False
    """Whether an agent still answers somebody whom the owner has taken over, when they write again."""


class Offer(Strict):
    price_usd: Decimal = Field(gt=0)
    unit: Text


class Pilot(Strict):
    price_usd: Decimal = Field(gt=0)
    terms: Text


class Discount(Strict):
    percent: Decimal = Field(gt=0, lt=100)
    terms: Text


class Claim(Strict):
    id: Id
    text: Text
    evidence: Text


class Objection(Strict):
    says: Text
    answer: Text


PLACEHOLDERS = {
    "first_name",
    "company",
    "owner",
    "price",
    "unit",
    "pilot_price",
    "pilot_terms",  # read by code
    "opener",
    "call_time",
    "start_week",
}  # carried by the action


class Template(Strict):
    """A message the owner approved by putting it in the registry. A model writes at most the opener."""

    id: Id
    subject: Text
    body: Text
    claims: list[Id] = []  # what its words rest on

    @model_validator(mode="after")
    def _only_known_placeholders(self):
        used = {name for _, name, _, _ in Formatter().parse(self.subject + self.body) if name is not None}
        if unknown := used - PLACEHOLDERS:
            raise ValueError(f"template {self.id} has unknown placeholders: {sorted(unknown)}")
        return self


class Post(Strict):
    """Something to publish for everybody, in words that the owner approved by putting them in the registry. No model
    writes in it.
    """

    id: Id
    text: Text = Field(max_length=3000)
    claims: list[Id] = Field(min_length=1)


class Product(Entry):
    kind = "product"
    status: Literal["draft", "live", "retired"]
    owner: Id
    fit_signs: list[Text] = Field(min_length=1)
    offer: Offer
    pilot: Pilot | None = None
    approved_discounts: list[Discount] = []
    claims: list[Claim] = []
    limits: list[Text] = Field(min_length=1)
    delivery_channel: Id | None = None
    capacity: int = Field(ge=0)
    objections: list[Objection] = []
    templates: list[Template] = []
    posts: list[Post] = []  # one for each week of a market run
    lineage: list[Text] = []

    def template(self, id: str) -> Template:
        for template in self.templates:
            if template.id == id:
                return template
        raise LookupError(f"product {self.id} {self.version} has no template {id}")

    @model_validator(mode="after")
    def _live_needs_a_channel(self):
        if self.status == "live" and not self.delivery_channel:
            raise ValueError("a live product needs a delivery channel")
        return self

    @model_validator(mode="after")
    def _own_words_rest_on_claims(self):
        known = {claim.id for claim in self.claims}
        for text in (*self.templates, *self.posts):
            if unknown := set(text.claims) - known:
                raise ValueError(f"{text.id} names claims that do not exist: {sorted(unknown)}")
        return self


class Rule(Entry):
    kind = "rule"
    number: int = Field(gt=0)
    text: Text
    scope: Text
    owner: Id
    starts: date
    enforced: bool
    check: Id | None = None

    @model_validator(mode="after")
    def _enforced_needs_a_check(self):
        if self.enforced and not self.check:
            raise ValueError("an enforced rule names the code check that enforces it")
        return self


class Budget(Strict):
    tokens_per_step: int = Field(gt=0)
    max_steps: int = Field(gt=0)
    max_cost_usd: Decimal = Field(gt=0)


class Agent(Entry):
    kind = "agent"
    base: Id | None = None
    goal: Text
    instructions: Text
    model: Id
    budget: Budget
    tools: dict[Id, Tier]
    context: list[Id]
    memory_scopes: list[Literal["prospect", "own_work", "business"]]
    rules: list[Id] = []
    triggers: list[Id] = []
    skills: list[Id] = []
    evals: list[Id] = []
    lineage: list[Text] = []

    def on(self, base: "Agent") -> "Agent":
        """This agent with its base's limits. A tool it does not list, it does not have."""
        for tool, tier in self.tools.items():
            if tool not in base.tools:
                raise ValueError(f"tool {tool} has no tier in {base.id}")
            if tier.strictness < base.tools[tool].strictness:
                raise ValueError(f"tool {tool} is {tier}, looser than {base.tools[tool]} in {base.id}")
        tools = {tool: self.tools.get(tool, Tier.NEVER) for tool in base.tools}
        return self.model_copy(
            update={
                "tools": tools,
                "rules": sorted({*base.rules, *self.rules}),
                "context": list(dict.fromkeys([*base.context, *self.context])),
                "instructions": f"{base.instructions}\n{self.instructions}",
            }
        )


ENTRIES: dict[str, type[Entry]] = {entry.kind: entry for entry in (Owner, Product, Rule, Agent)}
