"""YAML in Git is the source of truth. Loading it stores immutable versions; one version per entry is live."""

from pathlib import Path

import yaml
from pydantic import ValidationError
from sqlalchemy import Connection, select, update
from sqlalchemy.dialects.postgresql import insert

from ..clock import Clock
from ..db.tables import registry_versions as versions
from ..policy.checks import CHECK_NAMES
from ..schemas import ENTRIES, Agent, Entry, Product, Rule, content_hash

FOLDERS = {"owner": "owner", "products": "product", "rules": "rule", "agents": "agent"}


class RegistryError(ValueError):
    pass


def read(folder: Path) -> list[Entry]:
    """Every entry in the folder, checked on its own and against the others. One bad entry refuses them all."""
    found: dict[tuple[str, str], tuple[Path, Entry]] = {}
    for name, kind in FOLDERS.items():
        for path in sorted((folder / name).glob("*.yaml")):
            try:
                entry = ENTRIES[kind].model_validate(yaml.safe_load(path.read_text()))
            except (ValidationError, yaml.YAMLError) as error:
                raise RegistryError(f"{path}: {error}") from error
            if (kind, entry.id) in found:
                raise RegistryError(f"{path}: {kind} {entry.id} is already in {found[kind, entry.id][0]}")
            found[kind, entry.id] = (path, entry)

    entries = []
    for path, entry in found.values():
        try:
            entries.append(_check_against_the_rest(entry, folder, {key: value[1] for key, value in found.items()}))
        except ValueError as error:
            raise RegistryError(f"{path}: {error}") from error
    return entries


def _check_against_the_rest(entry: Entry, folder: Path, found: dict[tuple[str, str], Entry]) -> Entry:
    if isinstance(entry, Product | Rule) and ("owner", entry.owner) not in found:
        raise ValueError(f"owner {entry.owner} does not exist")
    if isinstance(entry, Product):
        for claim in entry.claims:
            file = (folder / claim.evidence).resolve()
            if not file.is_relative_to(folder.resolve()) or not file.is_file():
                raise ValueError(f"claim {claim.id} has no evidence file {claim.evidence}")
    if isinstance(entry, Rule):
        if entry.enforced and entry.check not in CHECK_NAMES:
            raise ValueError(f"no code check is named {entry.check}")
        if any(other.number == entry.number and other.id != entry.id for other in found.values() if isinstance(other, Rule)):
            raise ValueError(f"rule number {entry.number} is used twice")
    if isinstance(entry, Agent):
        for rule in entry.rules:
            if ("rule", rule) not in found:
                raise ValueError(f"rule {rule} does not exist")
        if entry.id != "base":
            if entry.base != "base":
                raise ValueError(f"base must be the base agent, not {entry.base}")
            if ("agent", "base") not in found:
                raise ValueError("the base agent does not exist")
            return entry.on(found["agent", "base"])
    return entry


def load(conn: Connection, clock: Clock, folder: Path) -> list[Entry]:
    """Store the folder's entries and make them live. Returns those that were not live before."""
    changed = []
    for entry in read(folder):
        save_version(conn, clock, entry)
        current = live(conn, entry.kind, entry.id)
        if current is None or current.version != entry.version:
            make_live(conn, entry)
            changed.append(entry)
    return changed


def _row(entry: Entry):
    return (versions.c.kind == entry.kind) & (versions.c.id == entry.id) & (versions.c.version == entry.version)


def save_version(conn: Connection, clock: Clock, entry: Entry) -> None:
    conn.execute(insert(versions).values(
        kind=entry.kind, id=entry.id, version=entry.version, body=entry.model_dump(mode="json"),
        content_hash=content_hash(entry), loaded_at=clock.now(),
    ).on_conflict_do_nothing())
    if conn.scalar(select(versions.c.content_hash).where(_row(entry))) != content_hash(entry):
        raise RegistryError(f"{entry.kind} {entry.id} {entry.version} is stored with other content; give it a new version")


def make_live(conn: Connection, entry: Entry) -> None:
    conn.execute(update(versions).values(live=False)
                 .where(versions.c.kind == entry.kind, versions.c.id == entry.id, versions.c.live))
    if conn.execute(update(versions).values(live=True).where(_row(entry))).rowcount != 1:
        raise RegistryError(f"{entry.kind} {entry.id} {entry.version} is not stored")


def live(conn: Connection, kind: str, id: str) -> Entry | None:
    body = conn.scalar(select(versions.c.body).where(versions.c.kind == kind, versions.c.id == id, versions.c.live))
    return ENTRIES[kind].model_validate(body) if body else None
