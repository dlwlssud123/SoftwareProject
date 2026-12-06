import json
from pathlib import Path

import pytest
from agetech_data.collect.epis_recipes import TABLES, collect_epis_recipes
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_auth import guest
from test_public_data_import import corrections, snapshot

from app.api.ai import _reference_recipe
from app.core.database import get_db
from app.core.recipe_sources import EPIS_RECIPE_PROVIDER, LEGACY_RECIPE_PROVIDER
from app.jobs.import_epis_recipes import prepare_import
from app.jobs.import_public_data import apply_import, verify_import
from app.jobs.import_public_data import prepare_import as prepare_legacy
from app.jobs.map_recipe_foods import load_active
from app.models import Recipe, RecipeRevision


def epis_snapshot(tmp_path, fetched_at="2026-11-01T00:00:00+00:00"):
    fixture = Path(__file__).parents[3] / "tests/data/fixtures/epis_recipe_tables.json"
    tables = json.loads(fixture.read_text(encoding="utf-8"))

    def fetch(url):
        service, start, end = url.rsplit("/", 3)[-3:]
        name = next(name for name, value in TABLES.items() if value == service)
        rows = tables[name]
        return 200, json.dumps(
            {
                service: {
                    "result": {"code": "INFO-000"},
                    "totalCnt": len(rows),
                    "row": rows[int(start) - 1 : int(end)],
                }
            }
        )

    data = collect_epis_recipes(
        "unit-test-only", fetch=fetch, sleep=lambda _: None, log=lambda _: None
    )
    data["meta"]["fetched_at"] = fetched_at
    path = tmp_path / "epis.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def legacy_plan(tmp_path):
    path = snapshot(
        tmp_path,
        fetched_at="2026-12-01T00:00:00+00:00",
        rows=[
            {
                "RCP_SEQ": "1",
                "RCP_NM": "쌀죽",
                "RCP_PAT2": "밥",
                "RCP_PARTS_DTLS": "쌀 100g, 물 200ml",
                "MANUAL01": "1. 끓인다.",
            }
        ],
    )
    return prepare_legacy("recipes", path, corrections_path=corrections(tmp_path))


def test_prepare_korean_only_with_explicit_portions_and_unverified_energy(tmp_path):
    plan = prepare_import(epis_snapshot(tmp_path))
    assert plan.counts["recipes"] == plan.counts["skipped_non_korean"] == 1
    entry = plan.recipes[0]
    assert entry["provider"] == EPIS_RECIPE_PROVIDER
    assert entry["raw"]["basic"]["CALORIE"] == "520Kcal"
    assert entry["effective"]["RCP_SEQ"] == "epis:1"
    assert "INFO_ENG" not in entry["effective"]
    assert entry["check"]["nutrition"]["ingredient_servings"] == 2
    assert entry["check"]["status"] != "hold"


def test_basic_only_or_altered_snapshot_never_prepares_an_import(tmp_path):
    path = epis_snapshot(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["ingredients"].clear()
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        prepare_import(path)


def test_import_and_all_user_paths_keep_overlapping_provider_ids_distinct(
    pg_connection, client, tmp_path
):
    with Session(pg_connection, expire_on_commit=False) as db:
        client.app.dependency_overrides[get_db] = lambda: db
        legacy = legacy_plan(tmp_path)
        epis = prepare_import(epis_snapshot(tmp_path))
        apply_import(db, legacy)
        first = apply_import(db, epis)
        db.commit()
        assert first["new_recipes"] == 1
        assert apply_import(db, epis)["already_imported"]
        verify_import(db, legacy)
        verify_import(db, epis)
        recipes = list(db.scalars(select(Recipe)))
        assert {(r.provider, r.source_id) for r in recipes} == {
            (LEGACY_RECIPE_PROVIDER, "1"),
            (EPIS_RECIPE_PROVIDER, "1"),
        }
        active = load_active(db)
        assert set(active.revisions) == {"1", "epis:1"}
        assert len({ids[1] for ids in active.revisions.values()}) == 2

        old = client.get("/api/v1/recipes/1").json()["data"]
        new = client.get("/api/v1/recipes/epis:1").json()["data"]
        assert old["name"] == "쌀죽"
        assert new["name"] == "검증닭고기덮밥"
        assert new["recipe_id"] == "epis:1"
        assert new["source"]["source_id"] == "1"
        assert new["source"]["service"] == "EPIS_RECIPE"
        assert new["preparation"]["cooking_minutes"] == 20
        assert new["nutrition"]["energy_kcal"] is None
        assert client.get("/api/v1/recipes/epis:2").status_code == 404
        assert client.get("/api/v1/recipes/epis:x").status_code == 422
        # the AI ingredient estimate names its reference recipe by the public ID too
        reference, context = _reference_recipe(db, "검증닭고기덮밥")
        assert reference.recipe_id == "epis:1"
        assert context["name"] == "검증닭고기덮밥"
        assert _reference_recipe(db, "쌀죽")[0].recipe_id == "1"
        _, auth = guest(client)
        for rid in ("1", "epis:1"):
            assert (
                client.put(f"/api/v1/saved-recipes/{rid}", headers=auth).status_code
                == 200
            )
        assert {
            r["recipe_id"]
            for r in client.get("/api/v1/saved-recipes", headers=auth).json()["data"][
                "items"
            ]
        } == {"1", "epis:1"}
        day = "/api/v1/meal-plans/2026-12-04"
        for slot, record in (("breakfast", old), ("lunch", new)):
            response = client.put(
                f"{day}/{slot}",
                headers=auth,
                json={
                    "recipe_id": record["recipe_id"],
                    "recipe_revision_id": record["source"]["revision_id"],
                },
            )
            assert response.status_code == 200, response.text
        plan = client.get(day, headers=auth).json()["data"]["items"]
        assert [item["recipe_id"] for item in plan] == ["1", "epis:1"]
        shopping = client.get("/api/v1/shopping-lists/2026-12-04", headers=auth)
        assert shopping.status_code == 200, shopping.text
        assert {
            source["recipe_id"]
            for item in shopping.json()["data"]["items"]
            for source in item["sources"]
        } == {"1", "epis:1"}
        # The daily atomic save also resolves the provider before checking revision ownership.
        choices = [
            {k: item[k] for k in ("meal_slot", "recipe_id", "recipe_revision_id")}
            for item in plan
        ]
        expected = [
            {k: item[k] for k in ("meal_slot", "recipe_revision_id")} for item in plan
        ]
        assert (
            client.put(
                day, headers=auth, json={"items": choices, "expected_items": expected}
            ).status_code
            == 200
        )
        choices[0]["recipe_id"] = "epis:1"
        assert (
            client.put(
                day, headers=auth, json={"items": choices, "expected_items": expected}
            ).status_code
            == 409
        )
        assert (
            client.delete("/api/v1/saved-recipes/epis:1", headers=auth).status_code
            == 204
        )
        assert client.get("/api/v1/saved-recipes/1", headers=auth).json()["data"][
            "saved"
        ]


def test_epis_recency_is_separate_and_old_unseen_snapshot_cannot_replace_newer(
    pg_connection, tmp_path
):
    with Session(pg_connection) as db:
        apply_import(db, legacy_plan(tmp_path))
        apply_import(
            db, prepare_import(epis_snapshot(tmp_path, "2026-11-02T00:00:00+00:00"))
        )
        db.commit()
        before = db.scalar(
            select(Recipe.active_revision_id).where(
                Recipe.provider == EPIS_RECIPE_PROVIDER
            )
        )
        older = prepare_import(epis_snapshot(tmp_path, "2026-11-01T00:00:00+00:00"))
        with pytest.raises(ValueError, match="older"):
            apply_import(db, older)
        db.rollback()
        assert (
            db.scalar(
                select(Recipe.active_revision_id).where(
                    Recipe.provider == EPIS_RECIPE_PROVIDER
                )
            )
            == before
        )
        assert (
            db.scalar(select(RecipeRevision).where(RecipeRevision.id == before)).name
            == "검증닭고기덮밥"
        )
