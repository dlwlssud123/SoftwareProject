from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints

from app.schemas.catalog import ContractModel
from app.schemas.content import DataJobRecord

RetryMode = Literal["full", "welfare_only"]


class RetryCommand(ContractModel):
    request_id: UUID
    mode: RetryMode
    note: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None
    ) = None


class RetryOptions(ContractModel):
    enabled: bool
    worker_online: bool
    busy: bool
    modes: list[RetryMode]
    retryable_steps: list[str] = Field(default_factory=list)
    steps_by_mode: dict[RetryMode, list[str]] = Field(default_factory=dict)
    message: str


class RetryReceipt(ContractModel):
    request_id: UUID
    source_job_id: UUID
    root_job_id: UUID
    mode: RetryMode
    note: str | None
    actor_id: UUID | None
    created_at: AwareDatetime
    job: DataJobRecord
