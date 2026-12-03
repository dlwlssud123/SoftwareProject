"""Append-only human reviews; source quality and publication are never overridden."""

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
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base


class DataQualityReview(Base):
    __tablename__ = "data_quality_reviews"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(recipe_revision_id, food_revision_id, welfare_revision_id) = 1",
            name="ck_quality_one_target",
        ),
        CheckConstraint(
            "status IN ('reviewed', 'needs_correction')", name="ck_quality_status"
        ),
        CheckConstraint("version > 0", name="ck_quality_version"),
        *[
            UniqueConstraint(
                f"{kind}_revision_id", "version", name=f"uq_quality_{kind}_version"
            )
            for kind in ("recipe", "food", "welfare")
        ],
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    recipe_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recipe_revisions.id")
    )
    food_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("food_revisions.id")
    )
    welfare_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("welfare_revisions.id")
    )
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    request_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
