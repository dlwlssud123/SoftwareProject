"""실서버 식단 추천 평가 — 이용자 조건별 시나리오를 공개 API(POST /api/v1/meal/recommendations)로 보내 잰다.

    # 1) 수집 — 시나리오마다 새 게스트 세션(POST /api/v1/auth/guest)을 만든다. AI 한도는 쓰지 않는다(규칙 추천).
    uv run --no-sync python -m agetech_data.recommend_eval collect --base-url https://<API 주소> \\
        --out docs/data/samples/recommendation_eval_<날짜>.json
    # 2) 보고서 — 수집 결과로 docs/data/recommendation_eval_report.md
    uv run --no-sync python -m agetech_data.recommend_eval report \\
        --results docs/data/samples/recommendation_eval_<날짜>.json

기획서 11.2절 추천 평가 항목(제외 조건 위반·메뉴 반복·다양성·추천 이유의 일치)을 서버가 실제로 돌려준 추천으로 잰다.

- 제외 조건: 알레르기 제외는 응답 레시피의 알레르기 판정(검출·확인 필요·판단 불가)에 제외 항목이 없는지 보고,
  따로 정한 낱말 목록으로 재료 글을 한 번 더 훑는다(목록은 KEYWORDS — 걸린 것은 사람이 본다).
  재료 제외('돼지고기')는 서버가 글자 포함으로 거르고, meal-rules-6부터는 알레르기 항목과 같은 낱말이면 판정으로도
  거른다. 레시피 알레르기 판정에 '돼지고기'가 검출된 추천을 '이용자 뜻과 다를 수 있음'(삼겹살·목살처럼 글자가
  다른 부위)으로 센다.
- 반복: 한 번의 추천 안 같은 메뉴, 같은 이용자가 같은 끼니를 이어 요청할 때 앞 추천과 겹치는 메뉴 수.
- 다양성: 한 번의 추천(5개) 안 메뉴 유형·조리법 가짓수, 끼니에 맞는 메뉴 유형 비율, 전체에서 서로 다른 레시피 수.
- 이유 일치: 추천 이유 문장을 레시피 자료와 다시 맞춘다 — 건강 조건 이유('나트륨이 적은 편'·'탄수화물 비율이
  낮은 편')는 수집 때 받은 게시 레시피 전체의 중앙값보다 실제로 낮은지, 좋아하는 재료·식사 시간 유형·재료/단계 수·
  이달의 식재료 이유는 그 레시피에 실제로 맞는지.
- 화면 숫자: 앱 추천 화면은 12/04 앱 수정(PR #102)부터 재료 계산 영양(상세 화면과 같은 값)을 보여 준다. 그 전 앱은
  원천 표기 영양(1인분 기준 불명)을 보여 줬으므로, 고혈압 이유가 붙은 추천 중 원천 표기로 잰 나트륨 밀도가 원천
  중앙값 이상인 것(옛 앱 화면 숫자로는 '적은 편'으로 안 보일 수 있음)을 센다.

같은 입력이면 같은 출력(보고서에 만든 시각을 넣지 않음).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path

from agetech_data import paths
from agetech_data.rag.answer_eval import (
    API_PREFIX,
    KST,
    USER_AGENT,
    ApiError,
    _NoRedirect,
    _write_json,
    http_sender,
)

MEAL_TIMES = ("breakfast", "lunch", "dinner", "snack")
MEAL_LABEL = {"breakfast": "아침", "lunch": "점심", "dinner": "저녁", "snack": "간식"}
# 서버 meal_recommendations.TIME_CATEGORIES 와 같은 표 — 이유 '식사 시간에 맞는 메뉴 유형' 확인용
TIME_CATEGORIES = {
    "breakfast": {"밥", "국&찌개"},
    "lunch": {"밥", "일품"},
    "dinner": {"국&찌개", "반찬", "일품"},
    "snack": {"후식"},
}
LIMIT = 5

# (ID, 이름, 요청 본문 — meal_time·limit 은 수집 때 붙임)
SCENARIOS = (
    ("S01", "조건 없음", {}),
    ("S02", "고혈압", {"health_conditions": ["hypertension"]}),
    ("S03", "당뇨", {"health_conditions": ["diabetes"]}),
    ("S04", "고혈압·당뇨", {"health_conditions": ["hypertension", "diabetes"]}),
    (
        "S05",
        "알레르기 달걀·우유·새우·게",
        {"exclude_allergens": ["알류", "우유", "새우", "게"]},
    ),
    ("S06", "제외 재료 돼지고기·오이", {"exclude_ingredients": ["돼지고기", "오이"]}),
    ("S07", "부드러운 음식", {"soft_food": True}),
    ("S08", "간단한 조리", {"simple_cooking": True}),
    ("S09", "좋아하는 재료 두부·애호박", {"preferred_ingredients": ["두부", "애호박"]}),
)
# 같은 이용자가 같은 끼니를 이어서 요청 — 앞 추천 상위 3개는 2일 동안 점수를 깎는 규칙 확인
REPEAT = ("R01", "같은 끼니 3번 이어 요청", ("lunch", "dinner"), 3)

# 알레르기 제외를 따로 확인하는 낱말(재료명·재료 원문에서 찾음). 서버 판정 규칙과 다른 목록 — 걸리면 사람이 본다.
KEYWORDS = {
    "알류": ("달걀", "계란", "메추리알", "마요네즈", "노른자", "흰자", "지단"),
    "우유": (
        "우유",
        "치즈",
        "버터",
        "생크림",
        "휘핑크림",
        "요거트",
        "요구르트",
        "연유",
        "분유",
        "모차렐라",
        "파마산",
    ),
    "새우": ("새우", "대하", "칵테일새우"),
    "게": ("꽃게", "게살", "게맛살", "대게", "크래미", "킹크랩", "게장"),
    "돼지고기": (
        "돼지",
        "삼겹살",
        "목살",
        "앞다리살",
        "뒷다리살",
        "항정살",
        "베이컨",
        "족발",
        "돈육",
    ),
}
REASON_SODIUM = "같은 열량에 든 나트륨이 적은 편"
REASON_CARB = "열량 중 탄수화물 비율이 낮은 편"
# 재료 제외 글자 맞춤의 빈틈 — (이용자가 적을 제외 낱말, 같은 뜻의 알레르기 판정 항목, 서버가 같게 보는 다른 글자)
EXCLUSION_CHECKS = (
    ("돼지고기", "돼지고기", ()),
    ("소고기", "쇠고기", ()),
    ("닭고기", "닭고기", ()),
    ("달걀", "알류", ("계란",)),
    ("우유", "우유", ()),
    ("새우", "새우", ()),
)


# ---------------------------------------------------------------- 수집


def http_getter(base_url: str, timeout: float = 120.0):
    root = base_url.rstrip("/") + API_PREFIX
    opener = urllib.request.build_opener(_NoRedirect())

    def get(path: str) -> dict:
        req = urllib.request.Request(
            root + path,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, None, None) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ApiError(0, "NETWORK", type(e).__name__) from None

    return get


def compact_item(entry: dict) -> dict:
    """추천 항목 하나에서 점검에 쓰는 칸만 남긴다(레시피 전문은 저장하지 않음)."""
    r = entry["item"]
    al = r.get("allergens") or {}
    cn = r.get("computed_nutrition") or {}
    nu = r.get("nutrition") or {}
    return {
        "recipe_id": r["recipe_id"],
        "name": r["name"],
        "category": r.get("category"),
        "cooking_method": r.get("cooking_method"),
        "reasons": entry.get("reasons", []),
        "matched_preferences": entry.get("matched_preferences") or [],
        "seasonal": [s["name"] for s in entry.get("seasonal_ingredients") or []],
        "allergens": {
            "detected": sorted({d["allergen"] for d in al.get("detected", [])}),
            "needs_check": sorted(
                {a for i in al.get("needs_check", []) for a in i.get("candidates", [])}
            ),
            "not_determinable": sorted(al.get("not_determinable", [])),
            "complete": al.get("complete"),
        },
        "ingredient_names": [i["name"] for i in r.get("ingredients", [])],
        "ingredients_text": r.get("ingredients_text") or "",
        "n_ingredients": len(r.get("ingredients", [])),
        "n_steps": len(r.get("steps", [])),
        "missing_step_nos": r.get("missing_step_nos") or [],
        "density": cn.get("density"),
        "computed_complete": cn.get("complete"),
        "source_nutrition": {
            k: nu.get(k)
            for k in ("energy_kcal", "carbohydrate_g", "sodium_mg", "suspect")
        },
        "quality": (r.get("quality") or {}).get("status"),
    }


def _source_sodium_density(n: dict) -> float | None:
    e, s = n.get("energy_kcal"), n.get("sodium_mg")
    return round(s / e * 1000, 1) if e and s is not None and e > 0 else None


def pool_stats(recipes: list[dict]) -> dict:
    """게시 레시피 전체의 비교 기준(서버가 건강 조건 이유를 붙일 때 쓰는 중앙값과 같은 모집단)."""

    def med(values):
        values = [v for v in values if v is not None]
        return {
            "n": len(values),
            "median": statistics.median(values) if values else None,
        }

    dens = [(r.get("computed_nutrition") or {}).get("density") or {} for r in recipes]
    stats = {
        "recipes": len(recipes),
        "sodium_mg_per_1000kcal": med(d.get("sodium_mg_per_1000kcal") for d in dens),
        "carbohydrate_energy_pct": med(d.get("carbohydrate_energy_pct") for d in dens),
        "source_sodium_mg_per_1000kcal": med(
            _source_sodium_density(r.get("nutrition") or {}) for r in recipes
        ),
    }
    # Legacy sequence numbers have meaning only within the original data source.
    if recipes and all(r["recipe_id"].isdecimal() for r in recipes):
        stats["recipe_id"] = med(int(r["recipe_id"]) for r in recipes)
    return stats


def _squash(text: str | None) -> str:
    return "".join((text or "").casefold().split())


def exclusion_gaps(recipes: list[dict]) -> list[dict]:
    """재료 제외 낱말을 글자 포함으로만 거를 때(서버 규칙) 같은 식품이 든 레시피가 얼마나 빠져나가는지.

    '같은 식품이 든 레시피' = 응답의 알레르기 판정(재료 이름 기준)에 그 항목이 검출된 레시피.
    글자 맞춤은 서버처럼 띄어쓰기를 빼고 메뉴명·재료 원문·재료명에서 찾는다(서버의 손질 표기 별칭은 근사).
    """
    out = []
    for word, allergen, alts in EXCLUSION_CHECKS:
        keys = {_squash(word), *(_squash(a) for a in alts)}
        detected, slipped, evidence = 0, 0, Counter()
        for r in recipes:
            hit = [
                d
                for d in (r.get("allergens") or {}).get("detected", [])
                if d["allergen"] == allergen
            ]
            if not hit:
                continue
            detected += 1
            texts = [_squash(r.get("name")), _squash(r.get("ingredients_text"))]
            for i in r.get("ingredients", []):
                texts += [_squash(i.get("name")), _squash(i.get("name_raw"))]
            if not any(k in s for k in keys for s in texts):
                slipped += 1
                evidence.update(
                    {e["ingredient"] for d in hit for e in d.get("evidence", [])}
                )
        out.append(
            {
                "word": word,
                "allergen": allergen,
                "detected": detected,
                "slipped": slipped,
                "examples": [name for name, _ in evidence.most_common(6)],
            }
        )
    return out


def collect(
    send,
    get,
    *,
    pause: float = 0.5,
    sleep=time.sleep,
    clock=time.perf_counter,
    on_run=None,
) -> dict:
    """시나리오 × 끼니를 차례로 요청한다. 시나리오마다 새 게스트 세션."""
    recipes, off = [], 0
    while True:
        page = get(f"/recipes?limit=100&offset={off}")["data"]
        recipes += page["items"]
        if len(page["items"]) < 100:
            break
        off += 100
    runs: list[dict] = []

    def ask(sid, label, body, meal_time, token, seq):
        started = clock()
        row = {
            "scenario": sid,
            "label": label,
            "meal_time": meal_time,
            "seq": seq,
            "request": body,
        }
        try:
            payload = send(
                "/meal/recommendations",
                {**body, "meal_time": meal_time, "limit": LIMIT},
                token,
            )
        except ApiError as e:
            row.update(
                elapsed_sec=round(clock() - started, 3),
                error={"code": e.code, "status": e.status},
            )
        else:
            data = payload["data"]
            row.update(
                elapsed_sec=round(clock() - started, 3),
                rules_version=data.get("rules_version"),
                warnings=data.get("warnings", []),
                items=[compact_item(i) for i in data["items"]],
            )
        runs.append(row)
        if on_run:
            on_run(row)
        sleep(pause)

    for sid, label, body in SCENARIOS:
        token = send("/auth/guest", {}, None)["data"]["access_token"]
        for meal_time in MEAL_TIMES:
            ask(sid, label, body, meal_time, token, 1)
    rid, rlabel, meal_times, times = REPEAT
    token = send("/auth/guest", {}, None)["data"]["access_token"]
    for meal_time in meal_times:
        for seq in range(1, times + 1):
            ask(rid, rlabel, {}, meal_time, token, seq)
    return {
        "pool": pool_stats(recipes),
        "exclusion_gaps": exclusion_gaps(recipes),
        "runs": runs,
    }


# ---------------------------------------------------------------- 점검


def _text_hits(item: dict, allergen: str) -> list[str]:
    text = " ".join([item["name"], item["ingredients_text"], *item["ingredient_names"]])
    return [w for w in KEYWORDS.get(allergen, ()) if w in text]


def check_run(run: dict, pool: dict) -> dict:
    """한 번의 추천을 점검한다. 위반·불일치는 사유와 함께 목록으로."""
    items = run.get("items") or []
    body = run["request"]
    out = {
        "violations": [],
        "intent": [],
        "text_hits": [],
        "reason_checks": Counter(),
        "reason_bad": [],
    }
    excluded = set(body.get("exclude_allergens", []))
    for it in items:
        a = it["allergens"]
        possible = (
            set(a["detected"]) | set(a["needs_check"]) | set(a["not_determinable"])
        )
        if excluded and (not a["complete"] or excluded & possible):
            out["violations"].append(
                f"{it['name']}: 알레르기 판정 {sorted(excluded & possible) or '미완료'}"
            )
        for al in excluded:
            if hits := _text_hits(it, al):
                out["text_hits"].append(f"{it['name']}: {al} 낱말 {', '.join(hits)}")
        for name in body.get("exclude_ingredients", []):
            if (
                any(name in n for n in it["ingredient_names"])
                or name in it["ingredients_text"]
            ):
                out["violations"].append(f"{it['name']}: 제외 재료 '{name}' 글자 포함")
        if (
            "돼지고기" in body.get("exclude_ingredients", [])
            and "돼지고기" in a["detected"]
        ):
            out["intent"].append(
                f"{it['name']}: 돼지고기 검출({', '.join(_text_hits(it, '돼지고기')) or '알레르기 판정'})"
            )
        out["reason_checks"].update(_check_reasons(it, run, pool, out["reason_bad"]))
    names = [it["name"] for it in items]
    out["duplicates"] = len(names) - len(set(names))
    out["categories"] = len({it["category"] for it in items})
    out["methods"] = len({it["cooking_method"] for it in items})
    out["time_fit"] = sum(
        it["category"] in TIME_CATEGORIES[run["meal_time"]] for it in items
    )
    return out


def _check_reasons(it: dict, run: dict, pool: dict, bad: list) -> Counter:
    c: Counter = Counter()
    dens = it.get("density") or {}
    rules_number = _rules_number(run.get("rules_version"))

    def verdict(kind: str, ok: bool, why: str):
        c[(kind, ok)] += 1
        if not ok:
            bad.append(f"{it['name']}: {kind} — {why}")

    for reason in it["reasons"]:
        # 건강 이유는 판본과 상관없이 게시 레시피 전체 중앙값과 맞춘다 — 이용자에게는 '적은 편'으로만 보이므로.
        # meal-rules-7~9는 서버가 그 끼니 후보의 중앙값과 비교해 여기서 어긋남으로 나온다(meal-rules-10에서 되돌림).
        if REASON_SODIUM in reason:
            v, m = (
                dens.get("sodium_mg_per_1000kcal"),
                pool["sodium_mg_per_1000kcal"]["median"],
            )
            verdict("나트륨 적은 편", v is not None and v < m, f"{v} ≥ 중앙 {m}")
        elif REASON_CARB in reason:
            v, m = (
                dens.get("carbohydrate_energy_pct"),
                pool["carbohydrate_energy_pct"]["median"],
            )
            verdict("탄수화물 비율 낮은 편", v is not None and v < m, f"{v} ≥ 중앙 {m}")
        elif reason.startswith("좋아하는 재료"):
            liked = (
                reason.removeprefix("좋아하는 재료 ")
                .split("가 들어 있어요")[0]
                .split(", ")
            )
            verdict(
                "좋아하는 재료",
                all(x in it["ingredient_names"] for x in liked),
                f"{liked} 재료 목록에 없음",
            )
        elif "식사 시간에 맞는 메뉴 유형" in reason:
            if rules_number >= 7:
                continue  # The historical source categories lack the new dish roles.
            verdict(
                "식사 시간 유형",
                it["category"] in TIME_CATEGORIES[run["meal_time"]],
                f"{it['category']}",
            )
        elif reason.startswith("재료 ") and "단계예요" in reason:
            want = f"재료 {it['n_ingredients']}가지, 조리 {it['n_steps']}단계예요."
            max_ingredients, max_steps = (10, 6) if rules_number >= 8 else (6, 4)
            verdict(
                "재료·단계 수",
                reason == want
                and 1 <= it["n_ingredients"] <= max_ingredients
                and 1 <= it["n_steps"] <= max_steps
                and (rules_number < 8 or not it["missing_step_nos"]),
                reason,
            )
        elif "이달의 식재료" in reason:
            verdict("이달의 식재료", bool(it["seasonal"]), "제철 연결 없음")
        else:
            c[("기타", True)] += 1
    return c


def analyze(results: dict) -> dict:
    pool = results["pool"]
    runs = [r for r in results["runs"] if "items" in r]
    checks = {id(r): check_run(r, pool) for r in runs}
    reason_counts: Counter = Counter()
    for ch in checks.values():
        reason_counts.update(ch["reason_checks"])
    by_key = {}
    for r in runs:
        by_key.setdefault((r["scenario"], r["meal_time"]), []).append(r)
    repeats = []
    for (sid, mt), rs in sorted(by_key.items()):
        rs = sorted(rs, key=lambda x: x["seq"])
        for a, b in zip(rs, rs[1:], strict=False):
            ia = [i["recipe_id"] for i in a["items"]]
            ib = [i["recipe_id"] for i in b["items"]]
            repeats.append(
                {
                    "scenario": sid,
                    "meal_time": mt,
                    "pair": f"{a['seq']}→{b['seq']}",
                    "overlap": len(set(ia) & set(ib)),
                    "top3_overlap": len(set(ia[:3]) & set(ib[:3])),
                }
            )
    all_items = [it for r in runs for it in r["items"]]
    health = {}
    for cond, field, label in (
        ("hypertension", "sodium_mg_per_1000kcal", REASON_SODIUM),
        ("diabetes", "carbohydrate_energy_pct", REASON_CARB),
    ):
        recs = [
            it
            for r in runs
            if cond in r["request"].get("health_conditions", [])
            for it in r["items"]
        ]
        vals = [
            it["density"][field]
            for it in recs
            if it.get("density") and it["density"].get(field) is not None
        ]
        health[cond] = {
            "items": len(recs),
            "with_reason": sum(any(label in x for x in it["reasons"]) for it in recs),
            "median": statistics.median(vals) if vals else None,
            "pool_median": pool[field]["median"],
        }
    hyp = [
        it
        for r in runs
        if "hypertension" in r["request"].get("health_conditions", [])
        for it in r["items"]
        if any(REASON_SODIUM in x for x in it["reasons"])
    ]
    src_med = pool["source_sodium_mg_per_1000kcal"]["median"]
    src_vals = [(it, _source_sodium_density(it["source_nutrition"])) for it in hyp]
    screen = {
        "items": len(hyp),
        "source_known": sum(v is not None for _, v in src_vals),
        "source_not_low": sorted(
            {it["name"] for it, v in src_vals if v is not None and v >= src_med}
        ),
        "suspect": sorted(
            {it["name"] for it in hyp if it["source_nutrition"].get("suspect")}
        ),
    }
    soft = sorted(
        {
            it["name"]
            for r in runs
            if r["request"].get("soft_food")
            for it in r["items"]
            if "soft_food" in it["matched_preferences"]
        }
    )
    return {
        "runs": runs,
        "checks": checks,
        "reason_counts": reason_counts,
        "repeats": repeats,
        "all_items": all_items,
        "health": health,
        "screen": screen,
        "soft": soft,
        "errors": [r for r in results["runs"] if "error" in r],
    }


# ---------------------------------------------------------------- 보고서


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "—"


def render(
    results: dict, a: dict, *, results_rel: str, findings: list[str] = ()
) -> str:
    runs, checks, pool = a["runs"], a["checks"], results["pool"]
    L: list[str] = []
    w = L.append
    w("# 식단 추천 평가 보고서 (실서버)")
    w("")
    w(
        f"> 이 파일은 `uv run --no-sync python -m agetech_data.recommend_eval report --results {results_rel}`로 생성됩니다. "
        "직접 고치지 마세요."
    )
    w("")
    versions = sorted({r.get("rules_version") for r in runs if r.get("rules_version")})
    updated_meal_rules = any(_rules_number(v) >= 7 for v in versions)
    w("| 항목 | 값 |")
    w("|---|---|")
    w(
        f"| API | `{results['base_url']}` `POST /api/v1/meal/recommendations` (시나리오마다 새 게스트 세션) |"
    )
    w(f"| 수집 | {results['started_at']} ~ {results['finished_at']} (KST) |")
    w(
        f"| 추천 규칙 | {', '.join(f'`{v}`' for v in versions) or '—'} — 재료로 계산한 영양의 분량 무관 비교 값 사용 |"
    )
    w(
        f"| 요청 | {len(results['runs'])}회(오류 {len(a['errors'])}) — 시나리오 {len(SCENARIOS)}개 × 끼니 4 + 같은 끼니 이어 요청 "
        f"{REPEAT[3]}회 × {len(REPEAT[2])}끼니, 한 번에 {LIMIT}개 |"
    )
    w(
        f"| 비교 모집단 | 수집 때 받은 게시 레시피 {pool['recipes']:,}건 — 나트륨 밀도 중앙 "
        f"{pool['sodium_mg_per_1000kcal']['median']:,} mg/1,000 kcal, 탄수화물 열량 비율 중앙 "
        f"{pool['carbohydrate_energy_pct']['median']}% |"
    )
    w(f"| 결과 원본 | `{results_rel}` |")
    w("")

    items = a["all_items"]
    viol = sum(len(c["violations"]) for c in checks.values())
    intent = sorted({x for c in checks.values() for x in c["intent"]})
    hits = sorted({x for c in checks.values() for x in c["text_hits"]})
    dup = sum(c["duplicates"] for c in checks.values())
    rc = a["reason_counts"]
    reason_ok = sum(v for (k, ok), v in rc.items() if ok and k != "기타")
    reason_all = sum(v for (k, _), v in rc.items() if k != "기타")
    w("## 1. 요약")
    w("")
    w("| 점검 | 결과 |")
    w("|---|---|")
    w(
        f"| 제외 조건 위반(알레르기 판정·제외 재료 글자) | {viol}건 / 추천 {len(items)}개 |"
    )
    w(f"| 재료 제외 '돼지고기'인데 돼지고기 부위가 든 추천 | {len(intent)}개 |")
    w(f"| 알레르기 제외 낱말 재확인에 걸린 추천 | {len(hits)}개 |")
    w(f"| 한 번의 추천 안 같은 메뉴 | {dup}건 |")
    rep = [x for x in a["repeats"] if x["scenario"] == REPEAT[0]]
    if rep:
        w(
            "| 같은 끼니 이어 요청 — 앞 추천과 겹친 메뉴(5개 중) | "
            + ", ".join(
                f"{MEAL_LABEL[x['meal_time']]} {x['pair']} {x['overlap']}개"
                for x in rep
            )
            + " |"
        )
    w(f"| 추천 이유 일치(검사할 수 있는 이유 문장) | {_pct(reason_ok, reason_all)} |")
    time_label = (
        "기존 원천 메뉴 유형 기준과 일치"
        if updated_meal_rules
        else "끼니에 맞는 메뉴 유형"
    )
    w(
        f"| {time_label} | {_pct(sum(c['time_fit'] for c in checks.values()), len(items))} |"
    )
    w(
        f"| 한 번의 추천(5개) 안 메뉴 유형 가짓수 | 중앙 {statistics.median(c['categories'] for c in checks.values())} "
        f"(최소 {min(c['categories'] for c in checks.values())}) |"
    )
    w(
        f"| 서로 다른 레시피 | {len({i['recipe_id'] for i in items})}개 / 추천 {len(items)}개 |"
    )
    if (
        pool.get("recipe_id")
        and items
        and all(i["recipe_id"].isdecimal() for i in items)
    ):
        ids = [int(i["recipe_id"]) for i in items]
        w(
            f"| 추천된 레시피 번호 | 중앙 {statistics.median(ids):g}, 최대 {max(ids)} "
            f"(게시 레시피 번호 중앙 {pool['recipe_id']['median']:g}) |"
        )
    times = [r["elapsed_sec"] for r in runs]
    w(
        f"| 응답 시간 | 중앙 {statistics.median(times):.2f}초, 최대 {max(times):.2f}초 (이 PC → 공개 터널 → 서버) |"
    )
    w("")

    w("## 2. 건강 조건")
    w("")
    w("| 조건 | 추천 | 이유가 붙은 추천 | 추천의 중앙값 | 게시 레시피 전체 중앙값 |")
    w("|---|---:|---:|---:|---:|")
    for cond, label, unit in (
        ("hypertension", "고혈압 — 나트륨 밀도", " mg/1,000 kcal"),
        ("diabetes", "당뇨 — 탄수화물 열량 비율", "%"),
    ):
        h = a["health"][cond]
        # 짝수 개 중앙값은 759.0999999999999처럼 찍힌다 — 표시만 소수 둘째 자리로(판정은 원래 값).
        med, pool_med = (
            "—" if v is None else f"{round(v, 2):g}"
            for v in (h["median"], h["pool_median"])
        )
        w(
            f"| {label} | {h['items']} | {h['with_reason']} | {med}{unit} | {pool_med}{unit} |"
        )
    w("")
    s = a["screen"]
    w(
        "- 앱 추천 화면은 12/04 앱 수정(PR #102)부터 이유와 같은 기준인 재료 계산 영양(상세 화면과 같은 값)을 보여 준다. "
        "아래는 그 전 앱(원천 표기 영양, 1인분 기준 불명)을 쓰는 이용자에게 보이는 어긋남이다."
    )
    lead = (
        f"- 고혈압 이유가 붙은 추천 {s['items']}개 중 원천 표기가 "
        f"있는 {s['source_known']}개를 원천 값으로 다시 재면, 나트륨 밀도가 원천 중앙값"
        f"({pool['source_sodium_mg_per_1000kcal']['median']:,} mg/1,000 kcal) 이상인 레시피는 "
    )
    if s["source_not_low"]:
        w(
            lead
            + f"{len(s['source_not_low'])}개({', '.join(s['source_not_low'])}) — 옛 앱 화면 숫자와 '나트륨이 적은 편' "
            "이유가 어긋나 보일 수 있다."
        )
    else:
        w(lead + "없다 — 옛 앱 화면 숫자로 봐도 이유와 어긋나지 않는다.")
    if s["suspect"]:
        w(
            f"- 고혈압 이유가 붙은 추천 중 원천 영양값 이상 의심(탄단지 열량과 2배 이상 차이) 레시피: "
            f"{', '.join(s['suspect'])} — 옛 앱 화면의 원천 열량·나트륨은 믿기 어렵다."
        )
    w("")

    gaps = results.get("exclusion_gaps") or []
    if gaps:
        closed = bool(versions) and all(_rules_number(v) >= 6 for v in versions)
        w("## 2-1. 재료 제외 — 글자 맞춤의 빈틈 (게시 레시피 전체)")
        w("")
        if closed:
            w(
                "이용자가 프로필에 적는 제외 재료는 서버가 글자 포함으로 거르고, `meal-rules-6`부터는 낱말이 알레르기 항목 "
                "이름과 같으면(돼지고기·소고기/쇠고기·닭고기·달걀/계란·우유·새우 등) 레시피 알레르기 판정으로도 거른다. "
                "아래 표는 글자 맞춤만으로는 빠져나가는 레시피 수로, 지금 규칙에서는 이 낱말들의 빈틈이 판정으로 닫혔다. "
                "'같은 식품이 든 레시피'는 레시피 알레르기 판정(재료 이름 기준)에 그 항목이 검출된 것."
            )
        else:
            w(
                "이용자가 프로필에 적는 제외 재료는 서버가 글자 포함으로 거른다. 같은 식품이 다른 이름으로 적힌 레시피는 "
                "걸러지지 않는다. '같은 식품이 든 레시피'는 레시피 알레르기 판정(재료 이름 기준)에 그 항목이 검출된 것."
            )
        w("")
        w(
            "| 제외 낱말 | 같은 식품이 든 레시피 | 글자로는 안 걸러짐 | 안 걸러지는 재료 이름(많은 순) |"
        )
        w("|---|---:|---:|---|")
        for g in gaps:
            w(
                f"| {g['word']} (알레르기 항목 `{g['allergen']}`) | {g['detected']} | "
                f"{_pct(g['slipped'], g['detected'])} | {', '.join(g['examples']) or '—'} |"
            )
        w("")
        if closed:
            w(
                "- 알레르기 항목 이름이 아닌 낱말(예: 오이·버섯)은 지금도 글자 포함으로만 거른다. 앱 알레르기 설정"
                "(`exclude_allergens`)은 처음부터 판정 기준이다."
            )
        else:
            w(
                "- 알레르기 항목으로 고르면(앱 알레르기 설정 → `exclude_allergens`) 판정 기준으로 걸러져 이 빈틈이 없다. "
                "빈틈은 자유 입력 '제외 재료'에만 있다."
            )
        w("")

    w("## 3. 시나리오별")
    w("")
    w("| 시나리오 | 끼니 | 추천 메뉴 (메뉴 유형) | 위반·불일치 | 초 |")
    w("|---|---|---|---|---:|")
    for r in runs:
        c = checks[id(r)]
        menu = "<br>".join(f"{i['name']} ({i['category']})" for i in r["items"]) or "—"
        flags = c["violations"] + c["intent"] + c["reason_bad"]
        seq = f" {r['seq']}회" if r["scenario"] == REPEAT[0] else ""
        w(
            f"| {r['scenario']} {r['label']} | {MEAL_LABEL[r['meal_time']]}{seq} | {menu} | "
            f"{'<br>'.join(flags) or '—'} | {r['elapsed_sec']:.2f} |"
        )
    for r in a["errors"]:
        w(
            f"| {r['scenario']} {r['label']} | {MEAL_LABEL[r['meal_time']]} | 오류 `{r['error']}` | — | — |"
        )
    w("")

    w("## 4. 추천 이유 점검")
    w("")
    w("| 이유 | 맞음 | 어긋남 |")
    w("|---|---:|---:|")
    for kind in sorted({k for k, _ in rc if k != "기타"}):
        w(f"| {kind} | {rc[(kind, True)]} | {rc[(kind, False)]} |")
    w("")
    bad = sorted({x for c in checks.values() for x in c["reason_bad"]})
    if bad:
        w("어긋난 이유: " + "; ".join(bad))
        w("")
    if intent:
        w("재료 제외 '돼지고기'에도 나온 돼지고기 부위: " + "; ".join(intent))
        w("")
    if hits:
        w("알레르기 제외 낱말 재확인(사람 확인 필요): " + "; ".join(hits))
        w("")
    if a["soft"]:
        w("부드러운 음식으로 고른 메뉴: " + ", ".join(a["soft"]))
        w("")

    if findings:
        w("## 5. 해석")
        w("")
        for f in findings:
            w(f"- {f}")
        w("")
    w(f"## {6 if findings else 5}. 읽는 법·한계")
    w("")
    w(
        "- 추천은 규칙(점수)으로 고른다. '최근 추천 상위 3개'(2일)와 이달의 식재료(월), 최근 식사 기록(7일)이 점수에 "
        "들어가 같은 이용자·날짜에 따라 달라진다. 시나리오마다 새 게스트라 식사 기록·이전 추천은 없다."
    )
    if updated_meal_rules:
        w("- 동점 메뉴의 순서는 요청마다 달라질 수 있다.")
        w(
            "- 건강 이유('적은 편'·'낮은 편')는 게시 레시피 전체 중앙값과 맞춘다. `meal-rules-7`~`9`는 서버가 그 끼니 "
            "후보의 중앙값과 비교해, 후보가 후식뿐인 간식처럼 한쪽으로 쏠린 끼니에서는 전체 기준으로 높은 메뉴에도 "
            "이유가 붙었다(`meal-rules-10`에서 전체 기준으로 되돌림). "
            "메뉴 유형 이유는 새 규칙의 메뉴 역할이 원천 분류에 없어 자동 일치율에서 제외했다. "
            "간단한 조리는 표시된 재료와 단계 수를 확인하며 조리 난이도는 직접 확인해야 한다."
        )
    else:
        w(
            "- 점수가 같으면 `meal-rules-6`부터 이용자·날짜·끼니로 섞은 순서(해시)로 고른다(그 전 규칙은 레시피 번호 작은 순). "
            "같은 이용자·같은 날·같은 끼니면 같은 결과지만, 다시 수집하면 게스트가 바뀌어 메뉴는 달라진다 — 수치(위반·이유 "
            "일치·다양성)를 비교한다."
        )
    w(
        "- 알레르기 판정은 재료 이름 기준이다(`allergens.basis`). 가공품 속 성분까지 보증하지 않으며 앱도 원문 확인을 안내한다."
    )
    w(
        "- 건강 조건은 재료로 계산한 영양을 같은 열량 기준으로 비교한 것이다. 한 끼에 먹는 양은 알 수 없어 참고용이다."
    )
    w("- '부드러운 음식'은 메뉴 이름·조리법으로 고른다. 씹기 편한지는 사람이 본다.")
    w("")
    return "\n".join(L)


# ---------------------------------------------------------------- 명령


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(paths.REPO_ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def _now() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def cmd_collect(args) -> int:
    header = {
        "about": "식단 추천 평가 수집 결과 (agetech_data.recommend_eval collect)",
        "base_url": args.base_url.rstrip("/"),
        "started_at": _now(),
    }

    def show(row):
        print(
            f"{row['scenario']} {row['meal_time']} {row.get('error') or len(row.get('items', []))} "
            f"{row['elapsed_sec']}s",
            flush=True,
        )

    res = collect(
        http_sender(args.base_url, args.timeout),
        http_getter(args.base_url, args.timeout),
        pause=args.pause,
        on_run=show,
    )
    _write_json(args.out, {**header, "finished_at": _now(), **res})
    errors = sum("error" in r for r in res["runs"])
    print(f"{len(res['runs'])}회 요청, 오류 {errors} → {_rel(args.out)}")
    return 0 if not errors else 2


def cmd_report(args) -> int:
    results = json.loads(args.results.read_text(encoding="utf-8"))
    fpath = args.findings or args.results.with_name(
        args.results.stem + "_findings.json"
    )
    findings = []
    if fpath.is_file():
        fdata = json.loads(fpath.read_text(encoding="utf-8"))
        findings = (
            fdata.get("findings", [])
            if fdata.get("results_sha256") == _sha(results)
            else []
        )
    a = analyze(results)
    text = render(results, a, results_rel=_rel(args.results), findings=findings)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(a['runs'])}회 점검 → {_rel(args.report)}")
    return 0


def _rules_number(version: str | None) -> int:
    """'meal-rules-6' → 6 (모르면 0)."""
    m = re.search(r"(\d+)$", version or "")
    return int(m.group(1)) if m else 0


def _sha(results: dict) -> str:
    from agetech_data.rag.answer_eval import evaluation_sha256

    return evaluation_sha256(results)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="실서버 식단 추천 평가")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser(
        "collect", help="시나리오별 추천을 서버 API로 받아 결과 JSON 저장"
    )
    c.add_argument("--base-url", required=True)
    c.add_argument("--out", type=Path, required=True)
    c.add_argument("--pause", type=float, default=0.5)
    c.add_argument("--timeout", type=float, default=60.0)
    r = sub.add_parser("report", help="결과 JSON → 보고서")
    r.add_argument("--results", type=Path, required=True)
    r.add_argument(
        "--findings", type=Path, help="해석 문단 (기본: <결과 이름>_findings.json)"
    )
    r.add_argument("--report", type=Path, default=paths.RECOMMENDATION_EVAL_REPORT)
    args = ap.parse_args(argv)
    return cmd_collect(args) if args.cmd == "collect" else cmd_report(args)


if __name__ == "__main__":
    sys.exit(main())
