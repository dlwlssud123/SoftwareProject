"""Adapt EPIS public recipe tables without inventing per-serving nutrient values."""

from __future__ import annotations

import re
from datetime import datetime

from agetech_data.collect.epis_recipes import SERVICE, TABLES, numeric_id
from agetech_data.textutil import clean_text, sha256_json

PROVIDER = "epis:TI_RECIPE"
ADAPTER_VERSION = "epis-recipe-v1"
CATEGORIES = {
    "밥": "밥",
    "만두/면류": "일품",
    "국": "국&찌개",
    "찌개/전골/스튜": "국&찌개",
    "떡/한과": "후식",
    "도시락/간식": "후식",
    "빵/과자": "후식",
    "음료": "후식",
    "샌드위치/햄버거": "일품",
    "그라탕/리조또": "일품",
    "양식": "일품",
    "피자": "일품",
}
METHODS = {
    "구이": "굽기",
    "볶음": "볶기",
    "조림": "끓이기",
    "찜": "찌기",
    "튀김/커틀릿": "튀기기",
    "국": "끓이기",
    "찌개/전골/스튜": "끓이기",
    "부침": "굽기",
}


def validate_snapshot(payload: dict) -> tuple[list[dict], dict]:
    """Verify all original detail rows, including their table counts and hashes."""
    if not isinstance(payload, dict):
        raise TypeError("EPIS complete snapshot object required")
    meta, items = payload.get("meta", {}), payload.get("items")
    if not isinstance(items, list) or not items or not isinstance(meta, dict):
        raise ValueError("EPIS complete snapshot required")
    if meta.get("service") != SERVICE or meta.get("complete") is not True:
        raise ValueError("EPIS complete three-table snapshot required")
    if not all(isinstance(item, dict) for item in items) or not isinstance(
        meta.get("tables"), dict
    ):
        raise ValueError("EPIS recipe objects and table metadata required")
    for item in items:
        if not isinstance(item.get("basic"), dict) or any(
            not isinstance(item.get(name), list)
            or not all(isinstance(row, dict) for row in item[name])
            for name in ("ingredients", "steps")
        ):
            raise ValueError("EPIS basic record and detail rows required")
    if (
        meta.get("item_count") != len(items)
        or meta.get("total_count") != len(items)
        or meta.get("items_sha256") != sha256_json(items)
    ):
        raise ValueError("EPIS snapshot count or checksum mismatch")
    if not isinstance(meta.get("fetched_at"), str):
        raise TypeError("EPIS snapshot time required")
    fetched = datetime.fromisoformat(meta["fetched_at"])
    if fetched.tzinfo is None:
        raise ValueError("EPIS snapshot time requires timezone")
    ids = [numeric_id(item["source_id"]) for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("EPIS duplicate recipe ID")
    tables = {
        "basic": [item["basic"] for item in items],
        "ingredients": [row for item in items for row in item["ingredients"]],
        "steps": [row for item in items for row in item["steps"]],
    }
    for name, rows in tables.items():
        rows.sort(key=lambda row: int(numeric_id(row.get("ROW_NUM"))))
        stored = meta.get("tables", {}).get(name, {})
        if not isinstance(stored, dict):
            raise TypeError("EPIS table metadata required")
        if (
            stored.get("service") != TABLES[name]
            or stored.get("total_count") != len(rows)
            or stored.get("sha256") != sha256_json(rows)
            or [numeric_id(row.get("ROW_NUM")) for row in rows]
            != [str(i + 1) for i in range(len(rows))]
        ):
            raise ValueError("EPIS detail table incomplete or modified")
    # Validate ownership and adapter-supported ordering before a DB transaction.
    for item in items:
        effective_recipe(item)
    return items, meta


def effective_recipe(item: dict) -> dict:
    sid = numeric_id(item["source_id"])
    basic = item["basic"]
    if numeric_id(basic.get("RECIPE_ID")) != sid:
        raise ValueError("EPIS recipe identity mismatch")
    ingredients, steps = item["ingredients"], item["steps"]
    if not isinstance(ingredients, list) or not isinstance(steps, list):
        raise TypeError("EPIS detail lists required")
    for row in (*ingredients, *steps):
        if numeric_id(row.get("RECIPE_ID")) != sid:
            raise ValueError("EPIS detail belongs to another recipe")
    ingredient_ids = [numeric_id(row.get("IRDNT_SN")) for row in ingredients]
    if len(ingredient_ids) != len(set(ingredient_ids)):
        raise ValueError("EPIS duplicate ingredient row")
    # Prefix the adapter ID so source-specific COOKRCP01 correction/mismatch rules
    # cannot accidentally apply to an unrelated EPIS recipe with the same number.
    category = clean_text(basic.get("TY_NM"))
    portions = clean_text(basic.get("QNT"))
    serving = re.fullmatch(r"([1-9][0-9]?(?:\.[0-9]+)?)\s*인분", portions)
    header = f"[{serving[1]}인분]\n" if serving else ""
    parts = [
        f"{clean_text(row.get('IRDNT_NM'))} {clean_text(row.get('IRDNT_CPCTY'))}".strip()
        for row in sorted(
            ingredients, key=lambda row: int(numeric_id(row.get("IRDNT_SN")))
        )
    ]
    duration = re.fullmatch(
        r"([1-9][0-9]{0,2})\s*분", clean_text(basic.get("COOKING_TIME"))
    )
    row = {
        "RCP_SEQ": f"epis:{sid}",
        "RCP_NM": clean_text(basic.get("RECIPE_NM_KO")),
        "RCP_PAT2": CATEGORIES.get(category, "반찬"),
        "RCP_WAY2": METHODS.get(category, ""),
        "RCP_PARTS_DTLS": header + ", ".join(parts),
        "EPIS_META": {
            "cuisine": clean_text(basic.get("NATION_NM")),
            "category": category,
            "difficulty": clean_text(basic.get("LEVEL_NM")),
            "cooking_minutes": int(duration[1]) if duration else None,
            "serving_text": portions,
            "energy_text": clean_text(basic.get("CALORIE")),
            "method_basis": "source_category",
        },
    }
    seen = set()
    for step in sorted(
        steps, key=lambda value: int(numeric_id(value.get("COOKING_NO")))
    ):
        no = int(numeric_id(step.get("COOKING_NO")))
        if no in seen or no > 20:
            raise ValueError("EPIS duplicate step or unsupported step number")
        seen.add(no)
        text = clean_text(step.get("COOKING_DC"))
        if text:
            row[f"MANUAL{no:02}"] = f"{no}. {text}"
    # CALORIE does not specify whether it applies to QNT or one serving. Keep its
    # original text as provenance, never put it into INFO_ENG or divide it by QNT.
    return row
