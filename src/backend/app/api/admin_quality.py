from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import and_, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth import AdminAuth, DbSession
from app.core.errors import AppError
from app.models import (
    DataQualityReview,
    Food,
    FoodRevision,
    Recipe,
    RecipeIngredient,
    RecipeRevision,
    RecipeStep,
    WelfareRevision,
    WelfareService,
)
from app.schemas.catalog import Page
from app.schemas.common import ErrorResponse, SuccessResponse, build_meta
from app.schemas.quality import (
    QualityCommand,
    QualityDetail,
    QualityHistoryQuery,
    QualityItem,
    QualityKind,
    QualityQuery,
    QualityReviewRecord,
)

router = APIRouter(
    prefix="/admin/data-quality",
    tags=["admin"],
    responses={
        code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)
    },
)
MODELS = {
    "recipe": (Recipe, RecipeRevision),
    "food": (Food, FoodRevision),
    "welfare": (WelfareService, WelfareRevision),
}


def unavailable():
    return AppError(
        503,
        "QUALITY_UNAVAILABLE",
        "품질 검토를 처리하지 못했어요. 다시 조회해 주세요.",
        retryable=True,
    )


def column(kind):
    return getattr(DataQualityReview, f"{kind}_revision_id")


def latest(db, kind, revision_id):
    return db.scalar(
        select(DataQualityReview)
        .where(column(kind) == revision_id)
        .order_by(DataQualityReview.version.desc())
        .limit(1)
    )


def item(kind, entity, revision, review, *, detail=False, db=None):
    issues = revision.quality_flags if kind == "food" else revision.issues
    values = dict(
        kind=kind,
        id=entity.id,
        revision_id=revision.id,
        title=revision.title if kind == "welfare" else revision.name,
        provider=entity.provider,
        source_id=entity.food_code if kind == "food" else entity.source_id,
        quality_status=("flagged" if issues else "ok")
        if kind == "food"
        else revision.quality_status,
        issues=issues,
        review=QualityReviewRecord.model_validate(review, from_attributes=True)
        if review
        else None,
    )
    if not detail:
        return QualityItem(**values)
    if kind == "recipe":
        content = dict(
            method=revision.method,
            category=revision.category,
            nutrition_basis=revision.nutrition_basis,
            source_weight_text=revision.source_weight_text,
            missing_step_nos=revision.missing_step_nos,
            corrections=revision.corrections,
            steps=[
                {"source_no": step.source_no, "text": step.text_clean}
                for step in db.scalars(
                    select(RecipeStep)
                    .where(RecipeStep.recipe_revision_id == revision.id)
                    .order_by(RecipeStep.source_no)
                )
            ],
            ingredients=[
                {
                    "name": ingredient.name,
                    "amount_text": ingredient.amount_text,
                    "unit": ingredient.unit,
                    "raw_item": ingredient.raw_item,
                }
                for ingredient in db.scalars(
                    select(RecipeIngredient)
                    .where(RecipeIngredient.recipe_revision_id == revision.id)
                    .order_by(RecipeIngredient.order_no)
                )
            ],
            source_nutrition={
                key: str(getattr(revision, key))
                if getattr(revision, key) is not None
                else None
                for key in (
                    "source_energy_kcal",
                    "source_carbohydrate_g",
                    "source_protein_g",
                    "source_fat_g",
                    "source_sodium_mg",
                )
            },
        )
    elif kind == "food":
        content = dict(
            basis_text=revision.basis_text,
            basis_unit=revision.basis_unit,
            nutrients=revision.nutrients,
        )
    else:
        content = dict(
            summary=revision.summary,
            target_text=revision.target_text,
            selection_text=revision.selection_text,
            benefit_text=revision.benefit_text,
            source_url=revision.source_url,
            detail_state=revision.detail_state,
            publication_status=entity.publication_status,
            application=revision.application,
            contacts=revision.contacts,
        )
    return QualityDetail(**values, content=content)


def current(db, kind, entity_id, *, lock=False):
    entity_model, revision_model = MODELS[kind]
    stmt = select(entity_model).where(entity_model.id == entity_id)
    entity = db.scalar(stmt.with_for_update() if lock else stmt)
    revision = (
        db.get(revision_model, entity.active_revision_id)
        if entity and entity.active_revision_id
        else None
    )
    if revision is None:
        raise AppError(404, "QUALITY_NOT_FOUND", "현재 자료를 찾을 수 없어요.")
    return entity, revision


@router.get("", response_model=SuccessResponse[Page[QualityItem]])
def list_quality(
    request: Request,
    query: Annotated[QualityQuery, Query()],
    auth: AdminAuth,
    db: DbSession,
):
    entity, revision = MODELS[query.kind]
    col = column(query.kind)
    newest = (
        select(func.max(DataQualityReview.version))
        .where(col == revision.id)
        .correlate(revision)
        .scalar_subquery()
    )
    stmt = (
        select(entity, revision, DataQualityReview)
        .join(revision, entity.active_revision_id == revision.id)
        .outerjoin(
            DataQualityReview,
            and_(col == revision.id, DataQualityReview.version == newest),
        )
    )
    title = revision.title if query.kind == "welfare" else revision.name
    issues = revision.quality_flags if query.kind == "food" else revision.issues
    if query.issues_only:
        condition = func.jsonb_array_length(issues) > 0
        if query.kind != "food":
            condition = condition | (revision.quality_status != "ok")
        stmt = stmt.where(condition)
    if query.q:
        stmt = stmt.where(title.icontains(query.q, autoescape=True))
    if query.review_status == "pending":
        stmt = stmt.where(DataQualityReview.id.is_(None))
    elif query.review_status:
        stmt = stmt.where(DataQualityReview.status == query.review_status)
    try:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.execute(
            stmt.order_by(title, entity.id).offset(query.offset).limit(query.limit)
        ).all()
        return SuccessResponse(
            data=Page(
                items=[item(query.kind, *row) for row in rows],
                total=total,
                offset=query.offset,
                limit=query.limit,
            ),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None


@router.get("/{kind}/{entity_id}", response_model=SuccessResponse[QualityDetail])
def detail_quality(
    kind: QualityKind, entity_id: UUID, request: Request, auth: AdminAuth, db: DbSession
):
    try:
        entity, revision = current(db, kind, entity_id)
        return SuccessResponse(
            data=item(
                kind,
                entity,
                revision,
                latest(db, kind, revision.id),
                detail=True,
                db=db,
            ),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None


@router.post(
    "/{kind}/{entity_id}/reviews",
    response_model=SuccessResponse[QualityDetail],
    status_code=201,
)
def review_quality(
    kind: QualityKind,
    entity_id: UUID,
    body: QualityCommand,
    request: Request,
    auth: AdminAuth,
    db: DbSession,
):
    try:
        entity, revision = current(db, kind, entity_id, lock=True)
        previous = latest(db, kind, revision.id)
        if body.expected_revision_id != revision.id or body.expected_review_version != (
            previous.version if previous else 0
        ):
            raise AppError(
                409,
                "QUALITY_CHANGED",
                "자료나 검토 결과가 바뀌었어요. 최신 내용을 확인해 주세요.",
            )
        review = DataQualityReview(
            **{f"{kind}_revision_id": revision.id},
            version=body.expected_review_version + 1,
            status=body.status,
            note=body.note,
            actor_id=auth.user.id,
            request_id=UUID(request.state.request_id),
        )
        db.add(review)
        db.flush()
        result = item(kind, entity, revision, review, detail=True, db=db)
        db.commit()
        return SuccessResponse(data=result, meta=build_meta(request))
    except SQLAlchemyError:
        db.rollback()
        raise unavailable() from None


@router.get(
    "/{kind}/{entity_id}/reviews",
    response_model=SuccessResponse[Page[QualityReviewRecord]],
)
def review_history(
    kind: QualityKind,
    entity_id: UUID,
    request: Request,
    query: Annotated[QualityHistoryQuery, Query()],
    auth: AdminAuth,
    db: DbSession,
):
    try:
        _, revision = current(db, kind, entity_id)
        if revision.id != query.revision_id:
            raise AppError(
                409,
                "QUALITY_CHANGED",
                "자료가 갱신됐어요. 최신 자료를 다시 조회해 주세요.",
            )
        stmt = select(DataQualityReview).where(column(kind) == revision.id)
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(
            stmt.order_by(DataQualityReview.version.desc())
            .offset(query.offset)
            .limit(query.limit)
        ).all()
        return SuccessResponse(
            data=Page(
                items=[
                    QualityReviewRecord.model_validate(row, from_attributes=True)
                    for row in rows
                ],
                total=total,
                offset=query.offset,
                limit=query.limit,
            ),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None
