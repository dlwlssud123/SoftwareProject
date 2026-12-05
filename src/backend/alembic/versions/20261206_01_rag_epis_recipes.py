"""Let RAG cite published EPIS (농정원) recipes: add them to rag_source_active.

Since #108 the EPIS Korean recipes are published next to the COOKRCP01 ones (public ID 'epis:N') and
the meal recommendation shows them, but the assistant could not cite them: the view kept only
COOKRCP01 recipes. agetech_data.rag.index now builds 'recipe' chunks for them with source_id 'epis:N'
(the public ID, agetech_data.recipes.contract.build_epis) and the effective row hash the importer stores,
so the loader matches them through this view like any other recipe. The rows and columns of the other
sources are unchanged.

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


def _welfare_select(source_type: str) -> str:
    provider, scope = WELFARE[source_type]
    return f"""
SELECT '{source_type}'::text, w.source_id::text, v.fingerprint::text, v.content_sha256::text
  FROM welfare_services w
  JOIN welfare_revisions v ON v.id = w.active_revision_id AND v.service_id = w.id
 WHERE w.provider = '{provider}' AND w.scope = '{scope}'
   AND w.publication_status = 'published'
   AND v.detail_state = 'ready' AND v.quality_status <> 'hold'"""


def _view(with_epis: bool) -> str:
    epis = (
        f"""
UNION ALL
SELECT 'recipe'::text, ('{EPIS_PUBLIC_PREFIX}' || r.source_id)::text, v.fingerprint::text,
       v.effective_sha256::text
  FROM recipes r
  JOIN recipe_revisions v ON v.id = r.active_revision_id AND v.recipe_id = r.id
 WHERE r.provider = '{EPIS_RECIPE_PROVIDER}' AND v.quality_status <> 'hold'"""
        if with_epis
        else ""
    )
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
 WHERE f.provider = '{SEASONAL_PROVIDER}' AND f.is_published AND f.detail_status = 'ok'"""


def upgrade() -> None:
    op.execute(_view(with_epis=True))


def downgrade() -> None:
    op.execute(_view(with_epis=False))
