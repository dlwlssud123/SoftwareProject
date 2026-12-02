from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from test_admin_guides import admin_db as shared_admin_db
from test_admin_guides import data

from app.core.auth import AuthContext, current_auth
from app.core.config import get_settings
from app.core.database import get_db
from app.jobs import daily_refresh as dr
from app.jobs import retry_worker as worker
from app.models import DataRetryRequest, DataRetryWorker, JobRun
from app.services.data_retry import QUEUE_LOCK, WORKER_NAME

admin_db = shared_admin_db
BASE = "/api/v1/admin/data-jobs"
KEY = str(uuid4())
BODY = dict(request_id=str(uuid4()), mode="welfare_only", note="관리자 확인")


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "/retry-options", None),
        ("GET", f"/retry-requests/{KEY}", None),
        ("GET", f"/{KEY}/retries", None),
        ("POST", f"/{KEY}/retry", BODY),
    ],
)
def test_retry_routes_require_admin(client, method, path, body):
    db = Mock()
    client.app.dependency_overrides[get_db] = lambda: db
    assert client.request(method, BASE + path, json=body).status_code == 401
    client.app.dependency_overrides[current_auth] = lambda: AuthContext(
        user=SimpleNamespace(id=uuid4(), role="user"), session=SimpleNamespace()
    )
    response = client.request(method, BASE + path, json=body)
    assert (
        response.status_code == 403 and response.headers["Cache-Control"] == "no-store"
    )
    db.commit.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "shell"},
        {"command": "rm"},
        {"request_id": "invalid"},
        {"note": "x" * 501},
    ],
)
def test_retry_command_is_allowlisted(client, change):
    db = Mock()
    client.app.dependency_overrides[get_db] = lambda: db
    client.app.dependency_overrides[current_auth] = lambda: AuthContext(
        user=SimpleNamespace(id=uuid4(), role="admin"), session=SimpleNamespace()
    )
    assert (
        client.post(f"{BASE}/{KEY}/retry", json={**BODY, **change}).status_code == 422
    )
    db.commit.assert_not_called()


def test_supported_modes_depend_only_on_existing_collection_keys(monkeypatch):
    for available, expected in [
        ({}, []),
        ({"WELFARE_API_KEY": "w"}, ["welfare_only"]),
        (
            {"DATA_GO_KR_SERVICE_KEY": "d", "FOODSAFETY_API_KEY": "f"},
            ["welfare_only", "full"],
        ),
    ]:
        monkeypatch.setattr(worker, "load_secret", lambda name: available.get(name, ""))
        assert worker.supported_modes() == expected


def ready(env, monkeypatch):
    monkeypatch.setenv("DATA_RETRY_ENABLED", "true")
    get_settings.cache_clear()
    env.db.add(
        DataRetryWorker(
            name=WORKER_NAME,
            worker_id=uuid4(),
            modes=["welfare_only", "full"],
            last_seen_at=datetime.now(UTC),
        )
    )
    job = JobRun(
        id=uuid4(),
        kind=dr.KIND,
        status="failed",
        attempts=1,
        error_code="import_welfare",
        finished_at=datetime.now(UTC),
    )
    env.db.add(job)
    env.db.commit()
    return job


def submit(env, job, body=None):
    return env.client.post(
        f"{BASE}/{job.id}/retry",
        headers=env.headers,
        json=body or {**BODY, "request_id": str(uuid4())},
    )


def test_retry_preserves_original_and_replays_exact_request_even_while_busy(
    admin_db, monkeypatch
):
    env = admin_db
    job = ready(env, monkeypatch)
    first = data(submit(env, job, BODY), 201)
    assert first["job"]["status"] == "queued" and first["job"]["attempts"] == 0
    assert first["job"]["id"] != str(job.id)
    again = data(submit(env, job, BODY))
    assert again["job"]["id"] == first["job"]["id"]
    assert submit(env, job, {**BODY, "mode": "full"}).status_code == 409
    assert submit(env, job).status_code == 409
    assert (job.status, job.attempts, job.error_code) == ("failed", 1, "import_welfare")
    assert env.db.scalar(select(func.count()).select_from(DataRetryRequest)) == 1
    read = data(
        env.client.get(
            f"{BASE}/retry-requests/{BODY['request_id']}", headers=env.headers
        )
    )
    assert read["job"]["id"] == first["job"]["id"]
    history = data(env.client.get(f"{BASE}/{job.id}/retries", headers=env.headers))
    assert (
        history["total"] == 1 and history["items"][0]["actor_id"] == env.user["user_id"]
    )


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"user_id": "owner"}, 404),
        ({"kind": "photo"}, 404),
        ({"status": "running"}, 409),
        ({"status": "succeeded"}, 409),
        ({"error_code": "rag_index"}, 409),
        ({"error_code": "unknown"}, 409),
    ],
)
def test_unsafe_retry_targets_are_refused(admin_db, monkeypatch, change, expected):
    env = admin_db
    job = ready(env, monkeypatch)
    for key, value in change.items():
        setattr(job, key, UUID(env.user["user_id"]) if value == "owner" else value)
    env.db.commit()
    assert submit(env, job).status_code == expected
    assert env.db.scalar(select(func.count()).select_from(DataRetryRequest)) == 0


def test_offline_disabled_or_wrong_mode_worker_never_accepts_a_queue(
    admin_db, monkeypatch
):
    env = admin_db
    job = ready(env, monkeypatch)
    lease = env.db.get(DataRetryWorker, WORKER_NAME)
    lease.last_seen_at = datetime.now(UTC) - timedelta(minutes=2)
    env.db.commit()
    assert submit(env, job).status_code == 409
    lease.last_seen_at = datetime.now(UTC)
    lease.modes = ["welfare_only"]
    env.db.commit()
    assert submit(env, job, {**BODY, "mode": "full"}).status_code == 409
    monkeypatch.setenv("DATA_RETRY_ENABLED", "false")
    get_settings.cache_clear()
    assert submit(env, job).status_code == 409
    assert env.db.scalar(select(func.count()).select_from(DataRetryRequest)) == 0


@contextmanager
def unlocked(_):
    yield True


@contextmanager
def retry_engine(env):
    schema = env.db.scalar(text("SELECT current_schema()"))
    assert schema.startswith("import_test_") and len(schema) == 44
    env.db.commit()
    engine = create_engine(
        env.connection.engine.url,
        connect_args={"options": "-csearch_path=" + schema},
        hide_parameters=True,
    )
    try:
        yield engine
    finally:
        engine.dispose()


def test_concurrent_enqueue_lock_refuses_second_admin_without_creating_job(
    admin_db, monkeypatch
):
    env = admin_db
    original = ready(env, monkeypatch)
    with retry_engine(env) as engine, engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(:key)"), {"key": QUEUE_LOCK})
        holder.commit()
        try:
            assert submit(env, original, BODY).status_code == 409
            assert (
                env.db.scalar(select(func.count()).select_from(DataRetryRequest)) == 0
            )
            assert (
                env.db.scalar(
                    select(func.count())
                    .select_from(JobRun)
                    .where(JobRun.status == "queued")
                )
                == 0
            )
            env.db.commit()
        finally:
            holder.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": QUEUE_LOCK})
            holder.commit()
    assert data(submit(env, original, BODY), 201)["job"]["status"] == "queued"


def test_real_consumer_claims_job_executes_pipeline_and_refuses_success_duplicate(
    admin_db, monkeypatch, tmp_path
):
    env = admin_db
    original = ready(env, monkeypatch)
    queued = data(submit(env, original), 201)
    child = UUID(queued["job"]["id"])

    def execute(conn, job_id, mode):
        assert mode == "welfare_only" and job_id == child
        return dr.run_daily(
            conn,
            [dr.Step("refresh", ("-m", "fixture"))],
            job_id=job_id,
            status_path=tmp_path / "status.json",
            log_path=tmp_path / "log.jsonl",
            runner=lambda *args: dr.Result(0, "{}", ""),
            python="fixture",
            rag_python="fixture",
            env={},
            scrub=lambda value: value,
            progress=lambda _: None,
        )

    with retry_engine(env) as engine:
        assert worker.process_one(
            engine, tmp_path, modes=["welfare_only"], execute=execute, lock=unlocked
        )
        assert not worker.process_one(
            engine, tmp_path, modes=["welfare_only"], execute=execute, lock=unlocked
        )
        with engine.connect() as conn:
            assert conn.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": dr.RUN_LOCK}
            ).scalar()
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": dr.RUN_LOCK})
            conn.commit()
    env.db.expire_all()
    assert (
        env.db.get(JobRun, child).status == "succeeded"
        and env.db.get(JobRun, child).attempts == 1
    )
    assert env.db.get(JobRun, original.id).status == "failed"
    assert submit(env, original).status_code == 409


def test_consumer_recovers_interrupted_public_jobs_but_never_personal_ones(
    admin_db, monkeypatch, tmp_path
):
    env = admin_db
    original = ready(env, monkeypatch)
    personal = JobRun(
        id=uuid4(),
        kind=dr.KIND,
        status="running",
        attempts=1,
        user_id=UUID(env.user["user_id"]),
    )
    public = JobRun(id=uuid4(), kind=dr.KIND, status="running", attempts=1)
    env.db.add_all([personal, public])
    env.db.commit()
    with retry_engine(env) as engine:
        assert not worker.process_one(
            engine, tmp_path, modes=["welfare_only"], lock=unlocked
        )
    env.db.expire_all()
    assert env.db.get(JobRun, public.id).error_code == "interrupted"
    assert env.db.get(JobRun, personal.id).status == "running"
    # Finish the Session transaction before exercising a Connection-owned rollback.
    env.db.commit()
    with pytest.raises(dr.JobRunError):
        dr.claim_run(env.connection, personal.id, datetime.now(UTC))
    assert env.db.get(JobRun, original.id).status == "failed"


def test_consumer_cancels_changed_source_and_reports_removed_key(
    admin_db, monkeypatch, tmp_path
):
    env = admin_db
    original = ready(env, monkeypatch)
    row = data(submit(env, original), 201)
    original.status = "succeeded"
    env.db.commit()
    with retry_engine(env) as engine:
        assert worker.process_one(
            engine, tmp_path, modes=["welfare_only"], lock=unlocked
        )
    env.db.expire_all()
    assert env.db.get(JobRun, UUID(row["job"]["id"])).status == "cancelled"
    original.status = "failed"
    env.db.commit()
    row = data(submit(env, original), 201)
    with retry_engine(env) as engine:
        assert worker.process_one(engine, tmp_path, modes=[], lock=unlocked)
    env.db.expire_all()
    assert (
        env.db.get(JobRun, UUID(row["job"]["id"])).error_code
        == "retry_configuration_missing"
    )


def test_host_file_lock_is_exclusive(tmp_path):
    pytest.importorskip("fcntl")
    with worker.file_lock(tmp_path / "deploy.lock") as first:
        assert first
        with worker.file_lock(tmp_path / "deploy.lock") as second:
            assert not second


def test_retry_scope_must_include_failed_stage_and_welfare_success_allows_full(
    admin_db, monkeypatch
):
    env = admin_db
    original = ready(env, monkeypatch)
    original.error_code = "import_public_data"
    env.db.commit()
    assert submit(env, original, BODY).status_code == 409
    first = data(submit(env, original, {**BODY, "mode": "full"}), 201)
    child = env.db.get(JobRun, UUID(first["job"]["id"]))
    child.status = "failed"
    child.error_code = "retry_configuration_missing"
    env.db.commit()
    assert submit(env, child).status_code == 409
    child.status = "cancelled"
    original.error_code = "refresh"
    env.db.commit()
    welfare = data(submit(env, original), 201)
    env.db.get(JobRun, UUID(welfare["job"]["id"])).status = "succeeded"
    env.db.commit()
    assert submit(env, original).status_code == 409
    full = data(
        submit(env, original, {"request_id": str(uuid4()), "mode": "full"}), 201
    )
    assert full["mode"] == "full" and full["job"]["status"] == "queued"


def test_worker_requires_all_selected_steps_to_complete(monkeypatch, client):
    called = {}

    def capture(conn, steps, **kwargs):
        called.update(kwargs)
        assert all(step.runtime == "backend" for step in steps)
        return 0

    monkeypatch.setattr(dr, "run_daily", capture)
    worker.run_job(None, uuid4(), "welfare_only")
    assert called["require_complete"] is True


def test_incomplete_snapshot_retry_is_failed_and_can_be_retried(
    admin_db, monkeypatch, tmp_path
):
    env = admin_db
    original = ready(env, monkeypatch)
    item = data(submit(env, original), 201)
    partial = tmp_path / "partial.json"
    partial.write_text('{"meta":{"complete":false}}', encoding="utf-8")

    def execute(conn, job_id, mode):
        return dr.run_daily(
            conn,
            [
                dr.Step("refresh", ("fake",)),
                dr.Step(
                    "import_welfare",
                    ("fake",),
                    needs=("refresh",),
                    snapshots=(partial,),
                ),
            ],
            job_id=job_id,
            require_complete=True,
            status_path=tmp_path / "status.json",
            log_path=tmp_path / "log.jsonl",
            runner=lambda *args: dr.Result(0, "{}", ""),
            python="fixture",
            rag_python="fixture",
            env={},
            scrub=lambda value: value,
            progress=lambda _: None,
        )

    with retry_engine(env) as engine:
        assert worker.process_one(
            engine, tmp_path, modes=["welfare_only"], execute=execute, lock=unlocked
        )
    env.db.expire_all()
    child = env.db.get(JobRun, UUID(item["job"]["id"]))
    assert child.status == "failed" and child.error_code == "import_welfare"
    assert submit(env, original).status_code == 201


def test_failed_sql_unwinds_both_run_locks_and_worker_recovers_job(
    admin_db, monkeypatch, tmp_path
):
    env = admin_db
    original = ready(env, monkeypatch)
    item = data(submit(env, original), 201)

    def execute(conn, job_id, mode):
        def broken_runner(*args):
            conn.execute(text("SELECT 1/0"))
            return dr.Result(0, "{}", "")

        return dr.run_daily(
            conn,
            [dr.Step("refresh", ("fake",))],
            job_id=job_id,
            require_complete=True,
            status_path=tmp_path / "status.json",
            log_path=tmp_path / "log.jsonl",
            runner=broken_runner,
            python="fixture",
            rag_python="fixture",
            env={},
            scrub=lambda value: value,
            progress=lambda _: None,
        )

    with retry_engine(env) as engine:
        with pytest.raises(SQLAlchemyError):
            worker.process_one(
                engine, tmp_path, modes=["welfare_only"], execute=execute, lock=unlocked
            )
        # Keep the pooled execution connection open while a distinct session probes the lock.
        with engine.connect() as held, engine.connect() as other:
            assert (
                held.execute(text("SELECT pg_backend_pid()")).scalar()
                != other.execute(text("SELECT pg_backend_pid()")).scalar()
            )
            assert other.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": dr.RUN_LOCK}
            ).scalar()
            other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": dr.RUN_LOCK})
            other.commit()
        assert not worker.process_one(
            engine, tmp_path, modes=["welfare_only"], lock=unlocked
        )
    env.db.expire_all()
    child = env.db.get(JobRun, UUID(item["job"]["id"]))
    assert child.status == "failed" and child.error_code == "interrupted"
