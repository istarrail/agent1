"""Store versioned planning constraints per user."""

import sqlalchemy as sa
from alembic import op

revision = "7e4c63a905bd"
down_revision = "c91a6b22d3ef"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "planning_drafts",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("thread_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("constraints", sa.JSON(), nullable=False),
        sa.Column("create_time", sa.DateTime(), nullable=False, comment="创建时间"),
        sa.Column("update_time", sa.DateTime(), nullable=False, comment="更新时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_planning_drafts_user_id_users",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "thread_id", name="pk_planning_drafts"),
    )


def downgrade() -> None:
    op.drop_table("planning_drafts")
