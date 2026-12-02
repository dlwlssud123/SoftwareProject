"""Preserve imported source eligibility and add independent editorial decisions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision="20261202_02"
down_revision="20261202_01"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("source_content_reviews",
        sa.Column("id",postgresql.UUID(as_uuid=True),primary_key=True),
        sa.Column("facility_id",postgresql.UUID(as_uuid=True),sa.ForeignKey("meal_facilities.id"),unique=True),
        sa.Column("seasonal_id",postgresql.UUID(as_uuid=True),sa.ForeignKey("seasonal_foods.id"),unique=True),
        sa.Column("version",sa.Integer(),nullable=False),sa.Column("status",sa.String(16),nullable=False),
        sa.Column("snapshot",postgresql.JSONB(),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.CheckConstraint("num_nonnulls(facility_id, seasonal_id) = 1",name="ck_source_review_target"),
        sa.CheckConstraint("status IN ('review','approved','published','rejected','hidden')",name="ck_source_review_status"),
        sa.CheckConstraint("version > 0",name="ck_source_review_version"),
    )
    op.create_table("source_review_events",
        sa.Column("id",postgresql.UUID(as_uuid=True),primary_key=True),
        sa.Column("review_id",postgresql.UUID(as_uuid=True),sa.ForeignKey("source_content_reviews.id"),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),sa.Column("action",sa.String(24),nullable=False),
        sa.Column("actor_id",postgresql.UUID(as_uuid=True),sa.ForeignKey("users.id",ondelete="SET NULL")),
        sa.Column("note",sa.Text()),sa.Column("before_state",postgresql.JSONB()),sa.Column("after_state",postgresql.JSONB(),nullable=False),
        sa.Column("request_id",postgresql.UUID(as_uuid=True),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint("review_id","version",name="uq_source_review_event_version"),
    )
    op.create_index("ix_source_review_events_review_id","source_review_events",["review_id"])

def downgrade():
    op.drop_table("source_review_events")
    op.drop_table("source_content_reviews")
