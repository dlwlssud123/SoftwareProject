"""Append-only review notes on immutable source revisions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = "20261202_01"
down_revision = "20261126_01"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("data_quality_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        *[sa.Column(f"{kind}_revision_id", postgresql.UUID(as_uuid=True), sa.ForeignKey(f"{kind}_revisions.id")) for kind in ("recipe", "food", "welfare")],
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("num_nonnulls(recipe_revision_id, food_revision_id, welfare_revision_id) = 1", name="ck_quality_one_target"),
        sa.CheckConstraint("status IN ('reviewed', 'needs_correction')", name="ck_quality_status"),
        sa.CheckConstraint("version > 0", name="ck_quality_version"),
        *[sa.UniqueConstraint(f"{kind}_revision_id", "version", name=f"uq_quality_{kind}_version") for kind in ("recipe", "food", "welfare")],
    )

def downgrade():
    op.drop_table("data_quality_reviews")
