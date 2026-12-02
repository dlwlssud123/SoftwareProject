"""Opt-in Linux worker for allowlisted public-data retries, outside the API process."""

import argparse
import os
import signal
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

from agetech_data import paths
from agetech_data.settings import load_secret
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.jobs import daily_refresh as refresh
from app.models import DataRetryRequest, DataRetryWorker, JobRun
from app.services.data_retry import STEPS_BY_MODE, WORKER_NAME


def supported_modes():
    welfare = bool(
        load_secret("DATA_GO_KR_SERVICE_KEY") or load_secret("WELFARE_API_KEY")
    )
    return (["welfare_only"] if welfare else []) + (
        ["full"]
        if welfare
        and load_secret("DATA_GO_KR_SERVICE_KEY")
        and load_secret("FOODSAFETY_API_KEY")
        else []
    )


@contextmanager
def file_lock(path):
    # fcntl is deliberately confined to this Linux deployment helper.
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def heartbeat(engine, worker_id, modes):
    table = DataRetryWorker.__table__
    with engine.begin() as conn:
        stmt = insert(table).values(
            name=WORKER_NAME,
            worker_id=worker_id,
            modes=list(modes),
            last_seen_at=func.now(),
        )
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[table.c.name],
                set_={
                    "worker_id": worker_id,
                    "modes": list(modes),
                    "last_seen_at": func.now(),
                },
            )
        )


def run_job(conn, job_id, mode):
    from app.core.config import get_settings

    database_url = get_settings().database_url.get_secret_value()
    return refresh.run_daily(
        conn,
        refresh.build_steps(
            verify=True, rag=False, welfare_only=mode == "welfare_only"
        ),
        job_id=job_id,
        require_complete=True,
        runner=refresh.run_process,
        python=sys.executable,
        rag_python=sys.executable,
        env=refresh.child_environment(database_url),
        scrub=refresh.secrets_scrubber(database_url),
        output_dir=paths.DAILY_REFRESH_OUTPUT_DIR,
    )


def process_one(engine, state_dir, *, modes=None, execute=run_job, lock=file_lock):
    """Shared host deployment lock and existing DB run lock guard recovery and execution."""
    allowed = supported_modes() if modes is None else modes
    with lock(Path(state_dir) / "deploy.lock") as held:
        if not held:
            return False
        with engine.connect() as conn:
            if not conn.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": refresh.RUN_LOCK}
            ).scalar():
                conn.rollback()
                return False
            conn.commit()
            try:
                # We own both execution locks, so no genuine public-data run can still be active.
                conn.execute(
                    update(JobRun)
                    .where(
                        JobRun.kind == refresh.KIND,
                        JobRun.user_id.is_(None),
                        JobRun.status == "running",
                    )
                    .values(
                        status="failed",
                        error_code="interrupted",
                        finished_at=datetime.now(UTC),
                    )
                )
                conn.commit()
                queued = conn.execute(
                    select(
                        DataRetryRequest.job_id,
                        DataRetryRequest.mode,
                        DataRetryRequest.source_job_id,
                        DataRetryRequest.root_job_id,
                    )
                    .join(JobRun, JobRun.id == DataRetryRequest.job_id)
                    .where(
                        JobRun.kind == refresh.KIND,
                        JobRun.user_id.is_(None),
                        JobRun.status == "queued",
                        JobRun.next_run_at <= func.now(),
                    )
                    .order_by(JobRun.created_at, JobRun.id)
                    .limit(1)
                ).first()
                conn.commit()
                if queued is None:
                    return False
                source_ok = conn.execute(
                    select(JobRun.id).where(
                        JobRun.id == queued.source_job_id,
                        JobRun.error_code.in_(STEPS_BY_MODE.get(queued.mode, set())),
                        JobRun.kind == refresh.KIND,
                        JobRun.user_id.is_(None),
                        JobRun.status == "failed",
                    )
                ).first()
                root_ok = conn.execute(
                    select(JobRun.id).where(
                        JobRun.id == queued.root_job_id,
                        JobRun.error_code.in_(STEPS_BY_MODE.get(queued.mode, set())),
                        JobRun.kind == refresh.KIND,
                        JobRun.user_id.is_(None),
                        JobRun.status == "failed",
                    )
                ).first()
                successful = conn.execute(
                    select(JobRun.id)
                    .join(DataRetryRequest, DataRetryRequest.job_id == JobRun.id)
                    .where(
                        DataRetryRequest.root_job_id == queued.root_job_id,
                        JobRun.status == "succeeded",
                        or_(
                            DataRetryRequest.mode == queued.mode,
                            DataRetryRequest.mode == "full",
                        ),
                    )
                    .limit(1)
                ).first()
                conn.commit()
                if not source_ok or not root_ok or successful:
                    conn.execute(
                        update(JobRun)
                        .where(JobRun.id == queued.job_id, JobRun.status == "queued")
                        .values(
                            status="cancelled",
                            error_code="retry_source_changed",
                            finished_at=datetime.now(UTC),
                        )
                    )
                    conn.commit()
                elif queued.mode not in allowed:
                    conn.execute(
                        update(JobRun)
                        .where(JobRun.id == queued.job_id, JobRun.status == "queued")
                        .values(
                            status="failed",
                            error_code="retry_configuration_missing",
                            finished_at=datetime.now(UTC),
                        )
                    )
                    conn.commit()
                else:
                    execute(conn, queued.job_id, queued.mode)
                return True
            finally:
                conn.rollback()
                conn.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": refresh.RUN_LOCK}
                )
                conn.commit()


def serve(engine, state_dir, stop, *, interval=10):
    worker_id = uuid4()
    with file_lock(Path(state_dir) / "retry-worker.lock") as held:
        if not held:
            raise ValueError("Another retry worker owns this deployment")
        modes = supported_modes()

        def publish():
            while not stop.is_set():
                try:
                    heartbeat(engine, worker_id, modes)
                except SQLAlchemyError:
                    print(
                        "Retry worker heartbeat unavailable.",
                        file=sys.stderr,
                        flush=True,
                    )
                stop.wait(interval)

        heartbeat(engine, worker_id, modes)
        thread = Thread(target=publish, daemon=True)
        thread.start()
        try:
            while not stop.is_set():
                try:
                    process_one(engine, state_dir, modes=modes)
                except (SQLAlchemyError, OSError, ValueError):
                    print(
                        "Retry worker iteration failed; check database and deployment locks.",
                        file=sys.stderr,
                        flush=True,
                    )
                stop.wait(interval)
        finally:
            stop.set()
            thread.join(timeout=interval + 1)
            with engine.begin() as conn:
                conn.execute(
                    delete(DataRetryWorker).where(
                        DataRetryWorker.name == WORKER_NAME,
                        DataRetryWorker.worker_id == worker_id,
                    )
                )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=Path("/opt/valueflow/state"))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--check-config", action="store_true")
    args = parser.parse_args(argv)
    from app.core.config import get_settings

    if not get_settings().data_retry_enabled or os.name != "posix":
        print(
            "Retry worker requires Linux and DATA_RETRY_ENABLED=true.", file=sys.stderr
        )
        return 2
    from app.core.database import engine

    if args.check_config:
        try:
            with engine.connect() as conn:
                conn.execute(select(DataRetryWorker.name).limit(1))
            if not supported_modes():
                raise ValueError("Missing source keys")
        except (SQLAlchemyError, ValueError):
            print(
                "Retry configuration unavailable; check migrations and source keys.",
                file=sys.stderr,
            )
            return 2
        return 0
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        if args.once:
            process_one(engine, args.state_dir)
        else:
            serve(engine, args.state_dir, stop)
    except (SQLAlchemyError, OSError, ValueError):
        print(
            "Retry worker stopped; check database, state directory and configuration.",
            file=sys.stderr,
        )
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
