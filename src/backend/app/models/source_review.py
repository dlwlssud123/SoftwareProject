"""Editorial decisions are separate from imported publication eligibility."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base


class SourceContentReview(Base):
    __tablename__ = "source_content_reviews"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(facility_id, seasonal_id) = 1", name="ck_source_review_target"
        ),
        CheckConstraint(
            "status IN ('review','approved','published','rejected','hidden')",
            name="ck_source_review_status",
        ),
        CheckConstraint("version > 0", name="ck_source_review_version"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    facility_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("meal_facilities.id"), unique=True
    )
    seasonal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("seasonal_foods.id"), unique=True
    )
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SourceReviewEvent(Base):
    __tablename__ = "source_review_events"
    __table_args__ = (
        UniqueConstraint("review_id", "version", name="uq_source_review_event_version"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    review_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_content_reviews.id"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    before_state: Mapped[dict | None] = mapped_column(JSONB)
    after_state: Mapped[dict] = mapped_column(JSONB)
    request_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
