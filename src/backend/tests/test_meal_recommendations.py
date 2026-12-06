import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from agetech_data.nutrition.api import computed_nutrition_block
from agetech_data.recipes.contract import to_api_record
from agetech_data.recipes.validate import check_recipe
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_auth import guest
from test_public_data_import import corrections, snapshot

from app.api.meal import KOREA_TIMEZONE
from app.core.database import get_db
from app.jobs.import_public_data import apply_import, prepare_import
from app.models import (
    FoodRevision,
    MealLog,
    MealLogItem,
    Recipe,
    RecipeComputedNutrition,
    RecipeRevision,
    RecommendationItem,
    RecommendationRun,
    SeasonalFood,
    SeasonalRecipeLink,
)
from app.schemas.catalog import (
    ComputedNutrition,
    RecipeRecommendationRequest,
    RecipeRecord,
)
from app.schemas.profile import Preferences
from app.services.meal_recommendations import (
    named_allergens,
    profile_allergens,
    recommend,
)

PATH = "/api/v1/meal/recommendations"


def test_recommendations_require_a_session(client):
    response = client.post(PATH, json={"meal_time": "lunch"})
    assert response.status_code == 401


def test_soft_food_and_simple_meal_labels_are_distinct():
    def record(recipe_id, name, method, ingredients, steps, category="일품"):
        row = {
            "RCP_SEQ": recipe_id,
            "RCP_NM": name,
            "RCP_PAT2": category,
            "RCP_WAY2": method,
            "RCP_PARTS_DTLS": ingredients,
            **{f"MANUAL{no:02}": f"{no}. 재료를 익힌다." for no in steps},
        }
        return RecipeRecord.model_validate(to_api_record(check_recipe(row), row, None))

    recipes = [
        record("1", "오이 양념 볶음", "볶기", "오이 100g", [1, 3]),
        record(
            "2",
            "달걀볶음밥",
            "볶기",
            "달걀 100g, 쌀 100g",
            [1, 2],
            "밥",
        ),
        record("3", "오이전", "굽기", "오이 100g", [1, 2]),
        record("4", "새우죽", "끓이기", "새우 50g, 쌀 100g", [1, 2, 3, 4, 5]),
        record("5", "오이 반죽", "기타", "오이 100g", [1, 2, 3, 4, 5]),
    ]
    soup = record("6", "호박 수프", "끓이기", "호박 100g", [1, 2])
    soup.steps[1].text = "삶은 호박을 믹서에 넣어 곱게 간다."
    recipes.append(soup)
    recipes.append(record("7", "달걀찜", "찌기", "달걀 100g", [1, 2]))
    payload = RecipeRecommendationRequest(
        meal_time="lunch",
        soft_food=True,
        simple_cooking=True,
        preferred_ingredients=["오이"],
        limit=7,
    )
    ranked = recommend(recipes, payload, Preferences(), [], {}, [], set())
    assert {
        match.record.recipe_id: (match.soft_match, match.simple_match)
        for match in ranked
    } == {
        "1": (False, False),  # Missing steps cannot qualify as simple.
        "2": (False, True),  # A complete egg fried-rice meal is simple, not soft.
        "3": (False, False),
        "4": (True, True),  # Five steps can still make a familiar quick meal.
        "5": (False, False),
        "6": (True, False),
        "7": (True, False),  # A steamed egg side dish is soft, not a full meal.
    }


def _simple(recipe_id, name, ingredients, category="반찬"):
    row = {
        "RCP_SEQ": recipe_id,
        "RCP_NM": name,
        "RCP_PAT2": category,
        "RCP_PARTS_DTLS": ingredients,
        "MANUAL01": "1. 재료를 익힌다.",
    }
    return RecipeRecord.model_validate(to_api_record(check_recipe(row), row, None))


def test_equal_scores_are_ordered_per_user_day_not_by_recipe_number():
    recipes = [
        _simple(str(no), f"검증밥{no}", "시금치 50g", "밥") for no in range(1, 13)
    ]
    payload = RecipeRecommendationRequest(meal_time="dinner", limit=3)

    def picks(seed):
        ranked = recommend(recipes, payload, Preferences(), [], {}, [], set(), seed)
        return [match.record.recipe_id for match in ranked]

    seed = "user-a:2026-12-03:dinner"
    assert picks(seed) == picks(seed)  # 같은 사람·같은 날·같은 끼니는 그대로
    assert (
        picks(seed)
        == sorted(
            (str(no) for no in range(1, 13)),
            key=lambda rid: hashlib.sha256(f"{seed}:{rid}".encode()).hexdigest(),
        )[:3]
    )
    others = {
        tuple(picks(f"user-{who}:2026-12-0{day}:dinner"))
        for who in "abcde"
        for day in (3, 4)
    }
    assert len(others) > 1  # 사람·날마다 다른 레시피
    assert picks(None) == ["1", "2", "3"]  # 시드 없이 부르면 예전처럼 번호 순


def test_excluded_ingredient_naming_an_allergen_drops_other_names_of_it():
    recipes = [
        _simple("1", "삼겹살구이", "삼겹살 100g"),
        _simple("2", "제육볶음", "돼지고기 100g, 양파 50g"),
        _simple("3", "쇠고기무국", "쇠고기 50g, 무 100g", "국&찌개"),
        _simple("4", "두부조림", "두부 100g, 간장 10g"),
        _simple("5", "오이덮밥", "오이 100g", "밥"),
    ]
    payload = RecipeRecommendationRequest(
        meal_time="dinner", exclude_ingredients=["돼지고기", "소고기", "오이"], limit=5
    )
    ranked = recommend(recipes, payload, Preferences(), [], {}, [], set())
    assert [match.record.recipe_id for match in ranked] == ["4"]
    # 프로필의 제외 재료도 같다. 알레르기 이름이 아닌 낱말은 예전처럼 글자로만 거른다.
    payload = RecipeRecommendationRequest(meal_time="dinner", limit=5)
    ranked = recommend(
        recipes,
        payload,
        Preferences(excluded_ingredients=["계란", "돼지 고기"]),
        [],
        {},
        [],
        set(),
    )
    assert [match.record.recipe_id for match in ranked] == ["3", "4", "5"]


def _with_density(
    recipe_id, source_sodium, sodium=None, carbohydrate=None, category="일품"
):
    row = {
        "RCP_SEQ": recipe_id,
        "RCP_NM": f"메뉴{recipe_id}",
        "RCP_PAT2": category,
        "RCP_PARTS_DTLS": "쌀 100g",
        "MANUAL01": "1. 익힌다.",
        "INFO_ENG": "300",
        "INFO_NA": source_sodium,
    }
    record = RecipeRecord.model_validate(to_api_record(check_recipe(row), row, None))
    if sodium is None and carbohydrate is None:
        return record
    summary = {
        "computed": {"energy_kcal": 500.0},
        "computed_missing": {},
        "coverage": {"complete": True},
        "complete": True,
        "mapper_version": "test",
        "sodium_mg_per_1000kcal": sodium,
        "carbohydrate_energy_pct": carbohydrate,
    }
    computed = ComputedNutrition.model_validate(computed_nutrition_block(summary))
    return record.model_copy(update={"computed_nutrition": computed})


def test_health_conditions_compare_ingredient_density_not_source_amounts():
    recipes = [
        # The source per-serving sodium says the opposite of the computed density.
        _with_density("1", "900", sodium=300, carbohydrate=70),
        _with_density("2", "100", sodium=1500, carbohydrate=40),
        _with_density("3", "100", sodium=1000, carbohydrate=50),
        _with_density("4", "50"),  # not mapped yet: left out of the comparison
    ]

    def reasons(condition):
        payload = RecipeRecommendationRequest(
            meal_time="lunch", health_conditions=[condition], limit=4
        )
        ranked = recommend(recipes, payload, Preferences(), [], {}, [], set())
        return {
            match.record.recipe_id: [
                reason for reason in match.reasons if "재료로 계산했을 때" in reason
            ]
            for match in ranked
        }

    assert reasons("hypertension") == {
        "1": ["재료로 계산했을 때 같은 열량에 든 나트륨이 적은 편이에요."],
        "2": [],
        "3": [],
        "4": [],
    }
    assert reasons("diabetes") == {
        "1": [],
        "2": ["재료로 계산했을 때 열량 중 탄수화물 비율이 낮은 편이에요."],
        "3": [],
        "4": [],
    }


def test_health_reason_line_is_all_published_recipes_not_the_meal_candidates():
    # Snack candidates are desserts only. Against the other desserts (median 65%) a
    # 60%-carb cake looked "low" for a diabetic user (meal-rules-8/9); against every
    # published recipe (median 35%) it is not.
    desserts = [
        _with_density("1", "100", carbohydrate=60, category="후식"),
        _with_density("2", "100", carbohydrate=70, category="후식"),
        _with_density("3", "100", carbohydrate=80, category="후식"),
        _with_density("4", "100", carbohydrate=30, category="후식"),
    ]
    meals = [
        _with_density(str(no), "100", carbohydrate=carbohydrate)
        for no, carbohydrate in ((5, 20), (6, 25), (7, 35))
    ]
    payload = RecipeRecommendationRequest(
        meal_time="snack", health_conditions=["diabetes"], limit=4
    )

    def low_carb(ranked):
        return {
            match.record.recipe_id
            for match in ranked
            if "재료로 계산했을 때 열량 중 탄수화물 비율이 낮은 편이에요."
            in match.reasons
        }

    # The API passes every published recipe as the baseline, even when the
    # user's allergies leave only some of them as candidates.
    ranked = recommend(
        desserts,
        payload,
        Preferences(),
        [],
        {},
        [],
        set(),
        None,
        health_baseline=desserts + meals,
    )
    assert {match.record.recipe_id for match in ranked} == {"1", "2", "3", "4"}
    assert low_carb(ranked) == {"4"}
    assert ranked[0].record.recipe_id == "4"  # the +2 goes to the truly low one
    # Without a baseline the records given are the line, as before.
    ranked = recommend(desserts + meals, payload, Preferences(), [], {}, [], set())
    assert low_carb(ranked) == {"4"}


def _computed_row(db, source_id, sodium_per_1000kcal, carbohydrate_pct=None):
    recipe, revision = db.execute(
        select(Recipe, RecipeRevision)
        .join(RecipeRevision, Recipe.active_revision_id == RecipeRevision.id)
        .where(Recipe.source_id == source_id)
    ).one()
    db.add(
        RecipeComputedNutrition(
            recipe_id=recipe.id,
            recipe_revision_id=revision.id,
            computed={"energy_kcal": 500.0, "sodium_mg": sodium_per_1000kcal / 2},
            computed_missing={},
            coverage={"complete": True},
            complete=True,
            items=1,
            items_used=1,
            sodium_mg_per_1000kcal=Decimal(sodium_per_1000kcal),
            carbohydrate_energy_pct=(
                None if carbohydrate_pct is None else Decimal(carbohydrate_pct)
            ),
            mapper_version="test",
            ingredient_map_sha256="0" * 64,
            mapping_sha256="0" * 64,
            mapping_run_id=revision.import_run_id,
        )
    )


def test_recommendations_use_own_profile_and_confirmed_history(
    pg_connection, client, tmp_path
):
    rows = [
        ("1", "쌀죽", "쌀 100g, 물 200ml", "밥"),
        ("2", "우유죽", "우유 100ml, 쌀 100g", "밥"),
        ("3", "두부덮밥", "두부 100g, 쌀 100g", "밥"),
        ("4", "오이볶음", "오이 100g", "반찬"),
        ("5", "당근밥", "당근 100g", "밥"),
        ("6", "쌀 죽", "쌀 100g, 물 200ml", "밥"),
        ("7", "오이비빔밥", "쌀 100g, 오이 100g", "밥"),
    ]
    path = snapshot(
        tmp_path,
        rows=[
            {
                "RCP_SEQ": source_id,
                "RCP_NM": name,
                "RCP_PARTS_DTLS": ingredients,
                "RCP_PAT2": category,
                "MANUAL01": "1. 재료를 익힌다.",
                # Source per-serving sodium is no longer what the health rule reads.
                "INFO_NA": "900" if source_id == "1" else "300",
            }
            for source_id, name, ingredients, category in rows
        ],
    )
    with Session(pg_connection, expire_on_commit=False) as db:
        client.app.dependency_overrides[get_db] = lambda: db
        apply_import(
            db, prepare_import("recipes", path, corrections_path=corrections(tmp_path))
        )
        # Recipe 4 is not mapped yet, so it has no computed nutrition.
        for source_id in ("1", "2", "3", "5", "6"):
            _computed_row(db, source_id, 300 if source_id == "1" else 1000)
        other, other_headers = guest(client)
        user, headers = guest(client)
        response = client.patch(
            "/api/v1/profile",
            headers=headers,
            json={
                "consent": True,
                "preferences": {
                    "exclude_allergens": ["우유"],
                    "excluded_ingredients": ["당 근"],
                    "preferred_ingredients": ["오이"],
                },
            },
        )
        assert response.status_code == 200

        sample = db.scalar(select(RecipeRevision).limit(1))
        food = FoodRevision(
            food_id=_food_id(db),
            import_run_id=sample.import_run_id,
            fingerprint="0" * 64,
            raw_sha256="0" * 64,
            raw={},
            normalized={},
            name="오이, 생것",
            nutrients={},
            quality_flags=[],
        )
        db.add(food)
        db.flush()
        _log_food(db, other["user_id"], food, days_ago=1)
        _log_food(db, user["user_id"], food, days_ago=8)
        db.commit()

        payload = {"meal_time": "lunch", "exclude_ingredients": ["두부"], "limit": 5}
        response = client.post(PATH, json=payload, headers=headers)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        data = response.json()["data"]
        assert data["rules_version"] == "meal-rules-10"
        run_id = UUID(data["recommendation_id"])
        run = db.get(RecommendationRun, run_id)
        assert run.user_id == UUID(user["user_id"])
        assert run.rules_version == data["rules_version"]
        assert [
            row.rank
            for row in db.scalars(
                select(RecommendationItem)
                .where(RecommendationItem.run_id == run_id)
                .order_by(RecommendationItem.rank)
            )
        ] == [1, 2]
        assert [item["item"]["name"].replace(" ", "") for item in data["items"]] == [
            "오이비빔밥",
            "쌀죽",
        ]
        assert "좋아하는 재료 오이가 들어 있어요." in data["items"][0]["reasons"]
        assert all(
            "최근 식사 기록" not in " ".join(item["reasons"]) for item in data["items"]
        )

        _log_food(db, user["user_id"], food, days_ago=1)
        db.commit()
        data = client.post(PATH, json=payload, headers=headers).json()["data"]
        assert [item["item"]["name"].replace(" ", "") for item in data["items"]] == [
            "쌀죽",
            "오이비빔밥",
        ]
        assert any("최근 식사 기록" in reason for reason in data["items"][0]["reasons"])
        assert "2" in {
            item["item"]["recipe_id"]
            for item in client.post(PATH, json=payload, headers=other_headers).json()[
                "data"
            ]["items"]
        }
        empty = client.post(
            PATH,
            json={"meal_time": "lunch", "exclude_ingredients": ["쌀", "오이", "두부"]},
            headers=headers,
        )
        assert empty.json()["data"]["items"] == []
        assert db.get(
            RecommendationRun, UUID(empty.json()["data"]["recommendation_id"])
        )

        recipe, revision = db.execute(
            select(Recipe, RecipeRevision)
            .join(RecipeRevision, Recipe.active_revision_id == RecipeRevision.id)
            .where(Recipe.source_id == "7")
        ).one()
        now = datetime.now(KOREA_TIMEZONE)
        seasonal = SeasonalFood(
            provider="test",
            source_id="7",
            month=now.month,
            fdmt_sn="7",
            name="오이",
            terms=[],
            detail={},
            detail_status="ok",
            official_related_recipes=[],
            normalized={},
            shopping_search_url="https://www.coupang.com/np/search?q=오이",
            source_url="https://example.test/seasonal",
            checked_on=now.date(),
            content_sha256="0" * 64,
            links_sha256="0" * 64,
            is_published=True,
            last_seen_at=now,
            last_seen_run_id=revision.import_run_id,
        )
        db.add(seasonal)
        db.flush()
        db.add(
            SeasonalRecipeLink(
                seasonal_food_id=seasonal.id,
                recipe_id=recipe.id,
                recipe_revision_id=revision.id,
                ingredient_names=["오이"],
            )
        )
        db.commit()
        health = client.post(
            PATH,
            json={**payload, "health_conditions": ["hypertension"]},
            headers=headers,
        ).json()["data"]
        by_recipe = {item["item"]["recipe_id"]: item for item in health["items"]}
        assert any("나트륨" in reason for reason in by_recipe["1"]["reasons"])
        assert [
            recipe_id
            for recipe_id, item in by_recipe.items()
            if any("나트륨" in reason for reason in item["reasons"])
        ] == ["1"]
        computed = by_recipe["1"]["item"]["computed_nutrition"]
        assert computed["density"]["sodium_mg_per_1000kcal"] == 300
        assert by_recipe["7"]["item"]["computed_nutrition"] is None
        assert any("같은 열량 기준" in warning for warning in health["warnings"])
        assert by_recipe["7"]["seasonal_ingredients"][0]["name"] == "오이"
        evidence = by_recipe["7"]["seasonal_ingredients"][0]
        assert evidence["seasonal_food_id"] == str(seasonal.id)
        assert evidence["month"] == now.month
        assert evidence["source_url"] == seasonal.source_url
        saved_evidence = db.scalar(
            select(RecommendationItem.seasonal_ingredients).where(
                RecommendationItem.run_id == UUID(health["recommendation_id"]),
                RecommendationItem.recipe_revision_id == revision.id,
            )
        )
        assert saved_evidence == [evidence]
        assert "2" not in by_recipe
        seasonal.detail_status = "failed"
        db.commit()
        result = client.post(PATH, json=payload, headers=headers).json()["data"]
        assert all(not item["seasonal_ingredients"] for item in result["items"])
        seasonal.detail_status = "ok"
        seasonal.is_published = False
        db.commit()
        result = client.post(PATH, json=payload, headers=headers).json()["data"]
        assert all(not item["seasonal_ingredients"] for item in result["items"])

        other_payload = {
            "meal_time": "dinner",
            "preferred_ingredients": ["두부"],
            "simple_cooking": True,
            "limit": 1,
        }
        first = client.post(PATH, json=other_payload, headers=other_headers).json()[
            "data"
        ]
        first_choice = first["items"][0]
        assert first_choice["item"]["recipe_id"] == "3"
        assert "좋아하는 재료 두부가 들어 있어요." in first_choice["reasons"]
        assert "익숙한 가정식 메뉴를 우선 골랐어요." in first_choice["reasons"]
        assert first_choice["matched_preferences"] == ["simple_cooking"]
        assert not any("간단한 한 끼 조건" in warning for warning in first["warnings"])
        excluded = client.post(
            PATH,
            json={**other_payload, "exclude_allergens": ["대두"]},
            headers=other_headers,
        ).json()["data"]
        assert excluded["items"]
        assert excluded["items"][0]["item"]["recipe_id"] != "3"

        neutral = {"meal_time": "breakfast", "limit": 1}
        first_id = client.post(PATH, json=neutral, headers=other_headers).json()[
            "data"
        ]["items"][0]["item"]["recipe_id"]
        next_id = client.post(PATH, json=neutral, headers=other_headers).json()["data"][
            "items"
        ][0]["item"]["recipe_id"]
        third_id = client.post(PATH, json=neutral, headers=other_headers).json()[
            "data"
        ]["items"][0]["item"]["recipe_id"]
        assert len({first_id, next_id, third_id}) == 3


def test_named_allergen_exclusions_count_as_allergies():
    # spaces are ignored ('돼지 고기'); words that name no allergen ('오이') are not one
    assert named_allergens(["땅콩", "계란", "소 고기", "오이", "돼지 고기"]) == {
        "땅콩",
        "알류",
        "쇠고기",
        "돼지고기",
    }
    preferences = Preferences(
        exclude_allergens=["우유"], excluded_ingredients=["달걀", "당근"]
    )
    assert profile_allergens(preferences) == {"우유", "알류"}


def test_excluded_allergen_word_also_drops_recipes_that_may_contain_it(
    pg_connection, client, tmp_path
):
    # '크림' may be dairy (needs_check: 우유): a user who wrote 우유 as an excluded
    # ingredient must not get it, just like a user who selected the 우유 allergy.
    rows = [
        ("1", "쌀죽", "쌀 100g, 물 200ml"),
        ("2", "크림리소토", "쌀 100g, 크림 50g"),
        ("3", "우유죽", "쌀 100g, 우유 100ml"),
    ]
    path = snapshot(
        tmp_path,
        rows=[
            {
                "RCP_SEQ": source_id,
                "RCP_NM": name,
                "RCP_PARTS_DTLS": ingredients,
                "RCP_PAT2": "밥",
                "MANUAL01": "1. 재료를 익힌다.",
            }
            for source_id, name, ingredients in rows
        ],
    )
    with Session(pg_connection, expire_on_commit=False) as db:
        client.app.dependency_overrides[get_db] = lambda: db
        apply_import(
            db, prepare_import("recipes", path, corrections_path=corrections(tmp_path))
        )
        _, headers = guest(client)

        def names(**body):
            response = client.post(
                PATH, headers=headers, json={"meal_time": "lunch", "limit": 5, **body}
            )
            assert response.status_code == 200, response.text
            return sorted(
                item["item"]["name"] for item in response.json()["data"]["items"]
            )

        assert names() == ["쌀죽", "우유죽", "크림리소토"]
        assert names(exclude_ingredients=["우유"]) == ["쌀죽"]
        assert names(exclude_allergens=["우유"]) == ["쌀죽"]
        response = client.patch(
            "/api/v1/profile",
            headers=headers,
            json={"consent": True, "preferences": {"excluded_ingredients": ["우유"]}},
        )
        assert response.status_code == 200
        assert names() == ["쌀죽"]


def test_daily_rotation_uses_only_own_same_day_other_meals(
    pg_connection, client, tmp_path
):
    rows = [
        ("1", "닭고기감자덮밥", "닭고기 100g, 감자 100g, 쌀 100g", "밥"),
        ("2", "달걀볶음밥", "쌀 100g, 달걀 30g, 감자 10g", "밥"),
        ("3", "콩나물밥", "쌀 100g, 콩나물 35g, 닭고기 20g", "밥"),
        ("4", "사과 케이크", "사과 50g, 밀가루 35g", "후식"),
        ("5", "마마무스프", "콩 100g, 양파 30g", "일품"),
    ]
    path = snapshot(
        tmp_path,
        rows=[
            {
                "RCP_SEQ": source_id,
                "RCP_NM": name,
                "RCP_PARTS_DTLS": ingredients,
                "RCP_PAT2": category,
                "MANUAL01": "1. 재료를 익힌다.",
            }
            for source_id, name, ingredients, category in rows
        ],
    )
    with Session(pg_connection, expire_on_commit=False) as db:
        client.app.dependency_overrides[get_db] = lambda: db
        apply_import(
            db, prepare_import("recipes", path, corrections_path=corrections(tmp_path))
        )
        _, headers = guest(client)
        _, other_headers = guest(client)

        def recommend_at(meal_time, user_headers):
            response = client.post(
                PATH,
                headers=user_headers,
                json={
                    "meal_time": meal_time,
                    "simple_cooking": True,
                    "preferred_ingredients": ["닭고기", "감자"],
                    "limit": 1,
                },
            )
            assert response.status_code == 200
            return response.json()["data"]

        results = [
            recommend_at(meal, headers) for meal in ("breakfast", "lunch", "dinner")
        ]
        assert _names(results[0]) == ["닭고기감자덮밥"]
        assert len({name for result in results for name in _names(result)}) == 3
        assert all(
            result["items"][0]["matched_preferences"] == ["simple_cooking"]
            for result in results
        )
        other_breakfast = recommend_at("breakfast", other_headers)
        assert _names(other_breakfast) == ["닭고기감자덮밥"]
        previous_day = datetime.now(KOREA_TIMEZONE).replace(
            hour=0, minute=0, second=0, microsecond=0
        ) - timedelta(seconds=1)
        db.get(
            RecommendationRun, UUID(other_breakfast["recommendation_id"])
        ).evaluated_at = previous_day
        db.commit()
        assert _names(recommend_at("lunch", other_headers)) == ["닭고기감자덮밥"]

        snack = recommend_at("snack", headers)
        assert _names(snack) == ["사과케이크"]
        assert not snack["warnings"]


def _names(data):
    return [item["item"]["name"].replace(" ", "") for item in data["items"]]


def _food_id(db):
    from app.models import Food

    food = Food(provider="test", food_code="cucumber")
    db.add(food)
    db.flush()
    return food.id


def _log_food(db, user_id, food, *, days_ago):
    log = MealLog(
        user_id=UUID(user_id), eaten_at=datetime.now(UTC) - timedelta(days=days_ago)
    )
    db.add(log)
    db.flush()
    db.add(
        MealLogItem(
            meal_log_id=log.id,
            food_revision_id=food.id,
            amount=Decimal(100),
            amount_unit="g",
            nutrients={},
            calculation_version="test",
        )
    )


def test_api_health_line_is_every_published_recipe_not_the_snack_candidates(
    pg_connection, client, tmp_path
):
    # Snack candidates are desserts (60/70/80/30 % carb energy); every published
    # recipe adds the lower-carb meals, so the line is 35 and only "4" (30) is lower.
    # The candidate median (65) would also label the 60% cake (meal-rules-7~9).
    rows = [
        ("1", "사과 케이크", "사과 50g, 밀가루 35g", "후식", 60),
        ("2", "고구마 타르트", "고구마 80g, 밀가루 30g", "후식", 70),
        ("3", "감 찰빵", "감 50g, 찹쌀가루 40g", "후식", 80),
        ("4", "두부 푸딩", "두부 100g, 우유 50ml", "후식", 30),
        ("5", "닭고기덮밥", "닭고기 100g, 쌀 100g", "밥", 20),
        ("6", "콩나물국", "콩나물 100g, 물 300ml", "국&찌개", 25),
        ("7", "시금치무침", "시금치 100g, 참기름 5g", "반찬", 35),
    ]
    path = snapshot(
        tmp_path,
        rows=[
            {
                "RCP_SEQ": source_id,
                "RCP_NM": name,
                "RCP_PARTS_DTLS": ingredients,
                "RCP_PAT2": category,
                "MANUAL01": "1. 재료를 익힌다.",
            }
            for source_id, name, ingredients, category, _ in rows
        ],
    )
    with Session(pg_connection, expire_on_commit=False) as db:
        client.app.dependency_overrides[get_db] = lambda: db
        apply_import(
            db, prepare_import("recipes", path, corrections_path=corrections(tmp_path))
        )
        for source_id, *_, carbohydrate in rows:
            _computed_row(db, source_id, 1000, carbohydrate)
        db.commit()
        _, headers = guest(client)

        response = client.post(
            PATH,
            headers=headers,
            json={"meal_time": "snack", "health_conditions": ["diabetes"], "limit": 4},
        )
        assert response.status_code == 200
        items = response.json()["data"]["items"]
        assert {item["item"]["recipe_id"] for item in items} == {"1", "2", "3", "4"}
        assert [
            item["item"]["recipe_id"]
            for item in items
            if "재료로 계산했을 때 열량 중 탄수화물 비율이 낮은 편이에요."
            in item["reasons"]
        ] == ["4"]
