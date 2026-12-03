from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from agetech_data.textutil import sha256_json
from sqlalchemy import String, and_, cast, exists, func, or_, select

from app.models import (
    MealFacility,
    SeasonalFood,
    SourceContentReview,
    SourceReviewEvent,
)

MODELS = {"facility": MealFacility, "seasonal": SeasonalFood}
FIELDS = {
    "facility": (
        "name",
        "sido",
        "sigungu",
        "address",
        "latitude",
        "longitude",
        "eligibility_text",
        "hours_text",
        "contact_text",
        "source_url",
        "reference_date",
        "quality_flags",
        "normalized",
        "content_sha256",
        "is_published",
    ),
    "seasonal": (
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
    ),
}
TEXT_FIELDS = {"latitude", "longitude", "reference_date"}


def snapshot(kind, row):
    return {
        key: format(value, ".5f")
        if isinstance(value := getattr(row, key), Decimal)
        else value.isoformat()
        if isinstance(value, date)
        else value
        for key in FIELDS[kind]
    }


def fingerprint(kind, row):
    return sha256_json(snapshot(kind, row))


def review_column(kind):
    return (
        SourceContentReview.facility_id
        if kind == "facility"
        else SourceContentReview.seasonal_id
    )


def snapshot_expression(kind, model):
    args = []
    for key in FIELDS[kind]:
        value = getattr(model, key)
        args.extend(
            (cast(key, String), cast(value, String) if key in TEXT_FIELDS else value)
        )
    return func.jsonb_build_object(*args)


def visible_expression(kind, model):
    target = review_column(kind) == model.id
    managed = exists(select(SourceContentReview.id).where(target)).correlate(model)
    published = exists(
        select(SourceContentReview.id).where(
            target,
            SourceContentReview.status == "published",
            SourceContentReview.snapshot == snapshot_expression(kind, model),
        )
    ).correlate(model)
    return and_(model.is_published.is_(True), or_(~managed, published))


def current_review(db, kind, row_id):
    return db.scalar(select(SourceContentReview).where(review_column(kind) == row_id))


def visible(db, kind, row):
    if not row.is_published:
        return False
    review = current_review(db, kind, row.id)
    return review is None or (
        review.status == "published" and review.snapshot == snapshot(kind, row)
    )


def state(review):
    return dict(
        version=review.version,
        status=review.status,
        fingerprint=sha256_json(review.snapshot),
    )


def audit(db, review, action, before, *, actor_id=None, note=None, request_id=None):
    db.add(
        SourceReviewEvent(
            review_id=review.id,
            version=review.version,
            action=action,
            actor_id=actor_id,
            note=note,
            before_state=before,
            after_state=state(review),
            request_id=request_id or uuid4(),
        )
    )


def invalidate_after_import(db, kind, row):
    # Importers hold the same parent-row lock as admin writes. Metadata-only checks do not reset review.
    review = current_review(db, kind, row.id)
    if review is None or review.snapshot == snapshot(kind, row):
        return
    before = state(review)
    review.snapshot = snapshot(kind, row)
    review.version += 1
    if review.status in ("review", "approved", "published"):
        review.status = "review"
    review.updated_at = datetime.now(UTC)
    audit(db, review, "source_refresh", before)
