from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_admin_guides import admin_db as shared_admin_db
from test_admin_guides import data
from test_meal_seasonal_import import (
    DAY2,
    DAY3,
    NAMGU,
    RECIPES,
    facility_snapshot,
    import_recipes,
    seasonal_items,
    seasonal_snapshot,
)

from app.api import admin_sources, meal
from app.api.admin_sources import eligible
from app.core.auth import AuthContext, current_auth
from app.core.database import get_db
from app.jobs import import_meal_facilities, import_seasonal
from app.main import create_app
from app.models import (
    MealFacility,
    SeasonalFood,
    SourceContentReview,
    SourceReviewEvent,
)
from app.services.source_review import snapshot

admin_db = shared_admin_db
BASE = "/api/v1/admin/source-contents"
KEY = str(uuid4())
BODY = dict(action="submit", expected_version=0, expected_fingerprint="0" * 64)


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("GET", "", None),
        ("GET", f"/facility/{KEY}", None),
        ("GET", f"/facility/{KEY}/audit", None),
        ("POST", f"/facility/{KEY}/actions", BODY),
    ],
)
def test_admin_source_routes_reject_non_admin_before_data_access(
    client, method, path, body
):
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
    db.scalar.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"action": "publish_all"},
        {"action": "unpublish", "note": " "},
        {"action": "reject", "note": ""},
        {"expected_fingerprint": "bad"},
        {"expected_version": -1},
        {"is_published": True},
        {"note": "x" * 2001},
    ],
)
def test_source_commands_validate_reason_and_snapshot(client, change):
    db = Mock()
    client.app.dependency_overrides[get_db] = lambda: db
    client.app.dependency_overrides[current_auth] = lambda: AuthContext(
        user=SimpleNamespace(id=uuid4(), role="admin"), session=SimpleNamespace()
    )
    assert (
        client.post(
            f"{BASE}/facility/{KEY}/actions", json={**BODY, **change}
        ).status_code
        == 422
    )
    db.commit.assert_not_called()


def seed(env, tmp_path, *, recipe_rows=None):
    if recipe_rows is None:
        import_recipes(env.db, tmp_path)
    else:
        import_recipes(env.db, tmp_path, rows=recipe_rows)
    import_meal_facilities.apply_import(
        env.db, import_meal_facilities.prepare_import(facility_snapshot(tmp_path))
    )
    import_seasonal.apply_import(
        env.db, import_seasonal.prepare_import(seasonal_snapshot(tmp_path))
    )
    env.db.commit()
    env.db.expire_all()


def get(env, kind, key):
    return data(env.client.get(f"{BASE}/{kind}/{key}", headers=env.headers))


def act(env, row, action, note="공식 출처 확인"):
    return env.client.post(
        f"{BASE}/{row['kind']}/{row['id']}/actions",
        headers=env.headers,
        json=dict(
            action=action,
            expected_version=row["version"],
            expected_fingerprint=row["fingerprint"],
            note=note,
        ),
    )


def selected(env, kind):
    if kind == "facility":
        return env.db.scalar(
            select(MealFacility).where(MealFacility.name == NAMGU["fcltyNm"])
        )
    return env.db.scalar(select(SeasonalFood).where(SeasonalFood.month == 12))


def public_url(kind, key):
    return (
        f"/api/v1/{'meal-facilities' if kind == 'facility' else 'seasonal-foods'}/{key}"
    )


@pytest.mark.parametrize("kind", ["facility", "seasonal"])
def test_separate_review_approval_publication_and_sticky_hide(admin_db, tmp_path, kind):
    env = admin_db
    seed(env, tmp_path)
    entity = selected(env, kind)
    key = entity.id
    original = snapshot(kind, entity)
    current = get(env, kind, key)
    assert current["status"] == "inherited" and current["is_published"]
    assert act(env, current, "publish").status_code == 409
    reviewing = data(act(env, current, "submit"))
    assert not reviewing["is_published"] and reviewing["status"] == "review"
    assert env.client.get(public_url(kind, key)).status_code == 404
    approved = data(act(env, reviewing, "approve"))
    assert not approved["is_published"] and approved["status"] == "approved"
    published = data(act(env, approved, "publish"))
    assert published["is_published"]
    assert env.client.get(public_url(kind, key)).status_code == 200
    public_list = env.client.get(
        "/api/v1/meal-facilities" if kind == "facility" else "/api/v1/seasonal-foods",
        params={"region": "대구"} if kind == "facility" else {"month": 12},
    )
    assert public_list.status_code == 200, public_list.text
    assert str(key) in [item["id"] for item in public_list.json()["data"]["items"]]
    assert act(env, approved, "publish").status_code == 409
    hidden = data(act(env, published, "unpublish", "확인을 위해 비공개"))
    assert hidden["status"] == "hidden" and not hidden["is_published"]
    if kind == "facility":
        import_meal_facilities.apply_import(
            env.db,
            import_meal_facilities.prepare_import(
                facility_snapshot(tmp_path, fetched_at=DAY2)
            ),
        )
    else:
        import_seasonal.apply_import(
            env.db,
            import_seasonal.prepare_import(
                seasonal_snapshot(tmp_path, fetched_at=DAY2)
            ),
        )
    env.db.commit()
    env.db.expire_all()
    assert get(env, kind, key)["status"] == "hidden"
    assert env.client.get(public_url(kind, key)).status_code == 404
    assert snapshot(kind, selected(env, kind)) == original
    page = data(
        env.client.get(
            BASE, headers=env.headers, params={"kind": kind, "status": "hidden"}
        )
    )
    assert str(key) in [row["id"] for row in page["items"]]
    events = data(env.client.get(f"{BASE}/{kind}/{key}/audit", headers=env.headers))
    assert [event["action"] for event in events["items"]] == [
        "unpublish",
        "publish",
        "approve",
        "submit",
    ]
    assert events["items"][0]["actor_id"] == env.user["user_id"]
    if kind == "facility":
        listing = env.client.get(
            "/api/v1/meal-facilities", params={"region": "대구"}
        ).json()["data"]
    else:
        listing = env.client.get("/api/v1/seasonal-foods", params={"month": 12}).json()[
            "data"
        ]
    assert str(key) not in [row["id"] for row in listing["items"]]


@pytest.mark.parametrize("kind", ["facility", "seasonal"])
def test_source_change_requires_new_review_even_when_content_reverts(
    admin_db, tmp_path, kind
):
    env = admin_db
    seed(env, tmp_path)
    key = selected(env, kind).id
    initial = get(env, kind, key)
    reviewing = data(act(env, initial, "submit"))
    approved = data(act(env, reviewing, "approve"))
    published = data(act(env, approved, "publish"))
    if kind == "facility":
        plan = import_meal_facilities.prepare_import(
            facility_snapshot(
                tmp_path, rows=({**NAMGU, "mlsvTime": "저녁 18시"},), fetched_at=DAY2
            )
        )
        import_meal_facilities.apply_import(env.db, plan)
    else:
        plan = import_seasonal.prepare_import(
            seasonal_snapshot(
                tmp_path, items=seasonal_items("변경된 조리 안내"), fetched_at=DAY2
            )
        )
        import_seasonal.apply_import(env.db, plan)
    env.db.commit()
    env.db.expire_all()
    fresh = get(env, kind, key)
    assert fresh["status"] == "review" and not fresh["is_published"]
    assert fresh["version"] > published["version"]
    assert act(env, published, "unpublish").status_code == 409
    if kind == "facility":
        import_meal_facilities.apply_import(
            env.db,
            import_meal_facilities.prepare_import(
                facility_snapshot(tmp_path, fetched_at=DAY3)
            ),
        )
    else:
        import_seasonal.apply_import(
            env.db,
            import_seasonal.prepare_import(
                seasonal_snapshot(tmp_path, fetched_at=DAY3)
            ),
        )
    env.db.commit()
    env.db.expire_all()
    reverted = get(env, kind, key)
    assert reverted["fingerprint"] == initial["fingerprint"]
    assert reverted["status"] == "review" and not reverted["is_published"]
    assert env.client.get(public_url(kind, key)).status_code == 404
    assert (
        env.db.scalar(
            select(func.count())
            .select_from(SourceReviewEvent)
            .where(SourceReviewEvent.action == "source_refresh")
        )
        >= 2
    )


def test_source_guard_cannot_publish_closed_facility_and_rejects_outside_edits(
    admin_db, tmp_path
):
    env = admin_db
    seed(env, tmp_path)
    closed = env.db.scalar(
        select(MealFacility).where(MealFacility.is_published.is_(False))
    )
    row = get(env, "facility", closed.id)
    reviewing = data(act(env, row, "submit"))
    assert "approve" not in reviewing["actions"] and not reviewing["source_eligible"]
    assert act(env, reviewing, "approve").status_code == 409
    rejected = data(act(env, reviewing, "reject", "운영 종료 확인"))
    assert rejected["status"] == "rejected"
    good = selected(env, "facility")
    current = get(env, "facility", good.id)
    reviewing = data(act(env, current, "submit"))
    approved = data(act(env, reviewing, "approve"))
    published = data(act(env, approved, "publish"))
    good = env.db.get(MealFacility, good.id)
    good.contact_text = "변경된 번호"
    env.db.commit()
    env.db.expire_all()
    assert env.client.get(public_url("facility", good.id)).status_code == 404
    listing = env.client.get(
        "/api/v1/meal-facilities", params={"region": "대구"}
    ).json()["data"]
    assert str(good.id) not in [item["id"] for item in listing["items"]]
    assert get(env, "facility", good.id)["needs_review"]
    assert act(env, published, "unpublish").status_code == 409


def test_source_action_event_failure_rolls_back_editorial_state(
    admin_db, tmp_path, monkeypatch
):
    env = admin_db
    seed(env, tmp_path)
    entity = selected(env, "facility")
    original = deepcopy(snapshot("facility", entity))
    row = get(env, "facility", entity.id)
    original_flush = env.db.flush

    def fail_event(*args, **kwargs):
        if any(isinstance(obj, SourceReviewEvent) for obj in env.db.new):
            raise OperationalError(None, None, RuntimeError("private-driver-detail"))
        return original_flush(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(env.db, "flush", fail_event)
        response = act(env, row, "submit")
    assert response.status_code == 503 and "private-driver-detail" not in response.text
    assert env.db.scalar(select(func.count()).select_from(SourceContentReview)) == 0
    assert snapshot("facility", selected(env, "facility")) == original


def test_facility_publication_guard_uses_korean_day(monkeypatch):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 1, 15, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(admin_sources, "datetime", Clock)
    facility = MealFacility(
        is_published=True, quality_flags=[], normalized={"close_date": "2026-12-01"}
    )
    assert not eligible("facility", facility)


def test_concurrent_first_moderation_action_has_one_winner(admin_db, tmp_path):
    env = admin_db
    seed(env, tmp_path)
    entity = selected(env, "facility")
    key = entity.id
    content = get(env, "facility", key)
    schema = env.db.scalar(text("SELECT current_schema()"))
    env.db.commit()
    barrier = Barrier(2)

    def decide(action):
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
                f"{BASE}/facility/{key}/actions",
                headers=env.headers,
                json=dict(
                    action=action,
                    expected_version=0,
                    expected_fingerprint=content["fingerprint"],
                    note="동시 검수",
                ),
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(decide, ("submit", "unpublish")))
    assert sorted(response.status_code for response in results) == [200, 409]
    env.db.expire_all()
    assert env.db.scalar(select(func.count()).select_from(SourceContentReview)) == 1
    assert env.db.scalar(select(func.count()).select_from(SourceReviewEvent)) == 1


def test_seasonal_moderation_applies_to_linked_recipes_and_new_recommendations(
    admin_db, tmp_path, monkeypatch
):
    env = admin_db
    # Use a full meal so this tests moderation independently of side-dish exclusion.
    seed(
        env,
        tmp_path,
        recipe_rows=[
            {
                **RECIPES[0],
                "RCP_NM": "시금치비빔밥",
                "RCP_PAT2": "밥",
                "RCP_PARTS_DTLS": "시금치 200g, 쌀 100g, 다진 마늘 5g",
            },
            RECIPES[1],
        ],
    )

    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 2, 3, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(meal, "datetime", Clock)
    key = selected(env, "seasonal").id

    def recommend():
        response = env.client.post(
            "/api/v1/meal/recommendations",
            headers=env.headers,
            json={"meal_time": "dinner", "limit": 20},
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]["items"]

    before = recommend()
    assert any(
        str(key) == match["seasonal_food_id"]
        for row in before
        for match in row["seasonal_ingredients"]
    )
    hidden = data(act(env, get(env, "seasonal", key), "unpublish", "공식 내용 확인"))
    assert not hidden["is_published"]
    assert env.client.get(f"/api/v1/seasonal-foods/{key}/recipes").status_code == 404
    after = recommend()
    assert not any(
        str(key) == match["seasonal_food_id"]
        for row in after
        for match in row["seasonal_ingredients"]
    )
    # Previously saved recommendation evidence remains historical user data.
    assert before


def test_refresh_parent_lock_prevents_publishing_stale_admin_snapshot(
    admin_db, tmp_path
):
    env = admin_db
    seed(env, tmp_path)
    key = selected(env, "facility").id
    current = get(env, "facility", key)
    reviewing = data(act(env, current, "submit"))
    approved = data(act(env, reviewing, "approve"))
    published = data(act(env, approved, "publish"))
    schema = env.db.scalar(text("SELECT current_schema()"))
    env.db.commit()
    import_meal_facilities.apply_import(
        env.db,
        import_meal_facilities.prepare_import(
            facility_snapshot(
                tmp_path, rows=({**NAMGU, "mlsvTime": "변경된 시간"},), fetched_at=DAY2
            )
        ),
    )
    started = Event()

    def decide():
        app = create_app()

        def connection_db():
            with env.connection.engine.connect() as connection:
                connection.execute(text(f'SET search_path TO "{schema}"'))
                connection.commit()

                def observe(conn, cursor, statement, parameters, context, executemany):
                    if "meal_facilities" in statement and "FOR UPDATE" in statement:
                        started.set()

                event.listen(connection, "before_cursor_execute", observe)
                try:
                    with Session(connection, expire_on_commit=False) as db:
                        yield db
                finally:
                    event.remove(connection, "before_cursor_execute", observe)
                    connection.rollback()
                    connection.execute(text("SET search_path TO public"))
                    connection.commit()

        app.dependency_overrides[get_db] = connection_db
        with TestClient(app) as http:
            return http.post(
                f"{BASE}/facility/{key}/actions",
                headers=env.headers,
                json=dict(
                    action="unpublish",
                    expected_version=published["version"],
                    expected_fingerprint=published["fingerprint"],
                    note="이전 화면의 요청",
                ),
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(decide)
        try:
            assert started.wait(timeout=10)
            assert not task.done()
        finally:
            env.db.commit()
            # Release an external fixture transaction too, even if an assertion above fails.
            # A Session bound to an externally begun Connection does not own its commit.
            env.connection.commit()
        response = task.result(timeout=15)
    assert response.status_code == 409, response.text
    env.db.expire_all()
    assert get(env, "facility", key)["status"] == "review"
