"""The tables as code sees them. The migrations create them; a test keeps the two in step."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()


def _id():
    return Column("id", BigInteger, Identity(), primary_key=True)


def _at(name, nullable=False):
    return Column(name, DateTime(timezone=True), nullable=nullable)


def _text(name, nullable=False):
    return Column(name, Text, nullable=nullable)


def _json(name, nullable=False):
    return Column(name, JSONB(none_as_null=True), nullable=nullable)


def _ref(name, target, nullable=False):
    return Column(name, BigInteger, ForeignKey(target), nullable=nullable)


def _count(name, default="0"):
    return Column(name, Integer, nullable=False, server_default=default)


def _cost():
    return Column("cost_usd", Numeric(12, 4), nullable=False, server_default="0")


registry_versions = Table(
    "registry_versions",
    metadata,
    Column("kind", Text, primary_key=True),
    Column("id", Text, primary_key=True),
    Column("version", Text, primary_key=True),
    _json("body"),
    _text("content_hash"),
    Column("live", Boolean, nullable=False, server_default="false"),
    _at("loaded_at"),
    Index("one_live_version", "kind", "id", unique=True, postgresql_where=text("live")),
)

events = Table(
    "events",
    metadata,
    _id(),
    _text("source"),
    _text("external_id"),
    _text("kind"),
    _text("thread_key"),
    _json("payload"),
    _text("state"),
    _at("received_at"),
    UniqueConstraint("source", "external_id", name="one_row_per_event"),
    Index("events_to_start", "thread_key", "id", postgresql_where=text("state = 'new'")),
)

runs = Table(
    "runs",
    metadata,
    _id(),
    _ref("event_id", "events.id"),
    _text("agent"),
    _text("thread_key"),
    _text("state"),
    Column("lease_token", Uuid),
    _at("lease_until", True),
    _count("attempts"),
    _at("not_before", True),
    _count("tokens"),
    _cost(),
    _text("error", True),
    _at("created_at"),
    _at("finished_at", True),
    UniqueConstraint("event_id", name="one_run_per_event"),
    Index(
        "one_active_run_per_thread", "thread_key", unique=True, postgresql_where=text("state IN ('queued', 'running')")
    ),
)

steps = Table(
    "steps",
    metadata,
    Column("run_id", BigInteger, ForeignKey("runs.id"), primary_key=True),
    Column("seq", Integer, primary_key=True, autoincrement=False),
    _text("name"),
    _json("output"),
    _count("tokens"),
    _cost(),
    _at("saved_at"),
)

actions = Table(
    "actions",
    metadata,
    _id(),
    _text("intent_key"),
    _count("revision", "1"),
    _text("kind"),
    _json("payload"),
    _text("content_hash"),
    _json("stamps"),
    _text("tier"),
    _text("state"),
    _text("reason", True),
    _text("thread_key", True),
    _ref("run_id", "runs.id", True),
    Column("lease_token", Uuid),
    _at("lease_until", True),
    _json("receipt", True),
    _at("created_at"),
    _at("updated_at"),
    UniqueConstraint("intent_key", name="one_action_per_intent"),
    Index(
        "actions_to_do", "state", "id", postgresql_where=text("state IN ('waiting', 'approved', 'sending', 'unknown')")
    ),
)

approvals = Table(
    "approvals",
    metadata,
    _id(),
    _ref("action_id", "actions.id"),
    Column("revision", Integer, nullable=False),
    _text("content_hash"),
    _json("stamps"),
    _at("asked_at"),
    _text("decision", True),
    _text("decided_by", True),
    _at("decided_at", True),
    UniqueConstraint("action_id", "revision", name="one_question_per_draft"),
)

memory_entries = Table(
    "memory_entries",
    metadata,
    _id(),
    _text("scope"),
    _text("scope_key"),
    _text("text"),
    _text("source"),
    _text("trust"),
    _at("created_at"),
    _ref("replaced_by", "memory_entries.id", True),
    Index("memory_by_scope", "scope", "scope_key", postgresql_where=text("replaced_by IS NULL")),
)

commitments = Table(
    "commitments",
    metadata,
    _id(),
    _text("thread_key"),
    _text("text"),
    _at("due_at", True),
    _text("state"),
    _ref("event_id", "events.id", True),
    _at("created_at"),
)

prospects = Table(
    "prospects",
    metadata,
    Column("id", Text, primary_key=True),
    _text("product"),
    _text("company"),
    _text("company_name"),
    _text("first_name"),
    _text("role"),
    _text("email"),
    _text("domain"),
    _text("state"),
    _text("reason", True),
    Column("fit", Integer),
    _at("created_at"),
    _at("updated_at"),
    Column("company_size", Integer),
    UniqueConstraint("email", name="one_prospect_per_mailbox"),
)

claim_checks = Table(
    "claim_checks",
    metadata,
    Column("content_hash", Text, primary_key=True),
    Column("passed", Boolean, nullable=False),
    _json("findings"),
    _text("model", True),
    _at("checked_at"),
)

suppressions = Table(
    "suppressions",
    metadata,
    Column("kind", Text, primary_key=True),
    Column("key_hash", Text, primary_key=True),
    _text("source"),
    _at("created_at"),
)

switches = Table(
    "switches",
    metadata,
    Column("name", Text, primary_key=True),
    Column("is_on", Boolean, nullable=False),
    _text("changed_by"),
    _at("changed_at"),
)

# The model router's ledger. Its times are seconds, as the router counts them.

model_calls = Table(
    "model_calls",
    metadata,
    _id(),
    Column("ts", Double, nullable=False),
    _text("run_id"),
    _text("product_id"),
    _text("stage"),
    _text("stage_run_id", True),
    _text("gateway"),
    _text("maker"),
    _text("model"),
    _text("outcome"),
    Column("latency_s", Double, nullable=False),
    _count("tokens_in"),
    _count("tokens_out"),
    Column("cost_usd", Double, nullable=False),
    Column("cost_estimated", Boolean, nullable=False),
    Column("cache_hit", Boolean, nullable=False),
    _text("escalated_from", True),
    _text("reason"),
    _json("budget_state", True),
    Index("model_calls_by_run", "run_id"),
    Index("model_calls_by_time", "ts"),
)

model_cache = Table(
    "model_cache",
    metadata,
    Column("key", Text, primary_key=True),
    _text("stage"),
    _text("model"),
    _json("payload"),
    _at("created_at"),
)

model_values = Table("model_values", metadata, Column("key", Text, primary_key=True), _text("value"))

# The operator contract: one row per market run, and the first answer to every call.

sessions = Table(
    "sessions",
    metadata,
    Column("run_id", Text, primary_key=True),
    _text("client_name"),
    _json("goal"),
    _text("brief"),
    _json("world"),
    _text("database"),
    _text("state"),
    _at("virtual_now"),
    _json("tools", True),
    _json("problems", True),
    _at("started_at"),
)

contract_answers = Table(
    "contract_answers",
    metadata,
    Column("run_id", Text, primary_key=True),
    Column("tool", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    _json("answer"),
    _at("answered_at"),
)

trace_steps = Table(
    "trace_steps",
    metadata,
    _id(),
    _at("at"),
    _text("what"),
    Column("event_id", BigInteger),
    Column("run_id", BigInteger),
    _text("agent", True),
    _json("context", True),
    _text("model", True),
    Column("tokens", Integer),
    Column("cost_usd", Numeric(12, 4)),
    Column("action_id", BigInteger),
    _text("reason", True),
)
