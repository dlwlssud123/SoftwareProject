"""RAG sources: add published EPIS (농정원) recipes; drop seasonal foods an admin review hides.

Since #108 the EPIS Korean recipes are published next to the COOKRCP01 ones (public ID 'epis:N') and
the meal recommendation shows them, but the assistant could not cite them: the view kept only
COOKRCP01 recipes. agetech_data.rag.index now builds 'recipe' chunks for them with source_id 'epis:N'
(the public ID, agetech_data.recipes.contract.build_epis) and the effective row hash the importer stores,
so the loader matches them through this view like any other recipe.

Seasonal foods: since 20261202_02 an admin review can hide one (or a published review stops applying
once the content changes) without touching seasonal_foods.is_published. The app hides those through
app.services.source_review.visible_expression; the view now applies the same rule, so the assistant
stops citing them at once (search joins this view) and the loader skips them. The other sources are
unchanged.

Revision ID: 20261206_01
Revises: 20261202_03
"""

from alembic import op

revision = "20261206_01"
down_revision = "20261202_03"
branch_labels = None
depends_on = None

# Frozen copies of the importer constants (app.jobs.import_*, app.core.recipe_sources,
# agetech_data.*.revision.PROVIDER) — same values as 20261114_03.
RECIPE_PROVIDER = "foodsafetykorea:COOKRCP01"
EPIS_RECIPE_PROVIDER = "epis:TI_RECIPE"
EPIS_PUBLIC_PREFIX = "epis:"
SEASONAL_PROVIDER = "data.go.kr:15168024"
WELFARE = {
    "welfare_central": ("ssis:NationalWelfareInformationsV001", "central_nationwide"),
    "welfare_local": ("ssis:LocalGovernmentWelfareInformations", "local"),
}
# Frozen copy of app.services.source_review.FIELDS["seasonal"] (the reviewed snapshot). A test keeps
# them equal: changing the snapshot fields needs a new view.
SEASONAL_REVIEW_FIELDS = (
    "name",
    "month",
    "terms",
    "image_url",
    "detail",
    "detail_status",
    "official_related_recipes",
    "shopping_search_url",
    "source_url",
    "content_sha256",
    "links_sha256",
    "is_published",
)


def _welfare_select(source_type: str) -> str:
    provider, scope = WELFARE[source_type]
    return f"""
SELECT '{source_type}'::text, w.source_id::text, v.fingerprint::text, v.content_sha256::text
  FROM welfare_services w
  JOIN welfare_revisions v ON v.id = w.active_revision_id AND v.service_id = w.id
 WHERE w.provider = '{provider}' AND w.scope = '{scope}'
   AND w.publication_status = 'published'
   AND v.detail_state = 'ready' AND v.quality_status <> 'hold'"""


def _seasonal_reviewed() -> str:
    # visible_expression: no review row, or a published review of exactly the current content.
    snapshot = ", ".join(f"'{key}', f.{key}" for key in SEASONAL_REVIEW_FIELDS)
    return f"""
   AND (NOT EXISTS (SELECT 1 FROM source_content_reviews r WHERE r.seasonal_id = f.id)
        OR EXISTS (SELECT 1 FROM source_content_reviews r
                    WHERE r.seasonal_id = f.id AND r.status = 'published'
                      AND r.snapshot = jsonb_build_object({snapshot})))"""


def _view(current: bool) -> str:
    epis = (
        f"""
UNION ALL
SELECT 'recipe'::text, ('{EPIS_PUBLIC_PREFIX}' || r.source_id)::text, v.fingerprint::text,
       v.effective_sha256::text
  FROM recipes r
  JOIN recipe_revisions v ON v.id = r.active_revision_id AND v.recipe_id = r.id
 WHERE r.provider = '{EPIS_RECIPE_PROVIDER}' AND v.quality_status <> 'hold'"""
        if current
        else ""
    )
    reviewed = _seasonal_reviewed() if current else ""
    return f"""
CREATE OR REPLACE VIEW rag_source_active (source_type, source_id, record_sha256, row_sha256) AS
{_welfare_select("welfare_central")}
UNION ALL
{_welfare_select("welfare_local")}
UNION ALL
SELECT 'recipe'::text, r.source_id::text, v.fingerprint::text, v.effective_sha256::text
  FROM recipes r
  JOIN recipe_revisions v ON v.id = r.active_revision_id AND v.recipe_id = r.id
 WHERE r.provider = '{RECIPE_PROVIDER}' AND v.quality_status <> 'hold'{epis}
UNION ALL
SELECT 'seasonal'::text, f.source_id::text, f.content_sha256::text, f.content_sha256::text
  FROM seasonal_foods f
 WHERE f.provider = '{SEASONAL_PROVIDER}' AND f.is_published AND f.detail_status = 'ok'{reviewed}"""


def upgrade() -> None:
    op.execute(_view(current=True))


def downgrade() -> None:
    op.execute(_view(current=False))
