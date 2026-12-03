from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, JsonValue, StringConstraints, model_validator

from app.schemas.catalog import ContractModel, PageQuery

SourceKind = Literal["facility", "seasonal"]
SourceStatus = Literal[
    "inherited", "review", "approved", "published", "rejected", "hidden"
]
SourceAction = Literal["submit", "approve", "reject", "publish", "unpublish"]


class SourceReviewQuery(PageQuery):
    kind: SourceKind = "facility"
    status: SourceStatus | None = None


class SourceItem(ContractModel):
    kind: SourceKind
    id: UUID
    name: str
    source_url: str
    checked_on: str
    fingerprint: str
    version: int
    status: SourceStatus
    source_eligible: bool
    is_published: bool
    needs_review: bool


class SourceDetail(SourceItem):
    content: dict[str, JsonValue]
    actions: list[SourceAction]


class SourceCommand(ContractModel):
    action: SourceAction
    expected_version: int = Field(ge=0)
    expected_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None
    ) = None

    @model_validator(mode="after")
    def reason_required(self):
        if self.action in ("reject", "unpublish") and not self.note:
            raise ValueError("A reason is required")
        return self


class SourceAudit(ContractModel):
    id: UUID
    version: int
    action: str
    actor_id: UUID | None
    note: str | None
    before_state: dict[str, JsonValue] | None
    after_state: dict[str, JsonValue]
    created_at: AwareDatetime
