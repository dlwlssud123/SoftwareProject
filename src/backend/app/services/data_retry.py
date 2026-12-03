import hashlib
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select

from app.core.config import get_settings
from app.jobs.daily_refresh import KIND, build_steps
from app.models import DataRetryWorker, JobRun
from app.schemas.data_retry import RetryOptions

QUEUE_LOCK = 6711061158
WORKER_NAME = "public-data-retry"
STEPS_BY_MODE = {
    mode: {
        step.name
        for step in build_steps(
            verify=True, rag=False, welfare_only=mode == "welfare_only"
        )
        if step.name != "prune_usage_events"
    }
    | {"interrupted", "retry_configuration_missing"}
    for mode in ("full", "welfare_only")
}
RETRY_STEPS = STEPS_BY_MODE["full"]


def options(db):
    if not get_settings().data_retry_enabled:
        return RetryOptions(
            enabled=False,
            worker_online=False,
            busy=False,
            modes=[],
            message="수집 재시도가 비활성 상태입니다. 서버 작업자 설정을 확인해 주세요.",
        )
    worker = db.get(DataRetryWorker, WORKER_NAME)
    now = datetime.now(UTC)
    online = worker is not None and now - timedelta(
        seconds=45
    ) <= worker.last_seen_at <= now + timedelta(seconds=30)
    modes = [
        mode
        for mode in (worker.modes if online else [])
        if mode in ("full", "welfare_only")
    ]
    busy = bool(
        db.scalar(
            select(
                exists().where(
                    JobRun.kind == KIND,
                    JobRun.user_id.is_(None),
                    JobRun.status.in_(("queued", "running")),
                )
            )
        )
    )
    return RetryOptions(
        enabled=True,
        worker_online=online,
        busy=busy,
        modes=modes,
        retryable_steps=sorted(set().union(*(STEPS_BY_MODE[mode] for mode in modes))),
        steps_by_mode={mode: sorted(STEPS_BY_MODE[mode]) for mode in modes},
        message="다른 수집이 대기·실행 중입니다."
        if busy
        else "재시도 작업자가 연결됐습니다."
        if online and modes
        else "재시도 작업자가 연결되지 않았거나 수집 키가 준비되지 않았습니다.",
    )


def digest(source_id, body):
    payload = dict(source_job_id=str(source_id), mode=body.mode, note=body.note)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
