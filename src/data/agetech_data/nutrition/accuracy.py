"""계산 영양 점검 — 재료로 계산한 레시피 영양을 원천(식품안전나라 COOKRCP01)이 적은 1인분 값과 대조한다.

    uv run --no-sync python -m agetech_data.nutrition.accuracy
    uv run --no-sync python -m agetech_data.nutrition.accuracy --server-json <서버 /api/v1/recipes 전체 덤프>

원천 영양(INFO_ENG 등)은 1인분으로 보이지만 기준량 명세가 없어(recipe_contract.md) 정답이 아니다. 그래서
절대량 하나로 판단하지 않고 아래를 따로 본다.

A. 재료 원문에 'N인분'이 적힌 레시피: 계산 합계 ÷ N 과 원천 값(절대량). 원천 1인분 중량(INFO_WGT)이 있으면
   차이를 무게(재료 g ÷ N ÷ INFO_WGT)와 1g당 열량(계산 kcal/g ÷ 원천 kcal/g)으로 나눈다.
B. 전체: 분량과 상관없는 구성(나트륨 밀도·탄단지 열량 비율) — 순위상관과 차이.
C. 원천 1인분 중량이 있는 전체 레시피의 1g당 열량.
D. 원천 1인분이 레시피 전체의 몇 분의 1인지(계산 열량 ÷ 원천 열량).
E. 계산 열량이 기대는 분량 근거(원문 g·출처 있는 개당 무게·추정).

대상은 노출 보류(hold)가 아니고 재료가 모두 계산된(complete) 레시피 — DB 게시·앱 계산 영양과 같은 기준.
--server-json 을 주면 서버가 내보내는 계산 영양이 이 계산과 같은지도 본다(재현성).
같은 입력이면 같은 출력(생성 시각을 넣지 않음).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from pathlib import Path

from agetech_data import paths
from agetech_data.nutrition.build import (
    apply_corrections,
    build_recipe_nutrition,
    load_item_overrides,
)
from agetech_data.nutrition.foods import clean_foods
from agetech_data.nutrition.match import load_ingredient_map
from agetech_data.nutrition.recipe_map import MAPPER_VERSION
from agetech_data.recipes.report import _table
from agetech_data.recipes.validate import check_recipe, load_ingredient_mismatch, load_rows

NUTRIENTS = [("energy_kcal", "열량"), ("carbohydrate_g", "탄수화물"), ("protein_g", "단백질"),
             ("fat_g", "지방"), ("sodium_mg", "나트륨")]
# 분량과 상관없는 구성 — build.DENSITY 와 같은 식(열량 = 원천 열량, 다량 영양소 4·4·9 kcal/g)
COMPOSITION = [("sodium_mg_per_1000kcal", "나트륨 밀도 (mg/1,000 kcal)", "sodium_mg", 1000.0),
               ("carbohydrate_energy_pct", "탄수화물 열량 비율 (%)", "carbohydrate_g", 400.0),
               ("protein_energy_pct", "단백질 열량 비율 (%)", "protein_g", 400.0),
               ("fat_energy_pct", "지방 열량 비율 (%)", "fat_g", 900.0)]
GRAM_LABEL = {"direct": "원문 g 그대로", "direct_paren": "원문 괄호 안의 g", "unit_weight": "개당 중량표(출처 있음)",
              "approx_ml": "mL → 1mL≈1g", "estimated": "추정(출처 없는 분량 — estimated_amounts.json)"}


# ---------- 통계 (표준 라이브러리만) ----------
def ranks(xs: list[float]) -> list[float]:
    """같은 값은 평균 순위."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    out = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = ranks(a), ranks(b)
    ma, mb = statistics.fmean(ra), statistics.fmean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb, strict=True))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return num / den if den else None


def quantile(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def ratio_summary(pairs: list[tuple[float, float]]) -> dict:
    """(계산, 원천) 쌍 → 비율·절대 백분율 오차·순위상관. 원천이 0이면 뺀다."""
    pairs = [(c, s) for c, s in pairs if s]
    if not pairs:
        return {"n": 0}
    ratios = [c / s for c, s in pairs]
    ape = [abs(c - s) / s for c, s in pairs]
    return {
        "n": len(pairs),
        "median_ratio": statistics.median(ratios),
        "q1_ratio": quantile(ratios, .25), "q3_ratio": quantile(ratios, .75),
        "median_ape": statistics.median(ape),
        "within_20": sum(e <= .2 for e in ape) / len(ape),
        "within_30": sum(e <= .3 for e in ape) / len(ape),
        "spearman": spearman([c for c, _ in pairs], [s for _, s in pairs]),
    }


def diff_summary(pairs: list[tuple[float, float]]) -> dict:
    """(계산, 원천) 쌍 → %p 차이·순위상관."""
    if not pairs:
        return {"n": 0}
    diffs = [c - s for c, s in pairs]
    return {
        "n": len(pairs),
        "median_abs_diff": statistics.median(abs(d) for d in diffs),
        "median_diff": statistics.median(diffs),
        "within_10": sum(abs(d) <= 10 for d in diffs) / len(diffs),
        "spearman": spearman([c for c, _ in pairs], [s for _, s in pairs]),
    }


# ---------- 입력 → 레시피별 비교 행 ----------
def grams_counted(recipe: dict) -> float:
    """계산에 들어간 재료 g 합(먹지 않는 재료·환산 못 한 재료 제외, 물 포함)."""
    return sum(i["grams"]["grams"] or 0 for i in recipe["ingredients"]
               if (i.get("contribution") is not None or i.get("match", {}).get("status") == "water")
               and i["grams"].get("grams"))


def energy_by_gram_status(recipe: dict) -> dict[str, float]:
    out: dict[str, float] = {}
    for i in recipe["ingredients"]:
        e = (i.get("contribution") or {}).get("energy_kcal") or 0.0
        if e:
            out[i["grams"]["status"]] = out.get(i["grams"]["status"], 0.0) + e
    return out


def collect(rows: list[dict], foods, entries) -> list[dict]:
    """보완표를 적용한 원천 행 → 게시 대상(hold 아님) 레시피마다 원천 1인분 값과 계산 값."""
    checks = {c.source_id: c for c in map(check_recipe, rows)}
    out = []
    for rec in build_recipe_nutrition(rows, foods, entries):
        chk = checks[rec["source_id"]]
        if chk.status == "hold":
            continue
        n = chk.nutrition
        out.append({
            "id": rec["source_id"], "name": rec["name"], "complete": rec["coverage"]["complete"],
            "servings": n.ingredient_servings, "weight_g": n.serving_weight_g, "suspect": n.suspect,
            "source": {k: n.values.get(k) for k, _ in NUTRIENTS},
            "computed": {k: rec["computed"].get(k) for k, _ in NUTRIENTS},
            "density": rec["density"], "grams": grams_counted(rec),
            "energy_by_status": energy_by_gram_status(rec),
        })
    return out


def source_composition(src: dict, key_nutrient: str, factor: float) -> float | None:
    kcal, v = src.get("energy_kcal"), src.get(key_nutrient)
    return None if not kcal or v is None else v * factor / kcal


# ---------- 분석 ----------
def analyze(records: list[dict], server: list[dict] | None = None) -> dict:
    done = [r for r in records if r["complete"]]
    out: dict = {"recipes": len(records), "complete": len(done), "suspect": sum(r["suspect"] for r in done)}

    # A. 'N인분'이 적힌 레시피 — 절대량
    stated = [r for r in done if r["servings"]]
    a: dict = {"recipes": len(stated), "servings": {}}
    for r in stated:
        key = f"{r['servings']:g}"
        a["servings"][key] = a["servings"].get(key, 0) + 1
    a["by_nutrient"] = {k: ratio_summary([(r["computed"][k] / r["servings"], r["source"][k]) for r in stated
                                          if r["computed"][k] is not None and r["source"][k] is not None])
                        for k, _ in NUTRIENTS}
    weighed = [r for r in stated if r["weight_g"] and r["grams"] and r["source"]["energy_kcal"]]
    a["weight"] = {
        "n": len(weighed),
        "grams_per_serving_vs_source_weight": statistics.median(
            r["grams"] / r["servings"] / r["weight_g"] for r in weighed) if weighed else None,
        "kcal_per_g_vs_source": statistics.median(
            (r["computed"]["energy_kcal"] / r["grams"]) / (r["source"]["energy_kcal"] / r["weight_g"])
            for r in weighed) if weighed else None,
    }
    out["A"] = a

    # B. 구성 — 전체·원천 이상 의심 제외
    b = {}
    for label, keep in (("all", lambda r: True), ("not_suspect", lambda r: not r["suspect"])):
        part = {}
        for key, _name, nutrient, factor in COMPOSITION:
            pairs = [(float(r["density"][key]), s) for r in done if keep(r) and r["density"].get(key) is not None
                     and (s := source_composition(r["source"], nutrient, factor)) is not None]
            part[key] = ratio_summary(pairs) if key == "sodium_mg_per_1000kcal" else diff_summary(pairs)
        b[label] = part
    out["B"] = b

    # C. 1g당 열량 — 원천 1인분 중량이 있는 레시피
    dens = [(r["computed"]["energy_kcal"] / r["grams"], r["source"]["energy_kcal"] / r["weight_g"])
            for r in done if r["weight_g"] and r["grams"] and r["source"]["energy_kcal"]]
    out["C"] = ratio_summary(dens)

    # D. 원천 1인분 = 레시피 전체의 몇 분의 1
    implied = [r["computed"]["energy_kcal"] / r["source"]["energy_kcal"] for r in done
               if r["source"]["energy_kcal"] and r["computed"]["energy_kcal"]]
    out["D"] = {"n": len(implied), "median": statistics.median(implied), "q1": quantile(implied, .25),
                "q3": quantile(implied, .75), "p10": quantile(implied, .1), "p90": quantile(implied, .9)} if implied else {"n": 0}

    # E. 분량 근거별 열량 몫
    total: dict[str, float] = {}
    est_share = []
    for r in done:
        for k, v in r["energy_by_status"].items():
            total[k] = total.get(k, 0.0) + v
        e = sum(r["energy_by_status"].values())
        if e:
            est_share.append(r["energy_by_status"].get("estimated", 0.0) / e)
    all_e = sum(total.values()) or 1.0
    out["E"] = {"share": {k: v / all_e for k, v in sorted(total.items(), key=lambda kv: -kv[1])},
                "recipes": len(est_share), "no_estimate": sum(x == 0 for x in est_share),
                "over_10": sum(x > .1 for x in est_share), "over_30": sum(x > .3 for x in est_share)}

    if server is not None:
        out["server"] = compare_server(records, server)
    return out


def _recipe_order(rid: str) -> tuple:
    """식품안전나라 숫자 ID는 숫자 순, 그 밖의 공개 ID(농정원 'epis:N')는 뒤에 출처·숫자 순."""
    prefix, _, number = rid.rpartition(":")
    return (prefix, int(number) if number.isdigit() else 0, rid)


def compare_server(records: list[dict], server: list[dict]) -> dict:
    """서버 /api/v1/recipes 항목의 computed_nutrition.total 과 이 계산(반올림 0.1).

    이 계산은 식품안전나라 수집본이라 서버의 농정원 레시피('epis:N')는 대조 범위 밖 — 건수만 따로 센다."""
    local = {r["id"]: r for r in records}
    remote = {str(item["recipe_id"]): item for item in server}
    other = sorted((rid for rid in remote if ":" in rid), key=_recipe_order)
    for rid in other:
        del remote[rid]
    same, differ = [], []
    for rid in sorted(set(local) & set(remote), key=_recipe_order):
        total = (remote[rid].get("computed_nutrition") or {}).get("total") or {}
        ok = all(local[rid]["computed"][k] is not None and total.get(k) is not None
                 and abs(local[rid]["computed"][k] - total[k]) <= 0.051 for k, _ in NUTRIENTS)
        (same if ok else differ).append(rid)
    return {"server": len(remote), "local": len(local), "both": len(same) + len(differ), "same": len(same),
            "differ": differ, "server_only": sorted(set(remote) - set(local), key=_recipe_order),
            "local_only": sorted(set(local) - set(remote), key=_recipe_order), "other_sources": len(other)}


# ---------- 보고서 ----------
def _n(v, nd=2) -> str:
    return "-" if v is None else f"{v:,.{nd}f}"


def _p(v) -> str:
    return "-" if v is None else f"{100 * v:.1f}%"


def render(inputs: dict, res: dict, fixes: dict) -> str:
    a, b, c, d, e = res["A"], res["B"], res["C"], res["D"], res["E"]
    L = ["# 계산 영양 점검 보고서 — 원천 1인분 표기와 대조", "",
         f"> 이 파일은 `uv run --no-sync python -m agetech_data.nutrition.accuracy{inputs['server_arg']}`로 생성됩니다. 직접 고치지 마세요.", "",
         "재료를 식품영양성분DB에 연결해 계산한 레시피 영양(`computed_nutrition`, 계산기 "
         f"`{inputs['mapper_version']}`)이 믿을 만한지, 원천(식품안전나라 COOKRCP01)이 레시피마다 적은 영양 값과 맞춰 본다. "
         "원천 값은 1인분으로 보이지만 기준량 명세가 없어(`recipe_contract.md`) 정답으로 쓰지 않고, 절대량·구성·1g당 열량을 따로 본다.", ""]
    L += _table(["항목", "값"], [
        ["레시피 원천", f"`{inputs['recipes']['path']}` (sha256 `{inputs['recipes']['sha256'][:16]}…`, 보완표 {inputs['recipes']['corrections']}건 적용)"],
        ["식품영양성분 원천", f"`{inputs['nutrition']['path']}` (sha256 `{inputs['nutrition']['sha256'][:16]}…`)"],
        ["대상", f"게시 대상(hold 아님) {res['recipes']:,}건 중 재료가 모두 계산된 {res['complete']:,}건 "
                f"(원천 영양 이상 의심 `nutrition_energy_mismatch` {res['suspect']}건 포함)"],
    ] + ([["서버 응답(재현성 확인)", inputs["server"]]] if inputs.get("server") else []))

    L += ["", "## 1. 요약", ""]
    w = a["weight"]
    L += ["- **구성은 원천과 대체로 맞는다.** 분량과 상관없는 비율의 순위상관(원천 이상 의심 제외): "
          + ", ".join(f"{name.split(' (')[0]} {_n(b['not_suspect'][key]['spearman'])}" for key, name, *_ in COMPOSITION) + ".",
          f"- **1g당 열량은 중앙값이 거의 같다.** 원천 1인분 중량이 있는 {c['n']:,}건에서 계산 ÷ 원천 중앙값 {_n(c['median_ratio'])}"
          f"(가운데 절반 {_n(c['q1_ratio'])}~{_n(c['q3_ratio'])}, ±30% 안 {_p(c['within_30'])}).",
          f"- **절대량은 다르고, 차이는 대부분 원천 '1인분'의 무게에서 온다.** 'N인분'이 적힌 {a['recipes']}건에서 "
          f"계산 1인분 열량은 원천의 {_n(a['by_nutrient']['energy_kcal']['median_ratio'])}배(중앙값)인데, 무게를 나눠 보면 "
          f"재료 g ÷ N 이 원천 1인분 중량의 {_n(w['grams_per_serving_vs_source_weight'])}배이고 1g당 열량은 "
          f"{_n(w['kcal_per_g_vs_source'])}배다(원천 중량이 있는 {w['n']}건).",
          f"- **원천 1인분이 레시피 전체의 몇 분의 1인지 레시피마다 제각각이다** — 계산 열량 ÷ 원천 열량 중앙값 {_n(d['median'])}, "
          f"10~90% 범위 {_n(d['p10'])}~{_n(d['p90'])}. 원천 값을 1인분으로 쓰지 않고 분량과 상관없는 비교 값(`density`)을 쓰는 근거다.",
          f"- **계산 열량의 {_p(e['share'].get('direct', 0) + e['share'].get('direct_paren', 0))}는 원문 g, "
          f"{_p(e['share'].get('unit_weight', 0))}는 출처 있는 개당 중량, {_p(e['share'].get('estimated', 0))}는 추정 분량**에서 온다. "
          f"{e['recipes']:,}건 중 {e['no_estimate']:,}건은 추정이 없고, 추정이 열량의 30%를 넘는 레시피는 {e['over_30']}건이다."]
    if "server" in res:
        s = res["server"]
        L += [f"- **서버 값 = 이 계산**: 서버 응답 {s['server']:,}건 중 이 계산과 겹치는 {s['both']:,}건에서 {s['same']:,}건이 "
              "열량·탄수화물·단백질·지방·나트륨 모두 같다(0.05 이내)."
              + (f" 다른 {', '.join(s['differ'])}은 서버 응답 뒤에 고친 계산(6.2)이면 다를 수 있다." if s["differ"] else "")
              + (f" 서버에만 있는 {', '.join(s['server_only'])}은 이 계산에서 보류(hold)한 레시피(6.1)." if s["server_only"] else "")
              + (f" 서버의 다른 출처 레시피 {s['other_sources']:,}건(농정원 `epis:N`)은 이 대조에서 뺐다 — 원천에 1인분 영양이 "
                 "없어 대조할 원천 값이 없다." if s.get("other_sources") else "")]

    L += ["", "## 2. 'N인분'이 적힌 레시피 — 계산 ÷ N 과 원천 1인분", "",
          f"재료 원문에 'N인분'이 있어 1인분을 알 수 있는 {a['recipes']}건(" +
          ", ".join(f"{k}인분 {v}건" for k, v in sorted(a["servings"].items(), key=lambda kv: float(kv[0]))) + ").", ""]
    L += _table(["성분", "건수", "계산 ÷ 원천 중앙값", "가운데 절반", "오차 중앙값", "±20% 안", "±30% 안", "순위상관"],
                [[name, s["n"], _n(s.get("median_ratio")), f"{_n(s.get('q1_ratio'))}~{_n(s.get('q3_ratio'))}",
                  _p(s.get("median_ape")), _p(s.get("within_20")), _p(s.get("within_30")), _n(s.get("spearman"))]
                 for (k, name), s in ((kn, a["by_nutrient"][kn[0]]) for kn in NUTRIENTS)])
    L += ["", f"차이를 무게와 1g당 열량으로 나누면(원천 1인분 중량 INFO_WGT가 있는 {w['n']}건, 중앙값):", ""]
    L += _table(["비교", "값"], [
        ["재료 g ÷ N ÷ 원천 1인분 중량", _n(w["grams_per_serving_vs_source_weight"])],
        ["계산 kcal/g ÷ 원천 kcal/g", _n(w["kcal_per_g_vs_source"])],
    ])
    L += ["", "1g당 열량은 거의 같고 무게가 약 두 배다. 원천의 1인분 중량은 재료 목록을 N으로 나눈 양보다 작게 잡혀 있다"
          "(완성 후 무게·담는 양·다른 분량 기준일 수 있으나 명세가 없다). 계산이 열량을 두 배로 부풀린 것이 아니다."]

    L += ["", "## 3. 구성 — 분량과 상관없는 비율", "",
          "원천 값으로 같은 비율을 만들어(나트륨 ÷ 열량, 탄수화물·단백질 × 4, 지방 × 9 ÷ 열량) 계산의 `density`와 비교한다. "
          "몇 인분이든 같은 값이라 전체 레시피에 쓸 수 있다.", ""]
    rows = []
    for label, part in (("전체", b["all"]), ("원천 이상 의심 제외", b["not_suspect"])):
        for key, name, *_ in COMPOSITION:
            s = part[key]
            if key == "sodium_mg_per_1000kcal":
                detail = f"계산 ÷ 원천 중앙값 {_n(s.get('median_ratio'))} (가운데 절반 {_n(s.get('q1_ratio'))}~{_n(s.get('q3_ratio'))})"
            else:
                detail = (f"차이 중앙값 {_n(s.get('median_diff'), 1)}%p, 절댓값 중앙값 {_n(s.get('median_abs_diff'), 1)}%p, "
                          f"±10%p 안 {_p(s.get('within_10'))}")
            rows.append([label, name, s["n"], _n(s.get("spearman")), detail])
    L += _table(["대상", "비율", "건수", "순위상관", "차이"], rows)

    L += ["", "## 4. 1g당 열량과 원천 1인분의 크기", ""]
    L += _table(["비교", "건수", "중앙값", "가운데 절반", "기타"], [
        ["계산 kcal/g ÷ 원천 kcal/g (원천 1인분 중량 있음)", c["n"], _n(c.get("median_ratio")),
         f"{_n(c.get('q1_ratio'))}~{_n(c.get('q3_ratio'))}", f"±30% 안 {_p(c.get('within_30'))}"],
        ["계산 열량 합계 ÷ 원천 열량 (원천 1인분 = 전체의 몇 분의 1)", d["n"], _n(d.get("median")),
         f"{_n(d.get('q1'))}~{_n(d.get('q3'))}", f"10~90% {_n(d.get('p10'))}~{_n(d.get('p90'))}"],
    ])

    L += ["", "## 5. 계산 열량이 기대는 분량 근거", ""]
    L += _table(["분량 근거 (grams.status)", "계산 열량 중 몫"],
                [[f"{GRAM_LABEL.get(k, k)} (`{k}`)", _p(v)] for k, v in e["share"].items() if v >= 0.0005])
    L += ["", f"레시피별로는 {e['recipes']:,}건 중 추정 없음 {e['no_estimate']:,}건, 추정이 열량의 10% 초과 {e['over_10']}건, "
          f"30% 초과 {e['over_30']}건. 추정 분량은 같은 재료를 g으로 적은 다른 레시피 등 근거와 함께 `grams.basis`에 남고, "
          "앱에는 '일부 재료는 양을 추정했어요'로 표시된다."]

    L += ["", "## 6. 이 점검으로 찾아 고친 것", "",
          "### 6.1 재료 목록이 다른 요리의 것 — 노출 보류", "",
          "메뉴명에 든 식재료가 재료 목록에 없고 목록 재료 대부분이 조리 단계에 나오지 않는 레시피를 골라 식품안전나라 공식 상세와 "
          "대조했다. 공식 상세도 같은 목록이라 원천 오류로 보고 `ingredients_other_dish`(error → hold)로 보류한다"
          "(`resources/recipe_ingredient_mismatch.json`, 재료 원문이 바뀌면 적용되지 않음). 옆 레시피와 목록이 밀린 것으로 보이는 경우도 "
          "공식 확인이 없어 옮겨 적지 않고 원천 보완 요청 대상으로 둔다.", ""]
    L += _table(["레시피", "메뉴명", "근거"], [[m["source_id"], m["recipe_name"], m["reason"]] for m in fixes["mismatch"]])
    L += ["", "### 6.2 따로 만든 양념의 일부만 쓰는 레시피 — 이중 계산", "",
          "양념을 따로 만든 분량(`[겉절이 양념(124g분량)]`) 전체와, 그중 쓰는 양(`겉절이 양념(15g)`) 줄을 둘 다 더하고 있었다. "
          "구획 재료에 사용 비율을 곱하고(`batch_share`) 쓰는 양 줄은 0으로 둔다(`counted_in_parts`, `recipe_item_overrides.json`).", ""]
    L += _table(["레시피", "구획", "원문 줄", "처리"],
                [[o["source_id"], o["section"], o["raw_item"],
                  f"× {o['ratio']:g}" if o["action"] == "batch_share" else "0 (구획 재료로 계산)"] for o in fixes["batch"]])

    L += ["", "## 7. 한계", "",
          "- 원천 영양 값 자체가 검증된 값이 아니다(기준량 명세 없음, 탄단지로 계산한 열량과 2배 이상 다른 이상 의심 레시피가 있음). "
          "이 보고서는 '원천과 얼마나 같은가'이지 실측 정확도가 아니다.",
          "- 계산 무게는 조리 전 재료 무게(물 포함)이고 원천 1인분 중량의 의미(조리 후·담는 양)는 알 수 없다. 1g당 열량 비교는 "
          "조리로 줄거나 느는 수분만큼 흔들린다.",
          "- 순위상관은 레시피끼리의 순서가 맞는지를 본다. 레시피 하나하나의 값이 맞다는 뜻은 아니다.",
          "- 재료 목록이 다른 요리의 것인 레시피는 메뉴명 기준으로 찾았다. 메뉴명에 식재료가 없는 레시피의 같은 오류는 놓칠 수 있다."]
    return "\n".join(L) + "\n"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(paths.REPO_ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="계산 영양을 원천 1인분 표기와 대조")
    ap.add_argument("--recipes", type=Path, default=paths.RECIPES_ALL_RAW)
    ap.add_argument("--corrections", type=Path, default=paths.RECIPE_CORRECTIONS)
    ap.add_argument("--nutrition-raw", type=Path, default=paths.NUTRITION_RAW)
    ap.add_argument("--server-json", type=Path, help="서버 GET /api/v1/recipes 를 끝까지 받은 {items:[…]} (선택)")
    ap.add_argument("--report", type=Path, default=paths.NUTRITION_VALIDATION_REPORT)
    ap.add_argument("--json-out", type=Path, help="수치 JSON (선택)")
    args = ap.parse_args(argv)

    for p in (args.recipes, args.nutrition_raw):
        if not p.is_file():
            print(f"입력이 없습니다: {_rel(p)}", file=sys.stderr)
            return 1
    rows, corrections = apply_corrections(load_rows(args.recipes),
                                          json.loads(args.corrections.read_text(encoding="utf-8")))
    foods = clean_foods(json.loads(args.nutrition_raw.read_text(encoding="utf-8"))["items"])
    records = collect(rows, foods, load_ingredient_map())
    dump = json.loads(args.server_json.read_text(encoding="utf-8")) if args.server_json else None
    server = dump["items"] if dump else None
    server_fetched = (dump or {}).get("fetched_at", "시각 기록 없음")
    res = analyze(records, server)

    fixes = {"mismatch": list(load_ingredient_mismatch().values()),
             "batch": [{"source_id": k[0], "section": k[1], "raw_item": k[2], **v}
                       for k, v in load_item_overrides().items() if v["action"] in ("batch_share", "counted_in_parts")]}
    inputs = {"mapper_version": MAPPER_VERSION,
              "server_arg": f" --server-json {_rel(args.server_json)}" if args.server_json else "",
              "server": (f"`{_rel(args.server_json)}` ({len(server):,}건, 수집 {server_fetched})" if server is not None else None),
              "recipes": {"path": _rel(args.recipes), "sha256": _sha(args.recipes), "corrections": len(corrections)},
              "nutrition": {"path": _rel(args.nutrition_raw), "sha256": _sha(args.nutrition_raw)}}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render(inputs, res, fixes), encoding="utf-8", newline="\n")
    if args.json_out:
        args.json_out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    a = res["A"]["by_nutrient"]["energy_kcal"]
    print(f"게시 대상 {res['recipes']}건 중 계산 완료 {res['complete']}건 - N인분 {res['A']['recipes']}건 열량 계산÷원천 "
          f"{a['median_ratio']:.2f}, 1g당 열량 {res['C']['median_ratio']:.2f} → {_rel(args.report)}")
    if "server" in res:
        s = res["server"]
        print(f"서버 {s['server']}건: 겹침 {s['both']} 같음 {s['same']} 다름 {s['differ']} 서버만 {s['server_only']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

