"""Review duplicate candidates; never merge, overwrite, or delete source recipes.

Requires a complete three-table EPIS snapshot. Names alone cannot confirm duplicates.
"""

import argparse
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from agetech_data import paths
from agetech_data.recipes.correct import apply_corrections
from agetech_data.recipes.epis import effective_recipe, validate_snapshot
from agetech_data.recipes.validate import check_recipe, load_payload

_COMMON = {"물", "소금", "설탕", "후추", "식용유", "참기름", "간장", "다진마늘", "마늘"}


def _name(text):
    # Only orthographic equivalents, never remove primary ingredients or cooking methods.
    text = re.sub(r"[^0-9a-z가-힣]", "", str(text).casefold())
    return text.replace("계란", "달걀").replace("쇠고기", "소고기")


def _dish(row):
    checked = check_recipe(row)
    ingredients = {}
    repeated = set()
    for item in checked.ingredients.ingredients:
        key = _name(item.name)
        if not key:
            continue
        if key in ingredients:
            repeated.add(key)
        ingredients[key] = item
    return {
        "id": checked.source_id,
        "name": checked.name,
        "name_key": _name(checked.name),
        "ingredients": ingredients,
        "repeated": repeated,
        "servings": checked.nutrition.ingredient_servings,
        "steps": _name(" ".join(step.text_clean for step in checked.steps.steps)),
        "complete": checked.status != "hold" and not checked.steps.missing_nos,
    }


def _amounts(left, right):
    """Only explicit same-unit quantities and explicit portion counts are comparable."""
    if not left["servings"] or not right["servings"]:
        return {"state": "unknown", "reason": "인분 기준이 없어 분량 비교 불가"}
    if left["repeated"] or right["repeated"]:
        return {"state": "unknown", "reason": "같은 재료의 복수 표기는 직접 확인 필요"}
    a, b = left["ingredients"], right["ingredients"]
    if set(a) != set(b) or not a:
        return {"state": "different", "reason": "재료 구성이 다름"}
    ratios = []
    for key, item in a.items():
        other = b[key]
        if (
            item.amount_kind != "measured"
            or other.amount_kind != "measured"
            or item.amount is None
            or other.amount is None
            or not item.unit
            or item.unit != other.unit
            or item.amount <= 0
            or other.amount <= 0
        ):
            return {
                "state": "unknown",
                "reason": "동일 단위의 명시적 수량이 없는 재료 포함",
            }
        x, y = item.amount / left["servings"], other.amount / right["servings"]
        ratios.append(abs(x - y) / max(x, y))
    return {
        "state": "close" if max(ratios) <= 0.1 else "different",
        "reason": "원문 인분당 동일 단위 수량 비교",
        "max_relative_difference": round(max(ratios), 3),
    }


def compare(legacy_rows, epis_items):
    legacy = [_dish(row) for row in legacy_rows]
    candidates = []
    for item in epis_items:
        new = _dish(effective_recipe(item))
        if not new["name_key"]:
            continue
        matches = []
        for old in legacy:
            if not old["name_key"]:
                continue
            name_similarity = SequenceMatcher(
                None, old["name_key"], new["name_key"]
            ).ratio()
            a, b = set(old["ingredients"]) - _COMMON, set(new["ingredients"]) - _COMMON
            overlap = len(a & b) / len(a | b) if a | b else 0
            same_name = old["name_key"] == new["name_key"]
            if (
                not same_name
                and name_similarity < 0.65
                and not (overlap >= 0.6 and len(a & b) >= 2)
            ):
                continue
            step_similarity = (
                SequenceMatcher(None, old["steps"], new["steps"]).ratio()
                if old["steps"] and new["steps"]
                else None
            )
            amounts = _amounts(old, new)
            strong = (
                same_name
                and overlap >= 0.85
                and step_similarity is not None
                and step_similarity >= 0.85
                and amounts["state"] == "close"
                and old["complete"]
                and new["complete"]
            )
            matches.append(
                {
                    "legacy_id": old["id"],
                    "legacy_name": old["name"],
                    "classification": "strong_duplicate_candidate"
                    if strong
                    else "manual_review",
                    "same_normalized_name": same_name,
                    "name_similarity": round(name_similarity, 3),
                    "ingredient_similarity": round(overlap, 3),
                    "shared_primary_ingredients": sorted(a & b),
                    "steps_similarity": round(step_similarity, 3)
                    if step_similarity is not None
                    else None,
                    "amount_comparison": amounts,
                }
            )
        matches.sort(
            key=lambda m: (
                not m["same_normalized_name"],
                -m["ingredient_similarity"],
                -m["name_similarity"],
                m["legacy_id"],
            )
        )
        candidates.append(
            {"epis_id": new["id"], "epis_name": new["name"], "candidates": matches[:3]}
        )
    return {
        "review_required": True,
        "automatic_merge": False,
        "legacy_count": len(legacy),
        "epis_count": len(epis_items),
        "recipes_with_candidates": sum(bool(row["candidates"]) for row in candidates),
        "items": candidates,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", type=Path, default=paths.RECIPES_ALL_RAW)
    parser.add_argument("--epis", type=Path, default=paths.EPIS_RECIPES_RAW)
    parser.add_argument("--corrections", type=Path, default=paths.RECIPE_CORRECTIONS)
    parser.add_argument(
        "--output",
        type=Path,
        default=paths.PROCESSED_DIR / "epis_duplicate_review.json",
    )
    args = parser.parse_args(argv)
    try:
        rows, _ = load_payload(args.legacy)
        rows, _ = apply_corrections(
            rows, json.loads(args.corrections.read_text(encoding="utf-8-sig"))
        )
        items, _ = validate_snapshot(
            json.loads(args.epis.read_text(encoding="utf-8-sig"))
        )
        result = compare(
            rows, [item for item in items if item["basic"].get("NATION_NM") == "한식"]
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(
            1,
            f"Comparison failed ({type(error).__name__}); complete snapshots required.\n",
        )
    print(
        f"EPIS {result['epis_count']} · review candidates {result['recipes_with_candidates']}; no source changed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
