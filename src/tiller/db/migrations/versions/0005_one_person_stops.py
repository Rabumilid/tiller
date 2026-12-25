"""Where one person's stop covers only them, a colleague nobody has heard from is not written to first."""

from alembic import op

revision = "0005"
down_revision = "0004"
STATES = (
    "new",
    "researched",
    "not_a_fit",
    "queued",
    "contacted",
    "in_conversation",
    "call_booked",
    "pilot_ordered",
    "declined",
    "opted_out",
    "with_owner",
    "no_answer",
)


def _allow(*states):
    op.execute("ALTER TABLE prospects DROP CONSTRAINT prospects_state_check")
    op.execute(f"ALTER TABLE prospects ADD CONSTRAINT prospects_state_check CHECK (state IN {states})")


def upgrade():
    _allow(*STATES, "colleague_opted_out")


def downgrade():
    op.execute("UPDATE prospects SET state = 'opted_out' WHERE state = 'colleague_opted_out'")
    _allow(*STATES)
