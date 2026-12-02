from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_admin_guides import admin_db as shared_admin_db
from test_admin_guides import data
from test_public_data_import import corrections, snapshot
from test_welfare_import import snapshot as welfare_snapshot

from app.core.auth import AuthContext, current_auth
from app.core.database import get_db
from app.jobs.import_public_data import apply_import, prepare_import
from app.jobs.import_welfare import apply_import as apply_welfare
from app.jobs.import_welfare import prepare_import as prepare_welfare
from app.main import create_app
from app.models import DataQualityReview, Recipe, RecipeRevision

admin_db = shared_admin_db

BASE = "/api/v1/admin/data-quality"
KEY = str(uuid4())
BODY = dict(
    expected_revision_id=KEY,
    expected_review_version=0,
    status="reviewed",
    note="원천 확인",
)


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "", None),
        ("GET", f"/recipe/{KEY}", None),
        ("GET", f"/recipe/{KEY}/reviews?revision_id={KEY}", None),
        ("POST", f"/recipe/{KEY}/reviews", BODY),
    ],
)
def test_quality_routes_require_admin_before_data_access(client, method, path, body):
    db = Mock()
    client.app.dependency_overrides[get_db] = lambda: db
    assert client.request(method, BASE + path, json=body).status_code == 401
    client.app.dependency_overrides[current_auth] = lambda: AuthContext(
        user=SimpleNamespace(id=uuid4(), role="user"), session=SimpleNamespace()
    )
    response = client.request(method, BASE + path, json=body)
    assert response.status_code == 403
    assert response.headers["Cache-Control"] == "no-store"
    db.scalar.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"note": " "},
        {"note": "x" * 2001},
        {"status": "approved"},
        {"expected_review_version": -1},
        {"is_published": True},
        {"expected_revision_id": "invalid"},
    ],
)
def test_quality_rejects_invalid_review_without_writes(client, change):
    db = Mock()
    client.app.dependency_overrides[get_db] = lambda: db
    client.app.dependency_overrides[current_auth] = lambda: AuthContext(
        user=SimpleNamespace(id=uuid4(), role="admin"), session=SimpleNamespace()
    )
    assert (
        client.post(f"{BASE}/recipe/{KEY}/reviews", json={**BODY, **change}).status_code
        == 422
    )
    db.commit.assert_not_called()


def seed(env, tmp_path):
    apply_import(
        env.db,
        prepare_import(
            "recipes", snapshot(tmp_path), corrections_path=corrections(tmp_path)
        ),
    )
    apply_import(
        env.db,
        prepare_import(
            "nutrition",
            nutrition_path=snapshot(
                tmp_path,
                "nutrition",
                rows=[
                    {
                        "FOOD_CD": "F1",
                        "FOOD_NM_KR": "검토 식품",
                        "SERVING_SIZE": "100g",
                        "AMT_NUM1": "",
                    }
                ],
            ),
        ),
    )
    apply_welfare(env.db, prepare_welfare(welfare_snapshot(tmp_path)))
    env.db.commit()
    env.db.expire_all()


@pytest.mark.parametrize("kind", ["recipe", "food", "welfare"])
def test_current_quality_review_is_append_only_and_does_not_override_source(
    admin_db, tmp_path, kind
):
    env = admin_db
    seed(env, tmp_path)
    page = data(
        env.client.get(
            BASE, headers=env.headers, params={"kind": kind, "issues_only": False}
        )
    )
    assert page["total"] >= 1
    summary = page["items"][0]
    path = f"{BASE}/{kind}/{summary['id']}"
    original = data(env.client.get(path, headers=env.headers))
    assert "raw" not in original and "effective" not in original
    command = dict(
        expected_revision_id=original["revision_id"],
        expected_review_version=0,
        status="needs_correction",
        note="출처와 누락 항목 확인 필요",
    )
    first = data(
        env.client.post(path + "/reviews", headers=env.headers, json=command), 201
    )
    assert first["quality_status"] == original["quality_status"]
    assert (
        first["issues"] == original["issues"]
        and first["content"] == original["content"]
    )
    assert (
        first["review"]["version"] == 1
        and first["review"]["actor_id"] == env.user["user_id"]
    )
    assert (
        env.client.post(
            path + "/reviews", headers=env.headers, json=command
        ).status_code
        == 409
    )
    second = data(
        env.client.post(
            path + "/reviews",
            headers=env.headers,
            json={
                **command,
                "expected_review_version": 1,
                "status": "reviewed",
                "note": "후속 확인을 기록",
            },
        ),
        201,
    )
    assert second["review"]["version"] == 2
    history = data(
        env.client.get(
            path + "/reviews",
            headers=env.headers,
            params={"revision_id": original["revision_id"]},
        )
    )
    assert [row["version"] for row in history["items"]] == [2, 1]
    pending = data(
        env.client.get(
            BASE,
            headers=env.headers,
            params={"kind": kind, "issues_only": False, "review_status": "pending"},
        )
    )
    assert summary["id"] not in [r["id"] for r in pending["items"]]
    reviewed = data(
        env.client.get(
            BASE,
            headers=env.headers,
            params={"kind": kind, "issues_only": False, "review_status": "reviewed"},
        )
    )
    assert summary["id"] in [r["id"] for r in reviewed["items"]]
    assert (
        env.client.get(
            path + "/reviews", headers=env.headers, params={"revision_id": str(uuid4())}
        ).status_code
        == 409
    )


def test_new_source_revision_is_unreviewed_and_rejects_stale_decision(
    admin_db, tmp_path
):
    env = admin_db
    seed(env, tmp_path)
    entity = env.db.scalar(select(Recipe))
    old = env.db.get(RecipeRevision, entity.active_revision_id)
    original_raw = deepcopy(old.raw)
    path = f"{BASE}/recipe/{entity.id}"
    command = dict(
        expected_revision_id=str(old.id),
        expected_review_version=0,
        status="reviewed",
        note="기존 판본 검토",
    )
    data(env.client.post(path + "/reviews", headers=env.headers, json=command), 201)
    apply_import(
        env.db,
        prepare_import(
            "recipes",
            snapshot(
                tmp_path,
                rows=[
                    {
                        "RCP_SEQ": "1",
                        "RCP_NM": "새 판본",
                        "RCP_PARTS_DTLS": "물 적당량",
                        "MANUAL01": "1. 끓인다.",
                    }
                ],
            ),
            corrections_path=corrections(tmp_path),
        ),
    )
    env.db.commit()
    env.db.expire_all()
    fresh = data(env.client.get(path, headers=env.headers))
    assert fresh["review"] is None and fresh["revision_id"] != str(old.id)
    assert (
        env.client.post(
            path + "/reviews",
            headers=env.headers,
            json={**command, "expected_review_version": 1},
        ).status_code
        == 409
    )
    assert env.db.get(RecipeRevision, old.id).raw == original_raw
    assert env.db.scalar(select(func.count()).select_from(DataQualityReview)) == 1


def test_quality_failure_is_masked_and_rolled_back(admin_db, tmp_path, monkeypatch):
    env = admin_db
    seed(env, tmp_path)
    entity = env.db.scalar(select(Recipe))

    def fail(*args, **kwargs):
        raise OperationalError(None, None, RuntimeError("private-db-detail"))

    with monkeypatch.context() as patch:
        patch.setattr(env.db, "flush", fail)
        response = env.client.post(
            f"{BASE}/recipe/{entity.id}/reviews",
            headers=env.headers,
            json={**BODY, "expected_revision_id": str(entity.active_revision_id)},
        )
    assert response.status_code == 503 and "private-db-detail" not in response.text
    assert env.db.scalar(select(func.count()).select_from(DataQualityReview)) == 0


def test_concurrent_quality_reviews_have_one_winner(admin_db, tmp_path):
    env = admin_db
    seed(env, tmp_path)
    entity = env.db.scalar(select(Recipe))
    target_id = entity.id
    revision_id = entity.active_revision_id
    schema = env.connection.scalar(text("SELECT current_schema()"))
    env.db.commit()
    barrier = Barrier(2)

    def decide(status):
        app = create_app()

        def connection_db():
            with env.connection.engine.connect() as connection:
                connection.execute(text(f'SET search_path TO "{schema}"'))
                connection.commit()
                try:
                    with Session(connection, expire_on_commit=False) as db:
                        yield db
                finally:
                    connection.rollback()
                    connection.execute(text("SET search_path TO public"))
                    connection.commit()

        app.dependency_overrides[get_db] = connection_db
        with TestClient(app) as http:
            barrier.wait(timeout=10)
            return http.post(
                f"{BASE}/recipe/{target_id}/reviews",
                headers=env.headers,
                json=dict(
                    expected_revision_id=str(revision_id),
                    expected_review_version=0,
                    status=status,
                    note="동시 검토",
                ),
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(decide, ("reviewed", "needs_correction")))
    assert sorted(response.status_code for response in results) == [201, 409]
    env.db.expire_all()
    assert env.db.scalar(select(func.count()).select_from(DataQualityReview)) == 1
