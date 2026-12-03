"""Persist idempotent retry requests and a dedicated worker heartbeat."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261202_03"
down_revision = "20261202_02"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "data_retry_requests",
        sa.Column("request_id", postgresql.UUID(as_uuid=True), primary_key=True),
        *[
            sa.Column(
                name,
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("job_runs.id"),
                nullable=False,
            )
            for name in ("source_job_id", "root_job_id", "job_id")
        ],
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "mode IN ('full','welfare_only')", name="ck_data_retry_mode"
        ),
        sa.UniqueConstraint("job_id"),
    )
    for col in ("source_job_id", "root_job_id"):
        op.create_index(f"ix_data_retry_requests_{col}", "data_retry_requests", [col])
    op.create_table(
        "data_retry_worker",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("worker_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("modes", postgresql.JSONB(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("data_retry_requests")
    op.drop_table("data_retry_worker")
