"""Conservative menu roles shared by browsing and meal recommendations.

These labels describe dishes, not nutritional adequacy or medical suitability.
Keep side dishes searchable without presenting them as a whole meal.
"""

import re

from app.schemas.catalog import RecipeRecord

GROUPS = ("rice", "soup", "noodles", "protein", "side", "dessert")
_DESSERT_ENDINGS = (
    "핫도그",
    "잡곡강정",
    "쌀강정",
    "견과강정",
    "빙수",
    "쿠키",
    "케이크",
    "아이스크림",
    "푸딩",
    "초콜릿",
    "젤리",
    "타르트",
    "브륄레",
    "브라우니",
    "스무디",
    "식혜",
)
_FAMILIAR = (
    "쌀밥",
    "현미밥",
    "잡곡밥",
    "보리밥",
    "콩밥",
    "흑미밥",
    "감자밥",
    "고구마밥",
    "버섯밥",
    "볶음밥",
    "비빔밥",
    "콩나물밥",
    "오곡밥",
    "주먹밥",
    "김밥",
    "덮밥",
    "달걀죽",
    "계란죽",
    "닭죽",
    "채소죽",
    "야채죽",
    "호박죽",
    "전복죽",
    "새우죽",
    "소고기죽",
    "쇠고기죽",
    "참치죽",
    "흰죽",
    "쌀죽",
    "미음",
    "미역국",
    "뭇국",
    "무국",
    "콩나물국",
    "된장국",
    "시금치국",
    "감잣국",
    "감자국",
    "북엇국",
    "북어국",
    "황태국",
    "달걀국",
    "계란국",
    "떡국",
    "만둣국",
    "만두국",
    "된장찌개",
    "김치찌개",
    "순두부찌개",
    "두부찌개",
    "잔치국수",
    "칼국수",
    "수제비",
    "비빔국수",
    "소면",
    "우동",
    "불고기",
    "제육볶음",
    "닭볶음탕",
    "닭찜",
    "생선구이",
    "고등어구이",
    "고등어조림",
    "갈치조림",
    "삼치구이",
    "두부조림",
    "두부구이",
    "달걀찜",
    "계란찜",
    "달걀말이",
    "계란말이",
    "감자조림",
    "감자볶음",
    "애호박볶음",
    "잡채",
)
_UNFAMILIAR = (
    "깐풍",
    "테린",
    "무스",
    "향향",
    "봄옷",
    "리조또",
    "파스타",
    "탄두리",
    "콜리플라워",
    "크로켓",
    "크림",
    "냉스프",
    "냉수프",
    "스테이크",
)
_HARD_METHODS = ("튀기", "오븐", "훈제", "숙성", "발효")
_HANDS_ON_PREPARATION = re.compile(
    r"반죽(?:할|하|한|해|을만들)|반죽을.{0,16}(?:치대|치댄|밀어)"
    r"|육수(?:를)?(?:직접)?(?:우려|우리|낸다|내어|내고|끓여만들)"
)
_SPECIAL_INGREDIENTS = (
    "생크림",
    "휘핑크림",
    "트러플",
    "캐비아",
    "아보카도",
    "코코넛밀크",
    "라이스페이퍼",
    "발사믹",
    "칠리소스",
)


def name_key(name: str) -> str:
    return re.sub(r"\s+", "", name).casefold()


def recipe_group(record: RecipeRecord) -> str:
    name = name_key(record.name)
    # Mousse and terrine can be savory, and a short substring can belong
    # to a different dish entirely (후무스, 마마무스프, 잡곡강정밥).
    if record.category == "후식" or name.endswith(_DESSERT_ENDINGS):
        return "dessert"
    if record.category == "국&찌개" or name.endswith(
        ("국", "탕", "찌개", "전골", "스프", "수프")
    ):
        return "soup"
    if any(
        word in name
        for word in (
            "국수",
            "수제비",
            "우동",
            "파스타",
            "스파게티",
            "냉면",
            "라면",
            "쫄면",
        )
    ):
        return "noodles"
    if record.category == "밥" or (
        name.endswith(("밥", "죽", "미음")) and not name.endswith(("반죽", "가죽"))
    ):
        return "rice"
    if any(word in name for word in ("샐러드", "무침", "절임", "장아찌", "김치")):
        return "side"
    if any(word in name for word in ("채소볶음", "버섯볶음", "감자볶음", "애호박볶음")):
        return "side"
    if record.category == "일품" or any(
        word in name
        for word in (
            "닭",
            "고기",
            "불고기",
            "고등어",
            "삼치",
            "갈치",
            "생선",
            "두부",
            "달걀",
            "계란",
        )
    ):
        return "protein"
    return "side"


def suitable_for_meal(record: RecipeRecord, meal_time: str) -> bool:
    group = recipe_group(record)
    if meal_time == "snack":
        return group == "dessert"
    if group in ("side", "dessert"):
        return False
    if meal_time == "breakfast" and (
        "튀기" in (record.cooking_method or "")
        or any(
            word in record.name
            for word in ("떡볶이", "라볶이", "라면", "쫄면", "매운", "불닭")
        )
    ):
        return False
    return True


def meal_priority(record: RecipeRecord, meal_time: str) -> int:
    """Smaller is earlier; browsing still lets users choose other dish types."""
    if not suitable_for_meal(record, meal_time):
        return 100
    group = recipe_group(record)
    if meal_time == "breakfast":
        if name_key(record.name).endswith(("죽", "미음")):
            return 0
        return {"soup": 1, "rice": 2, "noodles": 3, "protein": 4}[group]
    if meal_time == "lunch":
        return 0 if group in ("rice", "noodles") else 1
    if meal_time == "dinner":
        return 0 if group in ("soup", "protein") else 1
    return 0


def familiar_home_meal(record: RecipeRecord) -> bool:
    name = name_key(record.name)
    return (
        recipe_group(record) != "dessert"
        and not any(word in name for word in _UNFAMILIAR)
        and any(name.endswith(word) for word in _FAMILIAR)
    )


def simple_meal(record: RecipeRecord) -> bool:
    # Recommendations show one recipe as a meal, so soups and protein dishes that
    # normally need rice or side dishes must not count as a complete quick meal.
    # Existing public sources do not consistently give durations, so never invent
    # a number of minutes.
    if recipe_group(record) not in ("rice", "noodles"):
        return False
    preparation = record.preparation
    if preparation and (
        (preparation.cooking_minutes is not None and preparation.cooking_minutes > 30)
        or preparation.difficulty in ("어려움", "고급", "어려워요")
    ):
        return False
    if (
        not familiar_home_meal(record)
        or not record.ingredients
        or record.missing_step_nos
    ):
        return False
    method = record.cooking_method or ""
    steps = " ".join(step.text for step in record.steps)
    if any(word in method or word in steps for word in _HARD_METHODS):
        return False
    if any(_HANDS_ON_PREPARATION.search(name_key(step.text)) for step in record.steps):
        return False
    if any(
        word in item.name
        for item in record.ingredients
        for word in _SPECIAL_INGREDIENTS
    ):
        return False
    return len(record.ingredients) <= 10 and 1 <= len(record.steps) <= 6
