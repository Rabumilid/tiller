"""The operator contract: market runs, and the first answer to every call."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("""
        CREATE TABLE sessions (
            run_id text PRIMARY KEY,
            client_name text NOT NULL,
            goal jsonb NOT NULL,
            brief text NOT NULL,
            world jsonb NOT NULL,
            database text NOT NULL,
            state text NOT NULL CHECK (state IN ('open', 'stopped')),
            virtual_now timestamptz NOT NULL,
            tools jsonb,
            problems jsonb,
            started_at timestamptz NOT NULL
        );
        CREATE TABLE contract_answers (
            run_id text NOT NULL,
            tool text NOT NULL,
            key text NOT NULL,
            answer jsonb NOT NULL,
            answered_at timestamptz NOT NULL,
            PRIMARY KEY (run_id, tool, key)
        );
    """)


def downgrade():
    op.execute("DROP TABLE contract_answers, sessions")
