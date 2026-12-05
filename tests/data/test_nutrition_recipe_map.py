"""DB 활성 판본 → 레시피 재료 식품 매핑 행 (nutrition.recipe_map) — 백엔드 map_recipe_foods 의 입력."""

import json

from agetech_data.nutrition.build import build_recipe_nutrition
from agetech_data.nutrition.estimates import Estimates
from agetech_data.nutrition.recipe_map import food_records, map_sha256, recipe_map_rows
from agetech_data.recipes.validate import check_recipe


def _recipe(seq, parts):
    row = {"RCP_SEQ": seq, "RCP_NM": f"시험{seq}", "RCP_PARTS_DTLS": parts, "MANUAL01": "1. 만든다"}
    row.update({f"MANUAL{i:02d}": "" for i in range(2, 21)})
    return row


def _db_recipe(row):
    """DB recipe_ingredients.parsed 와 같은 형태(JSON 왕복)로 재료를 넘긴다."""
    check = json.loads(json.dumps(check_recipe(row).to_dict(), ensure_ascii=False))
    return {"recipe_id": check["source_id"], "ingredients": check["ingredients"]}


NO_EST = Estimates({}, {}, {}, None, None)   # 출처 있는 환산만 (추정 없음)
ENTRY = {"ingredient": "저염간장", "food_code": "P112-005000400-F002-001", "rationale": "저염 간장",
         "reviewed_by": "최재영", "reviewed_at": "2026-11-09"}


def test_db_shape_gives_the_same_result_as_the_file_build(sample_foods):
    rows = [_recipe("1", "양파 50g, 물 300ml, 감자 100g, 대파(1대), 저염간장 10g"),
            _recipe("2", "양파 50g, 다진 마늘 5g, 물 100ml")]
    expected = {r["source_id"]: r for r in build_recipe_nutrition(rows, sample_foods, (ENTRY,))}
    foods = food_records(json.loads(json.dumps([f.to_dict() for f in sample_foods], ensure_ascii=False)))
    got = recipe_map_rows([_db_recipe(r) for r in rows], foods, (ENTRY,))
    for row in got:
        ref = expected[row["recipe_id"]]
        assert [{k: v for k, v in i.items() if k != "review"} for i in row["ingredients"]] == ref["ingredients"]
        assert (row["computed"], row["coverage"], row["computed_missing"]) == (
            ref["computed"], ref["coverage"], ref["computed_missing"])


def test_reviewed_manual_mapping_carries_reviewer_and_order(sample_foods):
    recipe = _db_recipe(_recipe("1", "양파 50g, 저염간장 10g"))
    recipe["ingredients"].reverse()                        # DB 조회 순서와 무관하게 order_no 순
    [row] = recipe_map_rows([recipe], sample_foods, (ENTRY,))
    onion, soy = row["ingredients"]
    assert onion["order_no"] < soy["order_no"] and onion["review"] is None
    assert soy["match"]["status"] == "reviewed" and soy["review"] == {"by": "최재영", "on": "2026-11-09"}
    [curated] = recipe_map_rows([recipe], sample_foods, ({**ENTRY, "reviewed_by": None},))
    assert curated["ingredients"][1]["match"]["status"] == "curated" and curated["ingredients"][1]["review"] is None
    assert curated["content_sha256"] != row["content_sha256"]


def test_mapping_inherited_from_base_manual_entry_carries_its_reviewer(sample_foods):
    entry = {"ingredient": "감자", "food_code": "R102-001140001-0000", "rationale": "품종 미기재",
             "reviewed_by": "최재영", "reviewed_at": "2026-11-13"}
    [row] = recipe_map_rows([_db_recipe(_recipe("1", "감자다진것 50g, 다진 감자 20g, 감자채썬것 10g"))],
                            sample_foods, (entry,))
    assert [i["match"]["rule"] for i in row["ingredients"]] == ["손질+다진+manual", "다진+manual", "손질+manual"]
    assert all(i["match"]["status"] == "reviewed" and i["review"] == {"by": "최재영", "on": "2026-11-13"}
               for i in row["ingredients"])


def test_fragment_joined_name_carries_its_reviewer(sample_foods):
    # '미니' / '양배추(5개)' 는 '미니 양배추'로 매핑되므로 확인자도 그 항목에서 가져온다(재료 행 이름은 '양배추')
    entry = {"ingredient": "미니 양배추", "food_code": "R102-001140001-0000", "rationale": "방울양배추",
             "reviewed_by": "최재영", "reviewed_at": "2026-11-14"}
    [row] = recipe_map_rows([_db_recipe(_recipe("1", "양파 50g, 미니\n양배추(5개)"))], sample_foods, (entry,))
    cabbage = row["ingredients"][-1]
    assert cabbage["name"] == "미니 양배추" and cabbage["match"]["status"] == "reviewed"
    assert cabbage["review"] == {"by": "최재영", "on": "2026-11-14"}


def test_content_hash_tracks_food_values_and_map(sample_foods):
    recipe = _db_recipe(_recipe("1", "양파 50g"))
    [first] = recipe_map_rows([recipe], sample_foods, ())
    [again] = recipe_map_rows([recipe], sample_foods, ())
    assert first["content_sha256"] == again["content_sha256"]
    changed = [f.to_dict() for f in sample_foods]
    onion = next(f for f in changed if f["name"] == "양파, 생것")
    onion["nutrients"]["energy_kcal"] = (onion["nutrients"]["energy_kcal"] or 0) + 10
    [moved] = recipe_map_rows([recipe], food_records(changed), ())
    assert moved["content_sha256"] != first["content_sha256"]
    assert map_sha256(()) != map_sha256((ENTRY,))


def test_qualitative_seasonings_are_listed_and_kept_out_of_complete(sample_foods):
    # '약간·적당량'은 g을 지어내지 않는다. complete 는 엄격하게 두고, 그것만 빠졌는지를 따로 남긴다
    rows = [_recipe("1", "양파 50g, 소금 약간, 후춧가루 적당량"),
            _recipe("2", "양파 50g, 레몬(1개), 소금 약간"),
            _recipe("3", "양파 50g, 물 100ml")]
    got = {r["source_id"]: r["coverage"] for r in build_recipe_nutrition(rows, sample_foods, (), estimates=NO_EST)}
    assert (got["1"]["complete"], got["1"]["complete_except_qualitative"]) == (False, True)
    assert [(q["name"], q["amount_text"]) for q in got["1"]["qualitative_items"]] == [
        ("소금", "약간"), ("후춧가루", "적당량")]
    assert (got["2"]["complete"], got["2"]["complete_except_qualitative"]) == (False, False)  # 레몬 '1개'(환산표에 없음)
    assert (got["3"]["complete"], got["3"]["complete_except_qualitative"], got["3"]["qualitative_items"]) == (
        True, True, [])


def test_missing_items_say_why_and_excluded_items_count_as_zero(sample_foods):
    # 몰라서 뺀 재료는 이유와 함께 남기고, 먹지 않는 재료는 물처럼 0으로 쳐서 완전 판정을 막지 않는다
    entries = (
        {"ingredient": "월계수잎", "food_code": None, "exclude": "not_eaten", "rationale": "건져 냄"},
        {"ingredient": "튀김기름", "food_code": None, "rationale": "흡수량 모름"},
    )
    rows = [_recipe("1", "양파 50g, 월계수잎 1g, 물 100ml"),
            _recipe("2", "양파 50g, 튀김기름 200g, 이름없는재료 10g, 레몬(1개), 소금 약간")]
    got = {r["source_id"]: r for r in build_recipe_nutrition(rows, sample_foods, entries, estimates=NO_EST)}
    one = got["1"]["coverage"]
    assert one["complete"] and one["missing_items"] == []
    assert one["excluded_items"] == [{"name": "월계수잎", "amount_text": "1g", "note": "건져 냄"}]
    assert one["grams_converted"] == 50.0                       # 무게 비율에서도 물·월계수잎은 뺌
    assert [i["match"]["status"] for i in got["1"]["ingredients"]] == ["exact", "excluded", "water"]
    assert got["1"]["ingredients"][1]["match"]["rule"] == "manual:not_eaten"
    two = got["2"]["coverage"]
    assert not two["complete"] and [q["name"] for q in two["qualitative_items"]] == ["소금"]
    assert [(m["name"], m["reason"]) for m in two["missing_items"]] == [
        ("튀김기름", "no_food"), ("이름없는재료", "food_undecided"), ("레몬", "food_undecided")]
    assert two["missing_items"][0]["note"] == "흡수량 모름"
    # 식품은 정했지만 g을 모르는 재료 (개당 중량표에 '봉지'가 없음)
    [onion] = build_recipe_nutrition([_recipe("3", "양파 1봉지")], sample_foods, (),
                                     estimates=NO_EST)[0]["coverage"]["missing_items"]
    assert (onion["reason"], onion["amount_text"]) == ("grams_unknown", "1봉지") and "환산표에 없어" in onion["note"]


def test_recipe_item_overrides_drop_strained_broth_solids_and_scale_gross_weight(sample_foods, monkeypatch):
    from agetech_data.nutrition import build

    parts = "●육수 : 양파 50g, 감자 100g\n●재료 : 양파 50g"
    plain = recipe_map_rows([_db_recipe(_recipe("9", parts))], sample_foods, ())[0]
    overrides = {
        ("9", "육수", "양파 50g"): {"action": "not_eaten", "reason": "1단계 '체에 걸러'"},
        ("9", "육수", "감자 100g"): {"action": "edible_ratio", "ratio": 0.5, "reason": "손질 전 무게"},
    }
    monkeypatch.setattr(build, "load_item_overrides", lambda: overrides)
    [row] = recipe_map_rows([_db_recipe(_recipe("9", parts))], sample_foods, ())
    broth_onion, potato, onion = row["ingredients"]
    # 같은 원문('양파 50g')이라도 구획이 다르면 따로 — 육수의 양파만 0
    assert broth_onion["match"]["status"] == "excluded" and broth_onion["match"]["rule"] == "recipe:not_eaten"
    assert onion["match"]["status"] != "excluded" and onion["contribution"]
    assert potato["grams"]["grams"] == 50.0 and "가식부 0.5" in potato["grams"]["basis"]
    assert row["computed"]["energy_kcal"] < plain["computed"]["energy_kcal"]
    assert row["content_sha256"] != plain["content_sha256"]
    # 다른 레시피(같은 원문)는 그대로
    [other] = recipe_map_rows([_db_recipe(_recipe("8", parts))], sample_foods, ())
    assert other["computed"] == plain["computed"]


def test_recipe_item_overrides_match_the_collected_source():
    import pytest
    from agetech_data import paths
    from agetech_data.nutrition.build import load_item_overrides
    from agetech_data.recipes.correct import apply_corrections
    from agetech_data.recipes.validate import load_rows

    if not paths.RECIPES_ALL_RAW.is_file():
        pytest.skip("전체 레시피 수집본 없음(gitignore)")
    rows, _ = apply_corrections(load_rows(paths.RECIPES_ALL_RAW),
                                json.loads(paths.RECIPE_CORRECTIONS.read_text(encoding="utf-8")))
    sources = [(str(row["RCP_SEQ"]), row) for row in rows]
    overrides = load_item_overrides()
    if any(k[0].startswith("epis:") for k in overrides):
        # 농정원 줄은 공개 ID('epis:113')로 적는다 — 농정원 수집본의 한식 레시피 원문과 맞춰 본다
        from agetech_data.collect.epis_recipes import numeric_id
        from agetech_data.recipes.epis import effective_recipe, validate_snapshot
        from agetech_data.textutil import clean_text

        if not paths.EPIS_RECIPES_RAW.is_file():
            pytest.skip("농정원 레시피 수집본 없음(gitignore)")
        items, _ = validate_snapshot(json.loads(paths.EPIS_RECIPES_RAW.read_bytes().decode("utf-8-sig")))
        sources += [(f"epis:{numeric_id(item['source_id'])}", effective_recipe(item)) for item in items
                    if clean_text(item["basic"].get("NATION_NM")) == "한식"]
    lines = {}
    for recipe_id, row in sources:
        for ing in check_recipe(row).to_dict()["ingredients"]:
            key = (recipe_id, ing["section"] or "", ing["raw_item"])
            lines[key] = lines.get(key, 0) + 1
    assert overrides and all(lines.get(key) == 1 for key in overrides), [k for k in overrides if lines.get(k) != 1]


def test_part_of_a_separately_made_batch_is_scaled_and_its_usage_line_not_counted_twice(sample_foods, monkeypatch):
    from agetech_data.nutrition import build

    parts = "[주재료] 양파 50g, 양념 15g\n[양념(100g분량)] 감자 100g"
    plain = recipe_map_rows([_db_recipe(_recipe("7", parts))], sample_foods, ())[0]
    overrides = {
        ("7", "주재료", "양념 15g"): {"action": "counted_in_parts", "reason": "양념 구획 재료로 계산"},
        ("7", "양념(100g분량)", "감자 100g"): {"action": "batch_share", "ratio": 0.15, "reason": "100g 중 15g"},
    }
    monkeypatch.setattr(build, "load_item_overrides", lambda: overrides)
    [row] = recipe_map_rows([_db_recipe(_recipe("7", parts))], sample_foods, ())
    onion, usage, potato = row["ingredients"]
    assert usage["match"]["status"] == "excluded" and usage["match"]["rule"] == "recipe:counted_in_parts"
    assert potato["grams"]["grams"] == 15.0 and "사용 비율 0.15" in potato["grams"]["basis"]
    assert onion["contribution"] == plain["ingredients"][0]["contribution"]
    assert plain["ingredients"][2]["grams"]["grams"] == 100.0 and row["content_sha256"] != plain["content_sha256"]


def test_override_ratio_outside_zero_and_one_is_rejected(tmp_path):
    import pytest

    from agetech_data.nutrition.build import load_item_overrides

    bad = tmp_path / "overrides.json"
    bad.write_text(json.dumps({"items": [{"source_id": "1", "section": "", "raw_item": "감자 100g",
                                          "action": "batch_share", "ratio": 1.5, "reason": "x"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="사용 비율"):
        load_item_overrides.__wrapped__(bad)
