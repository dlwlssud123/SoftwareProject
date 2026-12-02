from datetime import UTC, datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth import AdminAuth, DbSession
from app.core.errors import AppError
from app.models import (
    RecipeRevision,
    SeasonalRecipeLink,
    SourceContentReview,
    SourceReviewEvent,
)
from app.schemas.catalog import Page, PageQuery
from app.schemas.common import ErrorResponse, SuccessResponse, build_meta
from app.schemas.source_review import (
    SourceAudit,
    SourceCommand,
    SourceDetail,
    SourceItem,
    SourceKind,
    SourceReviewQuery,
)
from app.services.content_catalog import facility_candidates
from app.services.source_review import (
    MODELS,
    audit,
    current_review,
    fingerprint,
    review_column,
    snapshot,
    state,
)

router = APIRouter(
    prefix="/admin/source-contents",
    tags=["admin"],
    responses={c: {"model": ErrorResponse} for c in (401, 403, 404, 409, 422, 503)},
)


def unavailable():
    return AppError(
        503,
        "SOURCE_REVIEW_UNAVAILABLE",
        "자료 검수를 처리하지 못했어요. 최신 내용을 다시 조회해 주세요.",
        retryable=True,
    )


def eligible(kind, row):
    if not row.is_published:
        return False
    if kind == "facility":
        return bool(
            facility_candidates(
                [row], datetime.now(timezone(timedelta(hours=9))).date()
            )
        )
    return row.detail_status == "ok"


def actions(kind, row, review):
    result = []
    status = review.status if review else "inherited"
    matches = review is not None and review.snapshot == snapshot(kind, row)
    if status != "review" or not matches:
        result.append("submit")
    if status == "review" and matches:
        if eligible(kind, row):
            result.append("approve")
        result.append("reject")
    if status == "approved" and matches and eligible(kind, row):
        result.append("publish")
    if status != "hidden":
        result.append("unpublish")
    return result


def record(db, kind, row, review, *, detail=False):
    content = snapshot(kind, row)
    values = dict(
        kind=kind,
        id=row.id,
        name=row.name,
        source_url=row.source_url,
        checked_on=row.checked_on.isoformat(),
        fingerprint=fingerprint(kind, row),
        version=review.version if review else 0,
        status=review.status if review else "inherited",
        source_eligible=eligible(kind, row),
        is_published=eligible(kind, row)
        and (
            review is None
            or (review.status == "published" and review.snapshot == content)
        ),
        needs_review=review is not None and review.snapshot != content,
    )
    if not detail:
        return SourceItem(**values)
    if kind == "facility":
        content = {
            k: v
            for k, v in content.items()
            if k not in ("normalized", "content_sha256", "is_published")
        }
    else:
        content = {
            k: v
            for k, v in content.items()
            if k not in ("content_sha256", "links_sha256", "is_published")
        }
    if kind == "seasonal":
        content["linked_recipe_names"] = list(
            db.scalars(
                select(RecipeRevision.name)
                .join(
                    SeasonalRecipeLink,
                    SeasonalRecipeLink.recipe_revision_id == RecipeRevision.id,
                )
                .where(SeasonalRecipeLink.seasonal_food_id == row.id)
                .order_by(RecipeRevision.name, RecipeRevision.id)
            )
        )
    return SourceDetail(**values, content=content, actions=actions(kind, row, review))


def target(db, kind, key, *, lock=False):
    model = MODELS[kind]
    query = select(model).where(model.id == key)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise AppError(404, "SOURCE_NOT_FOUND", "검수할 자료를 찾을 수 없어요.")
    return row


@router.get("", response_model=SuccessResponse[Page[SourceItem]])
def list_sources(
    request: Request,
    query: Annotated[SourceReviewQuery, Query()],
    auth: AdminAuth,
    db: DbSession,
):
    model = MODELS[query.kind]
    stmt = select(model, SourceContentReview).outerjoin(
        SourceContentReview, review_column(query.kind) == model.id
    )
    if query.q:
        stmt = stmt.where(model.name.icontains(query.q, autoescape=True))
    if query.status == "inherited":
        stmt = stmt.where(SourceContentReview.id.is_(None))
    elif query.status:
        stmt = stmt.where(SourceContentReview.status == query.status)
    try:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.execute(
            stmt.order_by(model.name, model.id).offset(query.offset).limit(query.limit)
        ).all()
        return SuccessResponse(
            data=Page(
                items=[record(db, query.kind, row, review) for row, review in rows],
                total=total,
                offset=query.offset,
                limit=query.limit,
            ),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None


@router.get("/{kind}/{key}", response_model=SuccessResponse[SourceDetail])
def detail_source(
    kind: SourceKind, key: UUID, request: Request, auth: AdminAuth, db: DbSession
):
    try:
        row = target(db, kind, key)
        return SuccessResponse(
            data=record(db, kind, row, current_review(db, kind, key), detail=True),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None


@router.post("/{kind}/{key}/actions", response_model=SuccessResponse[SourceDetail])
def act_source(
    kind: SourceKind,
    key: UUID,
    body: SourceCommand,
    request: Request,
    auth: AdminAuth,
    db: DbSession,
):
    try:
        row = target(db, kind, key, lock=True)
        review = current_review(db, kind, key)
        if body.expected_version != (
            review.version if review else 0
        ) or body.expected_fingerprint != fingerprint(kind, row):
            raise AppError(
                409,
                "SOURCE_CHANGED",
                "수집 내용이나 검수가 바뀌었어요. 최신 내용을 확인해 주세요.",
            )
        if body.action not in actions(kind, row, review):
            raise AppError(
                409,
                "SOURCE_ACTION_INVALID",
                "현재 상태에서는 처리할 수 없어요. 검수 상태와 원천 공개 조건을 확인해 주세요.",
            )
        before = state(review) if review else None
        if review is None:
            review = SourceContentReview(id=uuid4(), **{f"{kind}_id": row.id})
            db.add(review)
        review.version = body.expected_version + 1
        review.status = {
            "submit": "review",
            "approve": "approved",
            "reject": "rejected",
            "publish": "published",
            "unpublish": "hidden",
        }[body.action]
        review.snapshot = snapshot(kind, row)
        review.updated_at = datetime.now(UTC)
        # Establish the parent row before its audit event; both remain in one transaction.
        db.flush()
        audit(
            db,
            review,
            body.action,
            before,
            actor_id=auth.user.id,
            note=body.note,
            request_id=UUID(request.state.request_id),
        )
        db.flush()
        result = record(db, kind, row, review, detail=True)
        db.commit()
        return SuccessResponse(data=result, meta=build_meta(request))
    except SQLAlchemyError:
        db.rollback()
        raise unavailable() from None


@router.get("/{kind}/{key}/audit", response_model=SuccessResponse[Page[SourceAudit]])
def source_history(
    kind: SourceKind,
    key: UUID,
    request: Request,
    query: Annotated[PageQuery, Query()],
    auth: AdminAuth,
    db: DbSession,
):
    try:
        target(db, kind, key)
        review = current_review(db, kind, key)
        stmt = select(SourceReviewEvent).where(
            SourceReviewEvent.review_id == (review.id if review else None)
        )
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(
            stmt.order_by(SourceReviewEvent.version.desc())
            .offset(query.offset)
            .limit(query.limit)
        ).all()
        return SuccessResponse(
            data=Page(
                items=[
                    SourceAudit.model_validate(event, from_attributes=True)
                    for event in rows
                ],
                total=total,
                offset=query.offset,
                limit=query.limit,
            ),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None
