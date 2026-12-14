"""Store planning results in the same transaction as draft revisions."""

import sqlalchemy as sa
from alembic import op

revision = "3f27e68c4a1d"
down_revision = "7e4c63a905bd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "planning_submissions",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("query_hash", sa.String(64), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("create_time", sa.DateTime(), nullable=False, comment="创建时间"),
        sa.Column("update_time", sa.DateTime(), nullable=False, comment="更新时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_planning_submissions_user_id_users",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "request_id", name="pk_planning_submissions"),
    )


def downgrade() -> None:
    op.drop_table("planning_submissions")
