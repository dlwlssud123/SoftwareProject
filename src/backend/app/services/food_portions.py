"""Reject internally inconsistent AI portions, without rewriting ingredient amounts.

These generous ratios are validation guards, not standard serving sizes. Raw and
cooked weights differ; ambiguous estimates must be retried or entered manually.
"""

from agetech_data.nutrition.match import WATER_NAMES, norm

from app.core.errors import AppError

_COMPACT_DESSERTS = ("브륄레", "푸딩", "무스", "테린", "판나코타")


def validate_ingredient_portion(name: str, cooked_grams: int, ingredients) -> None:
    raw_total = sum(
        item.amount_g for item in ingredients if norm(item.name) not in WATER_NAMES
    )
    # Custards and mousses retain most of their ingredient mass. Other dishes
    # have a wider allowance for cooking losses; no lower bound assumes water uptake.
    compact = any(word in "".join(name.split()) for word in _COMPACT_DESSERTS)
    maximum = (
        cooked_grams * 1.5 + 20
        if compact
        else max(cooked_grams * 3, cooked_grams + 250)
    )
    if raw_total > maximum:
        raise AppError(
            502,
            "AI_PORTION_UNCERTAIN",
            "예상 재료량이 제안한 1인분과 크게 달라 계산하지 않았어요. 다시 시도하거나 음식 이름으로 찾아 주세요.",
            retryable=True,
        )
