import pytest
from agetech_data.recipes.contract import to_api_record
from agetech_data.recipes.validate import check_recipe

from app.schemas.catalog import (
    RecipePreparation,
    RecipeRecommendationRequest,
    RecipeRecord,
)
from app.schemas.profile import Preferences
from app.services.meal_recommendations import recommend
from app.services.recipe_suitability import (
    familiar_home_meal,
    recipe_group,
    simple_meal,
    suitable_for_meal,
)


def test_explicit_preparation_time_and_difficulty_limit_simple_meals():
    record = dish(1, "달걀볶음밥")
    record.preparation = RecipePreparation(cooking_minutes=20, difficulty="초보환영")
    assert simple_meal(record)
    record.preparation = RecipePreparation(cooking_minutes=60)
    assert not simple_meal(record)
    record.preparation = RecipePreparation(cooking_minutes=20, difficulty="어려움")
    assert not simple_meal(record)


@pytest.mark.parametrize(
    "step,is_simple",
    [
        ("밀가루를 반죽한 후 젖은 면보에 싸둔다.", False),
        ("반죽을 얇게 밀어 곱게 채썬다.", False),
        ("멸치와 다시마로 육수를 우려낸다.", False),
        ("준비한 육수에 칼국수 면을 넣어 익힌다.", True),
        ("육수를 데우고 삶은 면에 붓는다.", True),
    ],
)
def test_simple_meal_distinguishes_making_dough_or_stock_from_using_it(step, is_simple):
    record = dish(1, "대대로닭칼국수", "일품", "국수 100g, 닭고기 50g")
    record.preparation = RecipePreparation(cooking_minutes=30, difficulty="초보환영")
    record.steps[0].text = step
    assert simple_meal(record) is is_simple


def dish(
    id, name, category="밥", ingredients="쌀 100g, 달걀 50g", method="볶기", steps=3
):
    row = {
        "RCP_SEQ": str(id),
        "RCP_NM": name,
        "RCP_PAT2": category,
        "RCP_WAY2": method,
        "RCP_PARTS_DTLS": ingredients,
        **{f"MANUAL{n:02}": f"{n}. 재료를 익혀 담는다." for n in range(1, steps + 1)},
    }
    return RecipeRecord.model_validate(to_api_record(check_recipe(row), row, None))


@pytest.mark.parametrize(
    "name,category,group",
    [
        ("달걀볶음밥", "밥", "rice"),
        ("닭죽", "밥", "rice"),
        ("미역국", "국&찌개", "soup"),
        ("잔치국수", "일품", "noodles"),
        ("고등어구이", "반찬", "protein"),
        ("닭강정", "반찬", "protein"),
        ("잡곡강정", "밥", "dessert"),
        ("라면", "일품", "noodles"),
        ("실치오이 초절임", "반찬", "side"),
        ("백일송이 버섯볶음", "일품", "side"),
        ("과일무스 테린", "후식", "dessert"),
        ("밥핫도그", "밥", "dessert"),
        ("마마무스프", "일품", "soup"),
        ("시금치 후무스", "기타", "side"),
        ("복분자소스를 곁들인 닭테린", "반찬", "protein"),
        ("잡곡강정밥", "밥", "rice"),
    ],
)
def test_dish_roles_classify_reported_failures(name, category, group):
    record = dish(1, name, category)
    assert recipe_group(record) == group
    assert suitable_for_meal(record, "snack") is (group == "dessert")


def test_meal_filters_cannot_be_overridden_by_preferred_ingredients():
    records = [
        dish(1, "과일무스 테린", "후식", "닭고기 100g, 감자 100g"),
        dish(2, "실치오이 초절임", "반찬", "감자 100g"),
        dish(3, "백일송이 버섯볶음", "일품"),
        dish(4, "달걀볶음밥"),
    ]
    for time in ("breakfast", "lunch", "dinner"):
        payload = RecipeRecommendationRequest(
            meal_time=time,
            preferred_ingredients=["닭고기", "감자"],
            simple_cooking=True,
        )
        result = recommend(records, payload, Preferences(), [], {}, [], set())
        assert [c.record.recipe_id for c in result] == ["4"]
    assert not suitable_for_meal(dish(5, "떡볶이", "일품"), "breakfast")
    assert not suitable_for_meal(
        dish(6, "튀긴 닭", "일품", method="튀기기"), "breakfast"
    )


def test_simple_meals_include_familiar_complete_meals_and_honor_both_favorites():
    chicken = dish(
        1, "닭고기감자덮밥", ingredients="닭가슴살 100g, 감자 100g, 쌀 100g, 양파 20g"
    )
    plain = dish(2, "달걀볶음밥")
    assert simple_meal(chicken)
    assert simple_meal(plain)
    assert simple_meal(dish(6, "잔치국수", "일품", "국수 100g, 달걀 50g"))
    assert not simple_meal(dish(7, "두부구이", "반찬", "두부 100g", method="굽기"))
    assert not simple_meal(dish(8, "감자국", "국&찌개", "감자 100g, 두부 100g"))
    assert not simple_meal(dish(3, "오이무침", "반찬", "오이 100g", steps=1))
    assert not simple_meal(dish(4, "깐풍파스타", "일품"))
    assert not simple_meal(dish(5, "닭고기덮밥", method="튀기기"))
    request = RecipeRecommendationRequest(
        meal_time="dinner",
        preferred_ingredients=["닭고기", "감자"],
        simple_cooking=True,
    )
    ranked = recommend([plain, chicken], request, Preferences(), [], {}, [], set())
    assert ranked[0].record.recipe_id == "1"
    assert ranked[0].simple_match
    assert any("닭가슴살" in r and "감자" in r for r in ranked[0].reasons)


def test_two_familiar_and_one_new_dish_preserve_exclusions_and_rotate():
    records = [
        dish(i, name)
        for i, name in enumerate(
            ("달걀볶음밥", "채소비빔밥", "닭고기덮밥", "콩나물밥", "크림리조또밥"), 1
        )
    ]
    request = RecipeRecommendationRequest(meal_time="lunch", limit=3)
    first = recommend(records, request, Preferences(), [], {}, [], set())
    assert [c.familiar for c in first] == [True, True, False]
    assert any("오늘은 이런 요리" in reason for reason in first[2].reasons)
    recent = [(c.record.recipe_id, c.record.name) for c in first]
    second = recommend(records, request, Preferences(), [], {}, recent, set())
    assert {c.record.recipe_id for c in first[:2]}.isdisjoint(
        c.record.recipe_id for c in second[:2]
    )
    assert len({c.record.name for c in second}) == len(second)


def test_snacks_remain_available_without_being_promoted_to_meals():
    cake = dish(1, "사과 케이크", "후식")
    assert suitable_for_meal(cake, "snack")
    assert not suitable_for_meal(cake, "dinner")


def test_rice_suffix_does_not_make_an_unfamiliar_dish_a_home_meal():
    assert not familiar_home_meal(dish(30, "꽃밥"))
    assert familiar_home_meal(dish(31, "감자밥"))


def test_simple_meal_pool_preserves_favorites_without_picking_complex_alternatives():
    records = [
        dish(1, "닭고기감자덮밥", ingredients="닭가슴살 100g, 감자 100g, 쌀 100g"),
        dish(2, "감자국", "국&찌개", "감자 100g, 두부 100g"),
        dish(3, "달걀볶음밥"),
        dish(
            4,
            "닭고기감자비빔밥",
            ingredients="닭고기 100g, 감자 100g, 쌀 100g",
            steps=12,
        ),
        dish(5, "카레닭 룰라이드", "일품", "닭고기 100g, 감자 100g", steps=8),
        dish(6, "소고기감자덮밥", ingredients="소고기 100g, 감자 100g, 쌀 100g"),
    ]
    request = RecipeRecommendationRequest(
        meal_time="lunch",
        simple_cooking=True,
        preferred_ingredients=["닭고기", "감자"],
        limit=3,
    )
    ranked = recommend(records, request, Preferences(), [], {}, [], set())
    assert ranked[0].record.recipe_id == "1"
    assert {entry.record.recipe_id for entry in ranked} == {"1", "3", "6"}
    assert all(entry.simple_match for entry in ranked)


def test_rotation_prefers_a_fresh_dish_but_keeps_simple_meal_priority():
    quick = dish(1, "달걀볶음밥")
    unfamiliar = dish(2, "크림리조또밥")
    recent = [(quick.recipe_id, quick.name)]
    payload = RecipeRecommendationRequest(meal_time="lunch", limit=1)

    ranked = recommend(
        [quick, unfamiliar], payload, Preferences(), [], {}, recent, set()
    )
    assert ranked[0].record == unfamiliar

    payload.simple_cooking = True
    ranked = recommend(
        [quick, unfamiliar], payload, Preferences(), [], {}, recent, set()
    )
    assert ranked[0].record == quick
    assert ranked[0].simple_match
