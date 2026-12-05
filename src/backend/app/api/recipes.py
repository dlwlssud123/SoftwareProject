from typing import Annotated

from agetech_data.nutrition.api import computed_nutrition_block
from agetech_data.recipes.contract import to_api_record
from agetech_data.recipes.validate import check_recipe
from fastapi import APIRouter, Path, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth import DbSession
from app.core.errors import AppError
from app.core.recipe_sources import (
    EPIS_RECIPE_PROVIDER,
    RECIPE_ID_PATTERN,
    RECIPE_PROVIDERS,
    public_recipe_id,
    recipe_identity,
)
from app.models import DataImportRun, Recipe, RecipeComputedNutrition, RecipeRevision
from app.models.recipe_nutrition import DENSITY_COLUMNS
from app.schemas.catalog import (
    Page,
    RecipeDetailResponse,
    RecipeListQuery,
    RecipeListResponse,
    RecipeRecord,
)
from app.schemas.common import ErrorResponse, build_meta
from app.services.recipe_suitability import (
    familiar_home_meal,
    meal_priority,
    recipe_group,
)

router = APIRouter(
    prefix="/recipes",
    tags=["recipes"],
    responses={code: {"model": ErrorResponse} for code in (422, 503)},
)


def active_recipes():
    return (
        select(Recipe, RecipeRevision, DataImportRun.inputs, RecipeComputedNutrition)
        .join(RecipeRevision, Recipe.active_revision_id == RecipeRevision.id)
        .join(DataImportRun, RecipeRevision.import_run_id == DataImportRun.id)
        # The active revision's computed nutrition, the same row the
        # recipe_nutrition_active view gives (one per revision); None before mapping.
        .outerjoin(
            RecipeComputedNutrition,
            RecipeComputedNutrition.recipe_revision_id == RecipeRevision.id,
        )
        .where(
            Recipe.provider.in_(RECIPE_PROVIDERS),
            RecipeRevision.quality_status != "hold",
        )
    )


COMPUTED_FIELDS = (
    "computed",
    "computed_missing",
    "coverage",
    "complete",
    "mapper_version",
    *DENSITY_COLUMNS,
)


def recipe_record(
    recipe: Recipe,
    revision: RecipeRevision,
    inputs: dict,
    computed: RecipeComputedNutrition | None = None,
) -> RecipeRecord:
    dataset = "epis_recipes" if recipe.provider == EPIS_RECIPE_PROVIDER else "recipes"
    source_meta = inputs.get(dataset, {}).get("meta", {})
    checked = check_recipe(revision.effective)
    data = to_api_record(checked, revision.effective, source_meta)
    data["source"].update(
        provider=recipe.provider,
        source_id=recipe.source_id,
        raw_sha256=revision.raw_sha256,
        revision_id=revision.id,
    )
    data["recipe_id"] = public_recipe_id(recipe.provider, recipe.source_id)
    if recipe.provider == EPIS_RECIPE_PROVIDER:
        data["source"]["service"] = "EPIS_RECIPE"
        data["preparation"] = {
            key: revision.effective.get("EPIS_META", {}).get(key)
            for key in ("cooking_minutes", "difficulty", "cuisine")
        }
    data["quality"]["status"] = revision.quality_status
    if computed is not None:
        data["computed_nutrition"] = computed_nutrition_block(
            {field: getattr(computed, field) for field in COMPUTED_FIELDS},
            data["nutrition"]["ingredient_servings"],
        )
    return RecipeRecord.model_validate(data)


def matches_allergies(record: RecipeRecord, excluded: set[str]) -> bool:
    allergens = record.allergens
    possible = {d.allergen for d in allergens.detected}
    possible.update(a for item in allergens.needs_check for a in item.candidates)
    possible.update(allergens.not_determinable)
    return allergens.complete and not excluded.intersection(possible)


def _unavailable() -> AppError:
    return AppError(
        503, "DATABASE_UNAVAILABLE", "레시피를 잠시 불러올 수 없습니다.", retryable=True
    )


@router.get("", response_model=RecipeListResponse)
def list_recipes(
    request: Request, query: Annotated[RecipeListQuery, Query()], db: DbSession
):
    stmt = active_recipes()
    if query.q:
        stmt = stmt.where(RecipeRevision.name.icontains(query.q, autoescape=True))
    if query.category:
        stmt = stmt.where(RecipeRevision.category == query.category)
    if query.cooking_method:
        stmt = stmt.where(RecipeRevision.method == query.cooking_method)
    ordered = stmt.order_by(Recipe.source_id, Recipe.provider)
    try:
        if query.exclude_allergens or query.meal_group or query.meal_time:
            excluded = set(query.exclude_allergens)
            matches = [
                record
                for row in db.execute(ordered)
                if (record := recipe_record(*row))
                and (not excluded or matches_allergies(record, excluded))
                and (not query.meal_group or recipe_group(record) == query.meal_group)
            ]
            if query.meal_time:
                matches.sort(
                    key=lambda record: (
                        meal_priority(record, query.meal_time),
                        not familiar_home_meal(record),
                        record.name,
                        record.recipe_id,
                    )
                )
            total = len(matches)
            items = matches[query.offset : query.offset + query.limit]
        else:
            total = db.scalar(select(func.count()).select_from(stmt.subquery()))
            items = [
                recipe_record(*row)
                for row in db.execute(ordered.offset(query.offset).limit(query.limit))
            ]
    except SQLAlchemyError:
        raise _unavailable() from None
    return RecipeListResponse(
        data=Page(items=items, limit=query.limit, offset=query.offset, total=total),
        meta=build_meta(request),
    )


@router.get(
    "/{recipe_id}",
    response_model=RecipeDetailResponse,
    responses={404: {"model": ErrorResponse}},
)
def get_recipe(
    request: Request,
    recipe_id: Annotated[str, Path(pattern=RECIPE_ID_PATTERN, max_length=64)],
    db: DbSession,
):
    provider, source_id = recipe_identity(recipe_id)
    try:
        row = db.execute(
            active_recipes().where(
                Recipe.provider == provider, Recipe.source_id == source_id
            )
        ).one_or_none()
    except SQLAlchemyError:
        raise _unavailable() from None
    if row is None:
        raise AppError(404, "RECIPE_NOT_FOUND", "레시피를 찾을 수 없습니다.")
    return RecipeDetailResponse(data=recipe_record(*row), meta=build_meta(request))
