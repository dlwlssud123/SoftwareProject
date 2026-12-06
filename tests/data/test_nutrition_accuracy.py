"""계산 영양 점검(nutrition.accuracy) — 통계와 비교 기준."""

import pytest

from agetech_data.nutrition.accuracy import (
    analyze,
    compare_server,
    collect,
    grams_counted,
    ranks,
    ratio_summary,
    render,
    spearman,
)


def test_water_weight_is_counted_without_a_nutrient_contribution(sample_foods):
    row = {"RCP_SEQ": "7", "RCP_NM": "양파국", "RCP_PARTS_DTLS": "양파 100g, 물 900g",
           "MANUAL01": "1. 양파를 물에 넣고 끓인다", "INFO_ENG": "29", "INFO_WGT": "1000"}
    [record] = collect([row], sample_foods, ())
    assert record["complete"]
    assert record["grams"] == pytest.approx(1000)
    assert record["computed"]["energy_kcal"] == pytest.approx(29)
    assert analyze([record])["C"]["median_ratio"] == pytest.approx(1)


def test_water_does_not_include_excluded_or_unconverted_ingredients():
    recipe = {"ingredients": [
        {"grams": {"grams": 900}, "match": {"status": "water"}, "contribution": None},
        {"grams": {"grams": None}, "match": {"status": "water"}, "contribution": None},
        {"grams": {"grams": 100}, "match": {"status": "exact"}, "contribution": {"energy_kcal": 29}},
        {"grams": {"grams": 200}, "match": {"status": "excluded"}, "contribution": None},
        {"grams": {"grams": 15}, "match": {"status": "excluded", "rule": "recipe:counted_in_parts"},
         "contribution": None},
        {"grams": {"grams": 50}, "match": {"status": "unmapped"}, "contribution": None},
    ]}
    assert grams_counted(recipe) == 1000


def test_ranks_average_ties_and_spearman_direction():
    assert ranks([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    assert spearman([1, 2], [1, 2]) is None            # 너무 적으면 내지 않음
    assert spearman([1, 1, 1], [1, 2, 3]) is None      # 한쪽이 모두 같으면 정의되지 않음


def test_ratio_summary_skips_zero_source_and_counts_within_bands():
    s = ratio_summary([(110, 100), (200, 100), (50, 0)])
    assert s["n"] == 2 and s["median_ratio"] == pytest.approx(1.55)
    assert s["within_20"] == pytest.approx(0.5) and s["within_30"] == pytest.approx(0.5)


def _rec(rid, *, kcal, na, carb, prot, fat, grams, src, servings=None, weight=None, suspect=False, estimated=0.0):
    density = {"sodium_mg_per_1000kcal": na / kcal * 1000, "carbohydrate_energy_pct": carb * 400 / kcal,
               "protein_energy_pct": prot * 400 / kcal, "fat_energy_pct": fat * 900 / kcal}
    return {"id": rid, "name": rid, "complete": True, "servings": servings, "weight_g": weight, "suspect": suspect,
            "source": src, "computed": {"energy_kcal": kcal, "carbohydrate_g": carb, "protein_g": prot, "fat_g": fat,
                                        "sodium_mg": na},
            "density": density, "grams": grams, "energy_by_status": {"direct": kcal - estimated, "estimated": estimated}}


def _src(kcal, na, carb, prot, fat):
    return {"energy_kcal": kcal, "sodium_mg": na, "carbohydrate_g": carb, "protein_g": prot, "fat_g": fat}


def test_stated_servings_split_the_gap_into_weight_and_energy_density():
    # 2인분 재료 600 g, 600 kcal → 1인분 300 kcal. 원천 1인분은 150 g·150 kcal(1 kcal/g) — 같은 1g당 열량, 무게만 절반
    recs = [_rec(str(i), kcal=600, na=1200, carb=60, prot=30, fat=20, grams=600, servings=2, weight=150,
                 src=_src(150, 300, 15, 7.5, 5)) for i in range(3)]
    res = analyze(recs)
    a = res["A"]
    assert a["recipes"] == 3 and a["servings"] == {"2": 3}
    assert a["by_nutrient"]["energy_kcal"]["median_ratio"] == pytest.approx(2.0)
    assert a["weight"]["grams_per_serving_vs_source_weight"] == pytest.approx(2.0)
    assert a["weight"]["kcal_per_g_vs_source"] == pytest.approx(1.0)
    # 구성은 몇 인분이든 같다
    assert res["B"]["all"]["sodium_mg_per_1000kcal"]["median_ratio"] == pytest.approx(1.0)
    assert res["B"]["all"]["carbohydrate_energy_pct"]["median_abs_diff"] == pytest.approx(0.0)
    assert res["C"]["median_ratio"] == pytest.approx(1.0)
    assert res["D"]["median"] == pytest.approx(4.0)


def test_estimated_share_and_incomplete_recipes_are_left_out():
    recs = [_rec("1", kcal=100, na=100, carb=10, prot=5, fat=4, grams=100, src=_src(100, 100, 10, 5, 4), estimated=40),
            _rec("2", kcal=100, na=100, carb=10, prot=5, fat=4, grams=100, src=_src(100, 100, 10, 5, 4))]
    recs.append(dict(recs[1], id="3", complete=False))
    res = analyze(recs)
    assert res["recipes"] == 3 and res["complete"] == 2
    assert res["E"]["share"]["estimated"] == pytest.approx(0.2)
    assert (res["E"]["no_estimate"], res["E"]["over_30"]) == (1, 1)


def test_server_comparison_reports_differences_and_held_recipes():
    rec = _rec("10", kcal=100, na=100, carb=10, prot=5, fat=4, grams=100, src=_src(100, 100, 10, 5, 4))
    other = dict(rec, id="11")
    total = {"energy_kcal": 100.0, "carbohydrate_g": 10.0, "protein_g": 5.0, "fat_g": 4.0, "sodium_mg": 100.0}
    server = [{"recipe_id": "10", "computed_nutrition": {"total": total}},
              {"recipe_id": "11", "computed_nutrition": {"total": dict(total, energy_kcal=199.0)}},
              {"recipe_id": "12", "computed_nutrition": {"total": total}}]
    s = compare_server([rec, other], server)
    assert (s["both"], s["same"], s["differ"], s["server_only"], s["local_only"]) == (2, 1, ["11"], ["12"], [])
    # 12/05부터 서버에는 농정원 레시피(공개 ID epis:N)도 있다 — 숫자 정렬로 멈추지 않고 대조에서 뺀다
    s = compare_server([rec, other], server + [{"recipe_id": "epis:113", "computed_nutrition": {"total": total}},
                                               {"recipe_id": "epis:2", "computed_nutrition": None}])
    assert (s["server"], s["both"], s["server_only"], s["other_sources"]) == (3, 2, ["12"], 2)


def test_report_is_deterministic_and_lists_fixes():
    recs = [_rec(str(i), kcal=600, na=1200, carb=60, prot=30, fat=20, grams=600, servings=2, weight=150,
                 src=_src(150 + i, 300, 15, 7.5, 5)) for i in range(4)]
    res = analyze(recs)
    inputs = {"mapper_version": "v", "server_arg": "", "server": None,
              "recipes": {"path": "r.json", "sha256": "0" * 64, "corrections": 0},
              "nutrition": {"path": "n.json", "sha256": "1" * 64}}
    fixes = {"mismatch": [{"source_id": "587", "recipe_name": "두부 카프리제", "reason": "다른 요리"}],
             "batch": [{"source_id": "3579", "section": "양념(124g분량)", "raw_item": "고춧가루(25g)",
                        "action": "batch_share", "ratio": 0.121}]}
    a, b = render(inputs, res, fixes), render(inputs, res, fixes)
    assert a == b and "| 587 | 두부 카프리제 | 다른 요리 |" in a and "× 0.121" in a

