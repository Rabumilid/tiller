"""What Tiller remembers: notes that can be corrected, and people who can be forgotten."""

import pytest
from sqlalchemy import text

from simulation.sales import reply
from test_operator import PRIYA, market  # noqa: F401  (a fixture)
from tiller.memory import recall, remember, replace
from tiller.memory.forget import forget
from tiller.policy.opt_outs import opted_out
from tiller.triggers.inbox import receive_mail

WORDS = ("priya", "@fernlight", "zanzibar", "allergic", "nine fixes to refund")


def talked(sales):
    """Priya wrote something personal, the agent noted it, promised something and told the lead about it."""
    sales.brain.one_by_one(
        "conversation",
        reply(
            "Thank you, Priya. I will write to you about Zanzibar on 30 December.",
            notes=["Priya is allergic to phone calls"],
            promises=[{"text": "Write to Priya about Zanzibar", "due": "2026-12-30"}],
        ),
    )
    sales.meet()
    sales.hears("I am off to Zanzibar, and allergic to phone calls. Write to me on the 30th.")
    with sales.engine.begin() as conn:
        remember(conn, sales.clock, "own_work", "lead", "Priya sounds keen.", source="run:1", trust="observed")


def everything(sales):
    """Each row of each table as text, apart from ids of our own and the registry."""
    with sales.engine.connect() as conn:
        names = conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).all()
        for name in names:
            if name not in ("registry_versions", "alembic_version", "model_cache"):
                for row in conn.scalars(text(f"SELECT t::text FROM {name} t")):
                    yield name, row


def test_nothing_of_a_forgotten_person_is_left(sales):
    talked(sales)
    before = {word for word in WORDS for _, row in everything(sales) if word in row.lower()}
    assert before == set(WORDS)
    with sales.engine.begin() as conn:
        emptied = forget(conn, sales.clock, "priya", by="meron")
    assert emptied["events"] and emptied["actions"] and emptied["steps"] and emptied["notes"] and emptied["promises"]
    for table, row in everything(sales):
        for word in WORDS[1:]:
            assert word not in row.lower(), (table, row)
        assert "Priya" not in row, (table, row)  # "priya" stays: it is the id that we gave the thread


def test_a_forgotten_person_is_never_written_to_again(sales):
    talked(sales)
    sent = len(sales.sent)
    with sales.engine.begin() as conn:
        address, company = conn.execute(text("SELECT email, company FROM prospects WHERE id = 'priya'")).one()
        forget(conn, sales.clock, "priya", by="meron")
        assert opted_out(conn, person=address, company=company)
        assert not opted_out(conn, person="tomas@elsewhere.example", company=company)  # it was not a stop for others
        receive_mail(conn, sales.clock, id="later", sender=address, subject="Hello", body="Do you remember me?")
    sales.worker.work_until_idle()
    assert len(sales.sent) == sent
    assert sales.state() == "opted_out"
    assert sales.rows("SELECT state FROM commitments") == [("cancelled",)]


def test_only_the_owner_can_have_somebody_forgotten(sales):
    talked(sales)
    with sales.engine.connect() as conn, pytest.raises(PermissionError):
        forget(conn, sales.clock, "priya", by="priya")
    with sales.engine.connect() as conn, pytest.raises(ValueError, match="no prospect"):
        forget(conn, sales.clock, "nobody", by="meron")


def test_forgetting_waits_for_a_send_that_is_not_settled(sales):
    talked(sales)
    with sales.engine.begin() as conn:
        conn.execute(text("UPDATE actions SET state = 'unknown' WHERE id = (SELECT max(id) FROM actions)"))
    with sales.engine.connect() as conn, pytest.raises(ValueError, match="not settled"):
        forget(conn, sales.clock, "priya", by="meron")


def test_a_corrected_note_replaces_the_old_one(sales):
    with sales.engine.begin() as conn:
        remember(conn, sales.clock, "prospect", "priya", "She leads support", source="mail:1", trust="untrusted")
        [old] = recall(conn, "prospect", "priya")
        new = replace(conn, sales.clock, old.id, "They lead engineering", source="meron", trust="owner")
        [note] = recall(conn, "prospect", "priya")
        assert (note.id, note.text, note.trust) == (new, "They lead engineering", "owner")
        assert conn.scalar(text("SELECT replaced_by FROM memory_entries WHERE id = :id"), {"id": old.id}) == new
        with pytest.raises(ValueError, match="no current note"):
            replace(conn, sales.clock, old.id, "Again", source="meron", trust="owner")


def test_the_owner_forgets_and_corrects_by_command(market, capsys):  # noqa: F811
    from tiller import __main__ as command

    market.start()
    market.event("lead.listed", PRIYA)
    market.brain["conversation"] = reply("Have a good journey, Priya.", notes=["Priya is in Zanzibar"])
    market.writes("I am off to Zanzibar.")
    command.main(["notes"], market.settings)
    number = capsys.readouterr().out.split()[0]
    command.main(["correct", number, "They lead engineering", "--by", "meron"], market.settings)
    command.main(["notes"], market.settings)
    assert "from meron, owner: They lead engineering" in capsys.readouterr().out
    command.main(["forget", "priya", "--by", "meron"], market.settings)
    assert "Forgotten." in capsys.readouterr().out
    assert market.rows("SELECT count(*) FROM events WHERE payload::text ILIKE '%zanzibar%'") == [(0,)]
    with pytest.raises(SystemExit, match="may not decide"):
        command.main(["forget", "priya", "--by", "priya"], market.settings)
