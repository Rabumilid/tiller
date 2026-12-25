"""A prospect who stays silent after the follow-up ends in a state of its own."""

from alembic import op

revision = "0004"
down_revision = "0003"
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
)


def _allow(*states):
    op.execute("ALTER TABLE prospects DROP CONSTRAINT prospects_state_check")
    op.execute(f"ALTER TABLE prospects ADD CONSTRAINT prospects_state_check CHECK (state IN {states})")


def upgrade():
    _allow(*STATES, "no_answer")


def downgrade():
    op.execute("UPDATE prospects SET state = 'declined', reason = 'no answer' WHERE state = 'no_answer'")
    _allow(*STATES)
