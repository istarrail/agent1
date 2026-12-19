from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class BillSubmission(Base):
    __tablename__ = "bill_submissions"
    id = None

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    query_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    reply: Mapped[str] = mapped_column(String(255), nullable=False)
    outcome: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
