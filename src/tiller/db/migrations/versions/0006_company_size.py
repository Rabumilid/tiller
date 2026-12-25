"""How many people work at a company, for an owner who decides first about small ones."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade():
    op.add_column("prospects", sa.Column("company_size", sa.Integer))


def downgrade():
    op.drop_column("prospects", "company_size")
