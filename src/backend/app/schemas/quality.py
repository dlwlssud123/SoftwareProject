from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, JsonValue, StringConstraints

from app.schemas.catalog import ContractModel, PageQuery

QualityKind = Literal["recipe", "food", "welfare"]
ReviewStatus = Literal["reviewed", "needs_correction"]


class QualityQuery(PageQuery):
    kind: QualityKind = "recipe"
    issues_only: bool = True
    review_status: Literal["pending", "reviewed", "needs_correction"] | None = None


class QualityReviewRecord(ContractModel):
    id: UUID
    version: int
    status: ReviewStatus
    note: str
    actor_id: UUID | None
    created_at: AwareDatetime


class QualityItem(ContractModel):
    kind: QualityKind
    id: UUID
    revision_id: UUID
    title: str
    provider: str
    source_id: str
    quality_status: str
    issues: list[JsonValue]
    review: QualityReviewRecord | None


class QualityDetail(QualityItem):
    content: dict[str, JsonValue]


class QualityCommand(ContractModel):
    expected_revision_id: UUID
    expected_review_version: int = Field(ge=0)
    status: ReviewStatus
    note: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


class QualityHistoryQuery(PageQuery):
    revision_id: UUID
