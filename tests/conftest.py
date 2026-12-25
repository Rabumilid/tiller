import os

import pytest
from sales import KEYS, Sales
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from support import T0, Provider

from tiller.clock import FixedClock
from tiller.db import connect, migrate
from tiller.registry.loader import make_live, save_version
from tiller.schemas import Owner, Product

SERVER = os.environ.get("TILLER_TEST_DB", "postgresql+psycopg://tiller:tiller@127.0.0.1:55432/tiller")


@pytest.fixture(scope="session")
def db_url():
    """A database of its own for this test session, dropped afterwards."""
    name = f"tiller_test_{os.getpid()}"
    admin = create_engine(SERVER, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"CREATE DATABASE {name}"))
            # Do not wait for the disk. These tests kill workers, never Postgres, so nothing they check depends on it.
            conn.execute(text(f"ALTER DATABASE {name} SET synchronous_commit = off"))
    except OperationalError as error:
        pytest.exit(f"Postgres is not running. Start it with: docker compose up -d --wait\n{error}", returncode=3)
    url = make_url(SERVER).set(database=name).render_as_string(hide_password=False)
    migrate(url)
    yield url
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


@pytest.fixture(scope="session")
def session_engine(db_url):
    engine = connect(db_url)
    yield engine
    engine.dispose()


def product(version, price="600"):
    return Product.model_validate({
        "id": "delivery-harness", "version": version, "status": "live", "owner": "meron",
        "fit_signs": ["rule-driven backlog"], "offer": {"price_usd": price, "unit": "accepted change"},
        "delivery_channel": "factory_v1", "capacity": 1, "limits": ["No mobile apps"],
    })


OWNER = Owner.model_validate({
    "id": "meron", "version": "1.0.0", "name": "Meron", "contacts": ["meron@millrace.example"], "stand_ins": ["dawit"],
    "goal": {"text": "Book calls", "measure": "calls booked", "target": 6, "starts": "2026-12-07", "ends": "2027-01-03"},
    "approval_limits": {"max_order_usd": "1500"}, "tone": "Plain",
})


def empty(engine):
    """No rows at all."""
    with engine.begin() as conn:
        names = conn.scalars(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'")).all()
        conn.execute(text(f"TRUNCATE {', '.join(names)} RESTART IDENTITY CASCADE"))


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
            rows = conn.execute(text("SELECT * FROM actions WHERE CAST(:k AS text) IS NULL OR intent_key = :k"), {"k": key}).all()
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
