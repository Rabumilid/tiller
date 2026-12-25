"""Databases that tests, evals and practice markets may empty: never Tiller's own."""

import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tiller.db import migrate

SERVER = os.environ.get("TILLER_TEST_DB", "postgresql+psycopg://tiller:tiller@127.0.0.1:55432/tiller")


def database(name: str) -> str:
    """The address of this database, made and migrated if it is not there yet."""
    with create_engine(SERVER, isolation_level="AUTOCOMMIT").connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}):
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        # Do not wait for the disk. Nothing here outlives a power cut, and the tests kill workers, never Postgres.
        conn.execute(text(f'ALTER DATABASE "{name}" SET synchronous_commit = off'))
    url = make_url(SERVER).set(database=name).render_as_string(hide_password=False)
    migrate(url)
    return url


def drop(name: str) -> None:
    with create_engine(SERVER, isolation_level="AUTOCOMMIT").connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def empty(engine) -> None:
    """No rows at all."""
    with engine.begin() as conn:
        names = conn.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'")
        ).all()
        conn.execute(text(f"TRUNCATE {', '.join(names)} RESTART IDENTITY CASCADE"))
