import hashlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import median
from typing import get_args
from uuid import UUID

from agetech_data.nutrition.match import prep_alias
from agetech_data.textutil import nfc

from app.schemas.catalog import (
    Allergen,
    RecipeRecommendationRequest,
    RecipeRecord,
    SeasonalMatch,
)
from app.schemas.profile import Preferences
from app.services.recipe_suitability import (
    familiar_home_meal,
    meal_priority,
    recipe_group,
    simple_meal,
    suitable_for_meal,
)

RULES_VERSION = "meal-rules-10"
# Compare the portion-free values of the ingredient-based nutrition
# (food_nutrition_contract.md 3.2). The public per-serving figures have no
# serving basis and the ingredient lists feed different numbers of people, so
# comparing amounts would mostly compare portion sizes.
# The line is the median of every published recipe, not of the meal's candidates:
# snack candidates are desserts, and "lower than the other desserts" let a 60%-carb
# cake carry "탄수화물 비율이 낮은 편" for a diabetic user (meal-rules-8/9).
HEALTH_METRICS = {
    "hypertension": (
        "sodium_mg_per_1000kcal",
        "재료로 계산했을 때 같은 열량에 든 나트륨이 적은 편이에요.",
    ),
    "diabetes": (
        "carbohydrate_energy_pct",
        "재료로 계산했을 때 열량 중 탄수화물 비율이 낮은 편이에요.",
    ),
}

INGREDIENT_ALIASES = {"계란": "달걀"}


def _key(text: str | None) -> str:
    return "".join(nfc(text).casefold().split())


# An excluded ingredient that names an allergen category also drops recipes whose
# ingredient-name allergen check detected it: '돼지고기' must catch 삼겹살·베이컨, and
# '소고기' must catch recipes written with 쇠고기 — plain substring matching misses them.
ALLERGEN_WORDS = {_key(name): name for name in get_args(Allergen)} | {
    "소고기": "쇠고기",
    "달걀": "알류",
    "계란": "알류",
}


def named_allergens(names: Iterable[str]) -> set[str]:
    """Allergen categories named by free-text exclusions ('땅콩', '계란' → 알류).

    Callers treat them like a selected allergy (app.api.recipes.matches_allergies): a recipe
    whose check is incomplete or could contain it is left out too, not only detected ones.
    """
    return {
        ALLERGEN_WORDS[key] for name in names if (key := _key(name)) in ALLERGEN_WORDS
    }


def profile_allergens(preferences: Preferences) -> set[str]:
    """Every allergen a user's profile avoids: selected allergies and allergen-named exclusions."""
    return set(preferences.exclude_allergens) | named_allergens(
        preferences.excluded_ingredients
    )


def _tie_break(seed: str | None, recipe_id: str) -> tuple:
    # Equal scores used to fall back to the lowest recipe number, so every user got
    # the same few low-numbered recipes. A per user/day/meal seed keeps one user's
    # list stable within the day while different users and days see other recipes.
    if seed is None:
        return (int(recipe_id.rsplit(":", 1)[-1]), recipe_id)
    digest = hashlib.sha256(f"{seed}:{recipe_id}".encode()).hexdigest()
    return (digest, recipe_id)


def _ingredient_keys(name: str) -> set[str]:
    keys = {_key(name)}
    if alias := prep_alias(name):
        keys.add(_key(alias))
        name = alias
    for prefix in ("다진 ", "데친 ", "손질한 "):
        if name.startswith(prefix):
            keys.add(_key(name.removeprefix(prefix)))
    normalized = {INGREDIENT_ALIASES.get(key, key) for key in keys if key}
    if normalized & {"닭가슴살", "닭다리살", "닭안심", "닭살", "닭다리", "닭"}:
        normalized.add("닭고기")
    return normalized


def _preference_key(name: str) -> str:
    return min(
        _ingredient_keys(name), key=lambda value: (len(value), value), default=""
    )


def _featured_keys(rows: Iterable[tuple[str, str]]) -> tuple[set[str], set[str]]:
    ids, names = set(), set()
    for recipe_id, name in rows:
        ids.add(recipe_id)
        names.add(_key(name))
    return ids, names


@dataclass
class Candidate:
    record: RecipeRecord
    category: str
    score: int
    reasons: list[str]
    soft_match: bool
    simple_match: bool
    familiar: bool = False
    was_featured: bool = False
    featured_at_other_meal: bool = False
    has_favorite: bool = False


def _is_soft_menu(record: RecipeRecord) -> bool:
    name = _key(record.name)
    if name.endswith(("죽", "미음")) and not name.endswith(("반죽", "가죽")):
        return True
    method = _key(record.cooking_method)
    if method == "찌기" and name.endswith(("계란찜", "달걀찜", "두부찜")):
        return True
    if method == "끓이기" and name.endswith(("스프", "수프")):
        for step in record.steps:
            text = _key(step.text)
            blended = "믹서" in text and any(
                word in text for word in ("갈아", "간다", "간뒤")
            )
            if blended or ("으깨" in text and "체에거" in text):
                return True
    return False


def _density(record: RecipeRecord, field: str) -> float | None:
    # None (left out of the comparison) before mapping, or when an ingredient was
    # not computed or a food lacks the nutrient.
    computed = record.computed_nutrition
    return None if computed is None else getattr(computed.density, field)


def _health_lines(
    baseline: Iterable[RecipeRecord], conditions: Iterable[str]
) -> dict[str, float]:
    """Condition → median over the baseline; skipped when fewer than two values."""
    baseline = list(baseline)
    lines = {}
    for condition in dict.fromkeys(conditions):
        field, _ = HEALTH_METRICS[condition]
        values = [
            value
            for record in baseline
            if (value := _density(record, field)) is not None
        ]
        if len(set(values)) >= 2:
            lines[condition] = median(values)
    return lines


def recommend(
    records: Iterable[RecipeRecord],
    payload: RecipeRecommendationRequest,
    preferences: Preferences,
    recent_foods: Iterable[str],
    seasonal: dict[UUID, list[SeasonalMatch]],
    recently_featured: Iterable[tuple[str, str]],
    recently_eaten_revisions: set[UUID],
    seed: str | None = None,
    *,
    variation_seed: str = "",
    other_meal_featured: Iterable[tuple[str, str]] = (),
    health_baseline: Iterable[RecipeRecord] | None = None,
) -> list[Candidate]:
    """health_baseline: every published recipe (default: the records given)."""
    records = list(records)
    health_lines = _health_lines(
        records if health_baseline is None else health_baseline,
        payload.health_conditions,
    )
    excluded_names = (*payload.exclude_ingredients, *preferences.excluded_ingredients)
    exclusions = {
        key
        for name in excluded_names
        for key in {_key(name), *_ingredient_keys(name)}
        if key
    }
    excluded_allergens = named_allergens(excluded_names)
    preferred = tuple(
        dict.fromkeys(
            _preference_key(name)
            for name in (
                *payload.preferred_ingredients,
                *preferences.preferred_ingredients,
            )
            if _key(name)
        )
    )
    recent = {
        key for name in recent_foods for key in _ingredient_keys(name.partition(",")[0])
    }
    featured_ids, featured_names = _featured_keys(recently_featured)
    other_ids, other_names = _featured_keys(other_meal_featured)
    pool = []
    for record in records:
        if not suitable_for_meal(record, payload.meal_time):
            continue
        ingredients = set().union(
            *(_ingredient_keys(item.name) for item in record.ingredients)
        )
        category = record.category or ""
        ingredient_text = ingredients | {
            _key(record.ingredients_text),
            _key(record.name),
            *(_key(item.name_raw) for item in record.ingredients),
        }
        if exclusions and (
            not ingredients
            or any(name in source for name in exclusions for source in ingredient_text)
        ):
            continue
        if excluded_allergens & {d.allergen for d in record.allergens.detected}:
            continue
        names_by_key = {
            key: item.name
            for item in record.ingredients
            for key in _ingredient_keys(item.name)
        }
        favorites = [names_by_key[key] for key in preferred if key in names_by_key]
        time_match = True
        recent_match = (
            record.source.revision_id in recently_eaten_revisions
            or bool(ingredients & recent)
            or _key(record.name) in recent
        )
        soft_match = (preferences.soft_food or payload.soft_food) and _is_soft_menu(
            record
        )
        simple_match = payload.simple_cooking and simple_meal(record)
        familiar = familiar_home_meal(record)
        reasons = []
        if exclusions:
            reasons.append("선택한 제외 재료가 재료 목록에 표시되지 않아요.")
        if favorites:
            reasons.append(f"좋아하는 재료 {', '.join(favorites[:2])}가 들어 있어요.")
        if time_match:
            reasons.append("선택한 식사 시간에 맞는 메뉴 유형이에요.")
        if recipe_group(record) in ("soup", "protein"):
            reasons.append("밥과 함께 드실 수 있는 메뉴예요.")
        if familiar:
            reasons.append("익숙한 가정식 메뉴를 우선 골랐어요.")
        if soft_match:
            reasons.append("메뉴 이름과 조리법을 참고해 부드러운 요리로 골랐어요.")
        if simple_match:
            reasons.append(
                f"재료 {len(record.ingredients)}가지, 조리 {len(record.steps)}단계예요."
            )
        if recent and not recent_match and ingredients:
            reasons.append("최근 식사 기록에 이름이 일치하는 메뉴나 재료가 없어요.")
        score = (
            6 * min(len(favorites), 2)
            + 3 * int(time_match)
            + 4 * int(simple_match)
            + 3 * int(soft_match)
            + 2 * int(familiar)
            + max(0, 4 - meal_priority(record, payload.meal_time))
        )
        was_featured = (
            record.recipe_id in featured_ids or _key(record.name) in featured_names
        )
        score -= 7 * int(recent_match) + 5 * int(was_featured)
        if seasonal.get(record.source.revision_id):
            score += 1
            reasons.append("이달의 식재료가 들어 있어요.")
        pool.append(
            Candidate(
                record,
                category,
                score,
                reasons,
                soft_match,
                simple_match,
                familiar,
                was_featured,
                record.recipe_id in other_ids or _key(record.name) in other_names,
                bool(favorites),
            )
        )

    for condition, middle in health_lines.items():
        field, reason = HEALTH_METRICS[condition]
        for entry in pool:
            value = _density(entry.record, field)
            if value is not None and value < middle:
                entry.score += 2
                entry.reasons.append(reason)

    used_categories: Counter[str] = Counter()
    used_names: set[str] = set()
    results = []
    while pool and len(results) < payload.limit:
        # Honor quick-meal intent before novelty/favorite scores. Favorites still
        # rank within this pool; only a shortage permits a clearly warned fallback.
        available = (
            [entry for entry in pool if entry.simple_match]
            if payload.simple_cooking
            else pool
        ) or pool
        # Rotate inside the eligible pool before choosing a familiar or new dish.
        # A repeated quick meal still beats a complex meal for quick requests.
        available = [
            entry for entry in available if not entry.was_featured
        ] or available
        fresh = [entry for entry in available if not entry.featured_at_other_meal]
        # For the first result, keep the normal scoring pool if rotating would
        # remove every match for the user's preferred ingredients.
        if (
            results
            or not any(entry.has_favorite for entry in available)
            or any(entry.has_favorite for entry in fresh)
        ):
            available = fresh or available
        # Two familiar dishes followed by one discovery, when both groups exist.
        # All candidates have already passed meal-time and exclusion checks.
        familiar_slot = len(results) % 3 != 2
        eligible = [
            entry for entry in available if entry.familiar == familiar_slot
        ] or available
        best = min(
            eligible,
            key=lambda entry: (
                -entry.score + 4 * used_categories[entry.category],
                *_tie_break(variation_seed or seed, entry.record.recipe_id),
            ),
        )
        pool.remove(best)
        name = _key(best.record.name)
        if name in used_names:
            continue
        used_names.add(name)
        used_categories[best.category] += 1
        if not best.familiar and payload.meal_time != "snack":
            best.reasons.append("오늘은 이런 요리 어떠세요? 새로운 메뉴로 제안해요.")
        results.append(best)
        pool = [entry for entry in pool if _key(entry.record.name) not in used_names]
    return results
