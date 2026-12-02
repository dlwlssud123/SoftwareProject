from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.auth import AdminAuth, DbSession
from app.core.errors import AppError
from app.jobs.daily_refresh import KIND
from app.models import DataRetryRequest, JobRun
from app.schemas.catalog import Page, PageQuery
from app.schemas.common import ErrorResponse, SuccessResponse, build_meta
from app.schemas.content import DataJobRecord
from app.schemas.data_retry import RetryCommand, RetryOptions, RetryReceipt
from app.services.data_retry import (
    QUEUE_LOCK,
    RETRY_STEPS,
    STEPS_BY_MODE,
    digest,
    options,
)

router = APIRouter(
    prefix="/admin/data-jobs",
    tags=["admin"],
    responses={
        code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)
    },
)


def unavailable():
    return AppError(
        503,
        "DATA_RETRY_UNAVAILABLE",
        "수집 재시도를 확인하지 못했어요. 처리 결과를 다시 조회해 주세요.",
        retryable=True,
    )


def conflict(message):
    return AppError(409, "DATA_RETRY_CONFLICT", message)


def receipt(db, row):
    job = db.get(JobRun, row.job_id)
    if job is None or job.user_id is not None or job.kind != KIND:
        raise unavailable()
    return RetryReceipt(
        request_id=row.request_id,
        source_job_id=row.source_job_id,
        root_job_id=row.root_job_id,
        mode=row.mode,
        note=row.note,
        actor_id=row.actor_id,
        created_at=row.created_at,
        job=DataJobRecord.model_validate(job, from_attributes=True),
    )


@router.get("/retry-options", response_model=SuccessResponse[RetryOptions])
def retry_options(request: Request, auth: AdminAuth, db: DbSession):
    try:
        return SuccessResponse(data=options(db), meta=build_meta(request))
    except SQLAlchemyError:
        raise unavailable() from None


@router.get(
    "/retry-requests/{request_id}", response_model=SuccessResponse[RetryReceipt]
)
def read_retry(request_id: UUID, request: Request, auth: AdminAuth, db: DbSession):
    try:
        row = db.get(DataRetryRequest, request_id)
        if row is None:
            raise AppError(
                404, "DATA_RETRY_NOT_FOUND", "이 요청의 재시도 기록이 없어요."
            )
        return SuccessResponse(data=receipt(db, row), meta=build_meta(request))
    except SQLAlchemyError:
        raise unavailable() from None


@router.get("/{job_id}/retries", response_model=SuccessResponse[Page[RetryReceipt]])
def retry_history(
    job_id: UUID,
    request: Request,
    query: Annotated[PageQuery, Query()],
    auth: AdminAuth,
    db: DbSession,
):
    try:
        source = db.get(JobRun, job_id)
        if source is None or source.kind != KIND or source.user_id is not None:
            raise AppError(
                404, "DATA_JOB_NOT_FOUND", "공공데이터 수집 작업을 찾을 수 없어요."
            )
        parent = db.scalar(
            select(DataRetryRequest).where(DataRetryRequest.job_id == job_id)
        )
        root = parent.root_job_id if parent else job_id
        stmt = select(DataRetryRequest).where(DataRetryRequest.root_job_id == root)
        count = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(
            stmt.order_by(
                DataRetryRequest.created_at.desc(), DataRetryRequest.request_id
            )
            .offset(query.offset)
            .limit(query.limit)
        ).all()
        return SuccessResponse(
            data=Page(
                items=[receipt(db, row) for row in rows],
                total=count,
                offset=query.offset,
                limit=query.limit,
            ),
            meta=build_meta(request),
        )
    except SQLAlchemyError:
        raise unavailable() from None


@router.post(
    "/{job_id}/retry", response_model=SuccessResponse[RetryReceipt], status_code=201
)
def request_retry(
    job_id: UUID,
    body: RetryCommand,
    request: Request,
    response: Response,
    auth: AdminAuth,
    db: DbSession,
):
    try:
        # Serialize enqueue decisions without waiting behind another administrator.
        if not db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": QUEUE_LOCK}
        ):
            raise conflict(
                "다른 재시도 요청을 확인 중입니다. 잠시 후 다시 조회해 주세요."
            )
        previous = db.get(DataRetryRequest, body.request_id)
        payload_hash = digest(job_id, body)
        if previous is not None:
            if previous.payload_sha256 != payload_hash:
                raise conflict("같은 요청 번호로 다른 재시도를 보낼 수 없어요.")
            response.status_code = 200
            return SuccessResponse(data=receipt(db, previous), meta=build_meta(request))
        source = db.scalar(
            select(JobRun)
            .where(JobRun.id == job_id, JobRun.kind == KIND, JobRun.user_id.is_(None))
            .with_for_update()
        )
        if source is None:
            raise AppError(
                404, "DATA_JOB_NOT_FOUND", "공공데이터 수집 작업을 찾을 수 없어요."
            )
        if source.status != "failed" or source.error_code not in RETRY_STEPS:
            raise conflict(
                "이 작업은 공공데이터 수집 재시도 대상이 아니에요. 실패 단계와 상태를 확인해 주세요."
            )
        if source.error_code not in STEPS_BY_MODE[body.mode]:
            raise conflict(
                "선택한 범위에 실패 단계가 포함되지 않아요. 전체 갱신 범위를 확인해 주세요."
            )
        parent = db.scalar(
            select(DataRetryRequest).where(DataRetryRequest.job_id == source.id)
        )
        root = parent.root_job_id if parent else source.id
        root_job = db.get(JobRun, root)
        if (
            root_job is None
            or root_job.kind != KIND
            or root_job.user_id is not None
            or root_job.status != "failed"
            or root_job.error_code not in STEPS_BY_MODE[body.mode]
        ):
            raise conflict("원래 작업 상태가 바뀌었어요. 실행 이력을 확인해 주세요.")
        succeeded = db.scalar(
            select(JobRun.id)
            .join(DataRetryRequest, DataRetryRequest.job_id == JobRun.id)
            .where(
                DataRetryRequest.root_job_id == root,
                JobRun.status == "succeeded",
                or_(
                    DataRetryRequest.mode == body.mode, DataRetryRequest.mode == "full"
                ),
            )
            .limit(1)
        )
        if succeeded:
            raise conflict(
                "이미 성공한 재시도 기록이 있어요. 실행 이력을 확인해 주세요."
            )
        available = options(db)
        if (
            not available.worker_online
            or body.mode not in available.modes
            or available.busy
        ):
            raise conflict(available.message)
        child = JobRun(id=uuid4(), kind=KIND, status="queued", attempts=0)
        db.add(child)
        db.flush()
        row = DataRetryRequest(
            request_id=body.request_id,
            source_job_id=source.id,
            root_job_id=root,
            job_id=child.id,
            actor_id=auth.user.id,
            mode=body.mode,
            note=body.note,
            payload_sha256=payload_hash,
        )
        db.add(row)
        db.flush()
        result = receipt(db, row)
        db.commit()
        return SuccessResponse(data=result, meta=build_meta(request))
    except SQLAlchemyError:
        db.rollback()
        raise unavailable() from None
