"""Persist smart billing receipts for safe retries."""

from alembic import op
import sqlalchemy as sa

revision = "c91a6b22d3ef"
down_revision = "0ce20b32c727"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bill_submissions",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("query_hash", sa.String(64), nullable=False),
        sa.Column("reply", sa.String(255), nullable=False),
        sa.Column("create_time", sa.DateTime(), nullable=False, comment="创建时间"),
        sa.Column("update_time", sa.DateTime(), nullable=False, comment="更新时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_bill_submissions_user_id_users"),
        sa.PrimaryKeyConstraint("user_id", "request_id", name="pk_bill_submissions"),
    )


def downgrade() -> None:
    op.drop_table("bill_submissions")
