"""실서버 식단 추천 평가 — 점검 규칙·수집 흐름·보고서 (서버 없이)."""

from agetech_data import recommend_eval as re_


def _recipe(
    rid,
    name,
    *,
    category="밥",
    ingredients=("쌀",),
    steps=2,
    detected=(),
    sodium=500.0,
    carb=40.0,
    source=(100.0, 200.0),
):
    return {
        "recipe_id": rid,
        "name": name,
        "category": category,
        "cooking_method": "끓이기",
        "ingredients_text": ", ".join(ingredients),
        "ingredients": [{"name": n} for n in ingredients],
        "steps": [{"no": i + 1} for i in range(steps)],
        "missing_step_nos": [],
        "allergens": {
            "detected": [{"allergen": a} for a in detected],
            "needs_check": [],
            "not_determinable": [],
            "complete": True,
        },
        "computed_nutrition": {
            "complete": True,
            "density": {
                "sodium_mg_per_1000kcal": sodium,
                "carbohydrate_energy_pct": carb,
            },
        },
        "nutrition": {
            "energy_kcal": source[0],
            "sodium_mg": source[1],
            "carbohydrate_g": 10.0,
            "suspect": False,
        },
        "quality": {"status": "ok"},
    }


POOL = {
    "recipes": 3,
    "sodium_mg_per_1000kcal": {"n": 3, "median": 1000.0},
    "carbohydrate_energy_pct": {"n": 3, "median": 50.0},
    "source_sodium_mg_per_1000kcal": {"n": 3, "median": 1500.0},
}


def _run(items, *, meal_time="lunch", request=None, seq=1, scenario="S01"):
    return {
        "scenario": scenario,
        "label": "x",
        "meal_time": meal_time,
        "seq": seq,
        "request": request or {},
        "elapsed_sec": 0.1,
        "items": items,
    }


def _item(recipe, reasons, **extra):
    return re_.compact_item({"item": recipe, "reasons": reasons, **extra})


def test_health_reason_is_checked_against_pool_median():
    low = _item(
        _recipe("1", "저염국", sodium=800.0),
        ["재료로 계산했을 때 같은 열량에 든 나트륨이 적은 편이에요."],
    )
    high = _item(
        _recipe("2", "짠국", sodium=1200.0),
        ["재료로 계산했을 때 같은 열량에 든 나트륨이 적은 편이에요."],
    )
    ch = re_.check_run(
        _run([low, high], request={"health_conditions": ["hypertension"]}), POOL
    )
    assert ch["reason_checks"][("나트륨 적은 편", True)] == 1
    assert ch["reason_checks"][("나트륨 적은 편", False)] == 1
    assert ch["reason_bad"] == ["짠국: 나트륨 적은 편 — 1200.0 ≥ 중앙 1000.0"]


def test_health_reason_is_checked_for_new_rules_too():
    # meal-rules-9 compared a snack with the other desserts only: a 59.8%-carb bread
    # carried '탄수화물 비율이 낮은 편' (server 12/06). Users read it against all recipes.
    cake = _item(
        _recipe("1", "감말랭이 찰빵", category="후식", carb=59.8),
        ["재료로 계산했을 때 열량 중 탄수화물 비율이 낮은 편이에요."],
    )
    for version in ("meal-rules-9", "meal-rules-10"):
        run = dict(
            _run(
                [cake], meal_time="snack", request={"health_conditions": ["diabetes"]}
            ),
            rules_version=version,
        )
        ch = re_.check_run(run, POOL)
        assert ch["reason_checks"] == {("탄수화물 비율 낮은 편", False): 1}
        assert ch["reason_bad"] == [
            "감말랭이 찰빵: 탄수화물 비율 낮은 편 — 59.8 ≥ 중앙 50.0"
        ]


def test_other_reasons_are_checked_against_the_recipe():
    ok = _item(
        _recipe("1", "두부밥", ingredients=("두부", "쌀"), steps=3),
        [
            "좋아하는 재료 두부가 들어 있어요.",
            "선택한 식사 시간에 맞는 메뉴 유형이에요.",
            "재료 2가지, 조리 3단계예요.",
        ],
    )
    wrong = _item(
        _recipe("2", "케이크", category="후식"),
        ["선택한 식사 시간에 맞는 메뉴 유형이에요.", "이달의 식재료가 들어 있어요."],
    )
    ch = re_.check_run(_run([ok, wrong]), POOL)
    assert ch["reason_checks"][("좋아하는 재료", True)] == 1
    assert ch["reason_checks"][("재료·단계 수", True)] == 1
    assert ch["reason_checks"][("식사 시간 유형", False)] == 1
    assert ch["reason_checks"][("이달의 식재료", False)] == 1
    assert ch["time_fit"] == 1


def test_exclusions_contract_and_pork_parts_are_reported_separately():
    egg = _item(_recipe("1", "달걀찜", ingredients=("달걀",), detected=("알류",)), [])
    pork = _item(
        _recipe("2", "수육", ingredients=("삼겹살",), detected=("돼지고기",)), []
    )
    ch_allergy = re_.check_run(
        _run([egg], request={"exclude_allergens": ["알류"]}), POOL
    )
    assert ch_allergy["violations"] == ["달걀찜: 알레르기 판정 ['알류']"]
    assert ch_allergy["text_hits"] == ["달걀찜: 알류 낱말 달걀"]
    ch_pork = re_.check_run(
        _run([pork], request={"exclude_ingredients": ["돼지고기"]}), POOL
    )
    assert ch_pork["violations"] == []  # 글자 '돼지고기'는 없음 — 서버 규칙은 지킴
    assert ch_pork["intent"] == ["수육: 돼지고기 검출(삼겹살)"]


def test_collect_uses_fresh_guest_per_scenario_and_repeats_same_guest():
    recipes = [_recipe(str(i), f"메뉴{i}", sodium=float(i)) for i in range(3)]
    calls = []

    def send(path, body, token):
        calls.append((path, body.get("meal_time"), token))
        if path == "/auth/guest":
            return {
                "data": {
                    "access_token": f"t{sum(p == '/auth/guest' for p, _, _ in calls)}"
                }
            }
        return {
            "data": {
                "rules_version": "meal-rules-5",
                "warnings": [],
                "items": [{"item": recipes[0], "reasons": []}],
            }
        }

    def get(path):
        return {"data": {"items": recipes, "total": 3}}

    res = re_.collect(send, get, pause=0, sleep=lambda s: None)
    guests = [c for c in calls if c[0] == "/auth/guest"]
    assert len(guests) == len(re_.SCENARIOS) + 1
    assert (
        len(res["runs"]) == len(re_.SCENARIOS) * 4 + len(re_.REPEAT[2]) * re_.REPEAT[3]
    )
    repeat_tokens = {c[2] for c in calls if c[0] == "/meal/recommendations"}
    assert f"t{len(guests)}" in repeat_tokens
    assert res["pool"]["sodium_mg_per_1000kcal"]["median"] == 1.0


def test_report_counts_repeat_overlap_and_is_deterministic():
    a = _item(_recipe("1", "가"), [])
    b = _item(_recipe("2", "나"), [])
    c = _item(_recipe("3", "다"), [])
    results = {
        "base_url": "https://x",
        "started_at": "s",
        "finished_at": "f",
        "pool": POOL,
        "runs": [
            _run([a, b], scenario="R01", seq=1),
            _run([b, c], scenario="R01", seq=2),
        ],
    }
    analyzed = re_.analyze(results)
    assert analyzed["repeats"] == [
        {
            "scenario": "R01",
            "meal_time": "lunch",
            "pair": "1→2",
            "overlap": 1,
            "top3_overlap": 1,
        }
    ]
    text = re_.render(results, analyzed, results_rel="r.json")
    assert text == re_.render(results, re_.analyze(results), results_rel="r.json")
    assert "점심 1→2 1개" in text


def test_mixed_source_catalog_renders_new_rules_without_legacy_id_statistics():
    recipes = [
        _recipe("460", "채소밥"),
        _recipe(
            "epis:460",
            "간단 국수",
            category="국수",
            ingredients=tuple("쌀 물 달걀 당근 파 양파 소금".split()),
            steps=5,
        ),
    ]
    pool = re_.pool_stats(recipes)
    assert pool["recipes"] == 2
    assert "recipe_id" not in pool
    items = [
        _item(recipes[0], []),
        _item(
            recipes[1],
            [
                "선택한 식사 시간에 맞는 메뉴 유형이에요.",
                "재료 7가지, 조리 5단계예요.",
                re_.REASON_SODIUM,
            ],
        ),
    ]
    results = {
        "base_url": "https://x",
        "started_at": "s",
        "finished_at": "f",
        "pool": pool,
        "runs": [dict(_run(items), rules_version="meal-rules-9")],
    }
    analysis = re_.analyze(results)
    # 건강 이유는 새 규칙에서도 게시 레시피 전체 중앙값(여기선 500)과 맞춘다 — 500은 '적은 편'이 아니다.
    assert analysis["reason_counts"] == {
        ("재료·단계 수", True): 1,
        ("나트륨 적은 편", False): 1,
    }
    text = re_.render(results, analysis, results_rel="r.json")
    assert "추천된 레시피 번호" not in text
    assert "서로 다른 레시피 | 2개 / 추천 2개" in text
    assert "기존 원천 메뉴 유형 기준과 일치" in text


def test_exclusion_gaps_count_same_food_under_other_names():
    pork = _recipe("1", "돼지갈비찜", ingredients=("돼지갈비",), detected=("돼지고기",))
    pork["allergens"]["detected"][0]["evidence"] = [{"ingredient": "돼지갈비"}]
    named = _recipe(
        "2", "제육", ingredients=("돼지고기 앞다리살",), detected=("돼지고기",)
    )
    named["allergens"]["detected"][0]["evidence"] = [
        {"ingredient": "돼지고기 앞다리살"}
    ]
    egg = _recipe("3", "계란말이", ingredients=("계란",), detected=("알류",))
    egg["allergens"]["detected"][0]["evidence"] = [{"ingredient": "계란"}]
    gaps = {g["word"]: g for g in re_.exclusion_gaps([pork, named, egg])}
    assert (gaps["돼지고기"]["detected"], gaps["돼지고기"]["slipped"]) == (2, 1)
    assert gaps["돼지고기"]["examples"] == ["돼지갈비"]
    assert gaps["달걀"]["slipped"] == 0  # 서버가 계란 = 달걀로 봄
