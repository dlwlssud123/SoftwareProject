"""Durable, idempotent administrator requests; original failed runs stay unchanged."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.base import Base


class DataRetryRequest(Base):
    __tablename__ = "data_retry_requests"
    __table_args__ = (
        CheckConstraint("mode IN ('full','welfare_only')", name="ck_data_retry_mode"),
    )
    request_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    source_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_runs.id"), index=True
    )
    root_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_runs.id"), index=True
    )
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("job_runs.id"), unique=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    mode: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DataRetryWorker(Base):
    __tablename__ = "data_retry_worker"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    worker_id: Mapped[uuid.UUID]
    modes: Mapped[list] = mapped_column(JSONB)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
