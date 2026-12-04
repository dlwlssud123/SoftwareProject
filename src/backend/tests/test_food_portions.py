from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.foods import food_record
from app.core.errors import AppError
from app.schemas.ai import IngredientInference
from app.services.food_portions import validate_ingredient_portion


def ingredients(**amounts):
    return IngredientInference(
        ingredients=[
            {"name": name, "amount_g": float(amount)}
            for name, amount in amounts.items()
        ]
    ).ingredients


def test_large_custard_batch_is_not_published_as_one_small_serving():
    batch = ingredients(생크림=300, 달걀노른자=100, 설탕=80, 버터=10)
    before = [i.model_dump() for i in batch]
    with pytest.raises(AppError) as raised:
        validate_ingredient_portion("크림 브륄레", 150, batch)
    assert raised.value.code == "AI_PORTION_UNCERTAIN"
    assert raised.value.status_code == 502
    assert [i.model_dump() for i in batch] == before  # Never silently scale quantities.


def test_valid_estimates_allow_raw_cooked_differences_and_ignore_cooking_water():
    validate_ingredient_portion(
        "크림브륄레", 150, ingredients(생크림=90, 달걀노른자=20, 설탕=15)
    )
    validate_ingredient_portion("쌀밥", 200, ingredients(쌀=80, 끓는물=900))
    validate_ingredient_portion("고기구이", 200, ingredients(쇠고기=300, 식용유=5))


def test_large_general_recipe_batch_is_rejected_without_inventing_a_serving():
    with pytest.raises(AppError):
        validate_ingredient_portion(
            "닭고기볶음밥", 200, ingredients(쌀=600, 닭고기=500)
        )


def test_food_description_uses_real_public_metadata_only():
    food = SimpleNamespace(id=uuid4(), provider="test", food_code="A")
    revision = SimpleNamespace(
        id=uuid4(),
        name="밀크티/버블티",
        raw_sha256="0" * 64,
        basis_amount=100,
        basis_unit="g",
        basis_text="100g",
        nutrients={"energy_kcal": 70},
        quality_flags=[],
        normalized={
            "category1": "음료",
            "ref_name": "밀크티",
            "db_class": "분석자료",
            "source_name": "식품의약품안전처",
        },
    )
    result = food_record(food, revision, datetime.now(UTC))
    assert result.description == "밀크티 · 분석자료 · 식품의약품안전처"
    revision.normalized = {
        "ref_name": "밀크티/버블티",
        "db_class": "",
        "source_name": None,
    }
    assert food_record(food, revision, datetime.now(UTC)).description is None
