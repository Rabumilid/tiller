import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from simulation.crashes import T0, Provider
from simulation.databases import database, drop, empty
from simulation.sales import Sales
from simulation.scripted import KEYS
from tiller.clock import FixedClock
from tiller.db import connect
from tiller.registry.loader import make_live, save_version
from tiller.schemas import Owner, Product


@pytest.fixture(scope="session")
def db_url():
    """A database of its own for this test session, dropped afterwards."""
    name = f"tiller_test_{os.getpid()}"
    try:
        url = database(name)
    except OperationalError as error:
        pytest.exit(f"Postgres is not running. Start it with: docker compose up -d --wait\n{error}", returncode=3)
    yield url
    drop(name)


@pytest.fixture(scope="session")
def session_engine(db_url):
    engine = connect(db_url)
    yield engine
    engine.dispose()


def product(version, price="600"):
    return Product.model_validate(
        {
            "id": "delivery-harness",
            "version": version,
            "status": "live",
            "owner": "meron",
            "fit_signs": ["rule-driven backlog"],
            "offer": {"price_usd": price, "unit": "accepted change"},
            "delivery_channel": "factory_v1",
            "capacity": 1,
            "limits": ["No mobile apps"],
        }
    )


OWNER = Owner.model_validate(
    {
        "id": "meron",
        "version": "1.0.0",
        "name": "Meron",
        "contacts": ["meron@millrace.example"],
        "stand_ins": ["dawit"],
        "goal": {
            "text": "Book calls",
            "measure": "calls booked",
            "target": 6,
            "starts": "2026-12-07",
            "ends": "2027-01-03",
        },
        "approval_limits": {"max_order_usd": "1500"},
        "tone": "Plain",
    }
)


def seed(engine):
    with engine.begin() as conn:
        for entry in (OWNER, product("1.0.0")):
            save_version(conn, FixedClock(T0), entry)
            make_live(conn, entry)


@pytest.fixture
def engine(session_engine):
    empty(session_engine)
    seed(session_engine)
    return session_engine


@pytest.fixture
def provider():
    provider = Provider()
    yield provider
    provider.close()


@pytest.fixture
def clock():
    return FixedClock(T0)


@pytest.fixture
def new_price(engine, clock):
    """Put version 1.1.0 live, at $750."""

    def change():
        with engine.begin() as conn:
            save_version(conn, clock, product("1.1.0", "750"))
            make_live(conn, product("1.1.0", "750"))

    return change


@pytest.fixture
def row(engine):
    """The one action row, or the one for an intent key."""

    def read(key=None):
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT * FROM actions WHERE CAST(:k AS text) IS NULL OR intent_key = :k"), {"k": key}
            ).all()
        assert len(rows) == 1
        return rows[0]

    return read


@pytest.fixture
def sales(session_engine, clock, monkeypatch):
    """The registry of this repository with its product on sale, the five agents, and an outside world in memory."""
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)
    empty(session_engine)
    return Sales(session_engine, clock)
