"""Keep structured multi-action results for idempotent retries."""
from alembic import op
import sqlalchemy as sa

revision = "da5b29de74af"
down_revision = "3f27e68c4a1d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("bill_submissions", sa.Column("outcome", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("bill_submissions", "outcome")
