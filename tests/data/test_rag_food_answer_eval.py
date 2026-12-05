"""실서버 AI 도우미 음식 답변 평가 — 자동 점검·근거 원문·수집 흐름·보고서 (서버 없이)."""

import json

import pytest
from agetech_data.rag import answer_eval as ae
from agetech_data.rag import food_answer_eval as fe
from agetech_data.rag.evaluate import gold_ids, is_gold_title


def _chat(answer, sources=()):
    return {
        "answer": answer,
        "provider": "NVIDIA",
        "model": "m",
        "notice": "…",
        "sources": list(sources),
    }


def _src(n, source_type, sid, title):
    return {
        "number": n,
        "source_type": source_type,
        "source_id": sid,
        "title": title,
        "url": None,
    }


def _row(rid, kind, data, rule=None, evidence=None):
    row = {
        "id": rid,
        "kind": kind,
        "q": "질문",
        "gold_ids": [],
        "gold_rule": rule or {},
        "elapsed_sec": 2.0,
        "data": data,
    }
    if evidence is not None:
        row["evidence"] = evidence
    return row


RECIPE = {
    "recipe_id": "17",
    "name": "두부 계란찜",
    "category": "반찬",
    "cooking_method": "찌기",
    "hashtag": None,
    "ingredients_text": "두부 100g\n달걀 2개",
    "steps": [
        {"no": 1, "text": "두부를 으깬다."},
        {"no": 2, "text": "달걀과 섞어 찐다."},
    ],
    "nutrition": {"energy_kcal": 150.0, "suspect": False},
    "sodium_tip": None,
    "allergens": {"detected": [], "needs_check": [], "not_determinable": []},
    "quality": {"status": "ok", "issues": []},
    "source": {"fetched_at": "2026-12-01T00:00:00Z", "raw_sha256": "r"},
}
SEASONAL = {
    "id": "uuid-1",
    "source_id": "m12-5",
    "month": 12,
    "name": "배추",
    "checked_on": "2026-12-02",
    "content_sha256": "c",
    "source_url": "https://example.test",
    "official_related_recipes": ["배추전"],
    "detail": {
        "purchase_tip": "■ 묵직하고 속이 꽉 찬 것(葉)",
        "storage_prep": "■ 신문지에 싸서 보관",
    },
}


class FakeGet:
    def __init__(self, missing=()):
        self.calls, self.missing = [], set(missing)

    def __call__(self, path):
        self.calls.append(path)
        if any(m in path for m in self.missing):
            raise ae.ApiError(404, None, None)
        if path == "/recipes/17":
            return {"data": RECIPE}
        if path.startswith("/seasonal-foods?"):
            assert "month=12" in path
            return {"data": {"items": [{"id": "uuid-1", "source_id": "m12-5"}]}}
        if path == "/seasonal-foods/uuid-1":
            return {"data": SEASONAL}
        raise AssertionError(path)


def test_gold_title_rules_match_search_evaluation():
    rq = {"kind": "recipe", "name_any": ["두부", "계란찜"]}
    assert is_gold_title(rq, "recipe", "순두부찌개")
    assert not is_gold_title(
        rq, "seasonal", "12월 두부"
    )  # 레시피 질문의 정답은 레시피만
    assert is_gold_title(
        {"kind": "recipe", "name_all": ["버섯", "국"]}, "recipe", "버섯 들깨국"
    )
    assert not is_gold_title(
        {"kind": "recipe", "name_all": ["버섯", "국"]}, "recipe", "버섯볶음"
    )
    sq = {"kind": "seasonal", "names": ["늙은 호박"]}
    assert is_gold_title(sq, "seasonal", "11월 늙은 호박")
    assert not is_gold_title(sq, "seasonal", "11월 호박")
    assert not is_gold_title({"kind": "none"}, "recipe", "두부")
    chunks = [
        {"source_type": "recipe", "source_id": "1", "title": "두부조림"},
        {"source_type": "recipe", "source_id": "1", "title": "두부조림"},
        {"source_type": "recipe", "source_id": "2", "title": "미역국"},
    ]
    assert gold_ids(rq, chunks) == {("recipe", "1")}


def test_source_text_rebuilds_index_chunks_and_attach_caches():
    get = FakeGet()
    rows = [
        _row("R01", "recipe", _chat("[1]", [_src(1, "recipe", "17", "두부 계란찜")])),
        _row("R02", "recipe", _chat("[1]", [_src(1, "recipe", "17", "두부 계란찜")])),
        _row(
            "S01",
            "seasonal",
            _chat("[1]", [_src(1, "seasonal", "m12-5", "12월 배추")]),
        ),
        _row("N01", "none", _chat("일반 답")),
        {"id": "N02", "kind": "none", "q": "q", "error": {"code": "AI_BUSY"}},
    ]
    fe.attach_evidence(rows, get)
    assert get.calls.count("/recipes/17") == 1  # 같은 자료는 한 번만
    recipe_text = rows[0]["evidence"][0]["text"]
    assert recipe_text.startswith("[레시피] 두부 계란찜")
    assert (
        "재료: 두부 100g / 달걀 2개" in recipe_text
        and "2. 달걀과 섞어 찐다." in recipe_text
    )
    seasonal_text = rows[2]["evidence"][0]["text"]
    assert "고르는 법:" in seasonal_text and "신문지에 싸서" in seasonal_text
    assert "evidence" not in rows[3] and "evidence" not in rows[4]


def test_missing_source_is_marked_not_fatal():
    rows = [
        _row("R01", "recipe", _chat("[1]", [_src(1, "recipe", "17", "두부 계란찜")]))
    ]
    fe.attach_evidence(rows, FakeGet(missing={"/recipes/17"}))
    assert rows[0]["evidence"][0]["error"] == "HTTP 404"
    r = fe.analyze_row(rows[0])
    assert r["sources"][0]["evidence_error"] == "HTTP 404"
    assert "원문 못 받음" in fe._flags_cell(r)


def test_analyze_grounded_plain_none_and_error():
    get = FakeGet()
    grounded = _row(
        "R01",
        "recipe",
        _chat(
            "두부를 으깨 달걀과 찌세요 [1]. 葉 一",
            [_src(1, "recipe", "17", "두부 계란찜"), _src(2, "recipe", "9", "미역국")],
        ),
        rule={"name_any": ["두부"]},
    )
    grounded["data"]["sources"] = grounded["data"]["sources"][:1]
    fe.attach_evidence([grounded], get)
    grounded["evidence"][0]["text"] += "\n葉"
    r = fe.analyze_row(grounded)
    assert r["status"] == "grounded" and r["gold_hit"] is True
    assert r["citation_ok"] is True and r["cited_numbers"] == [1]
    assert r["han_flags"] == ["一"]  # 근거 원문에 있는 한자는 뺀다

    plain = fe.analyze_row(
        _row("R02", "recipe", _chat("두부조림을 해 보세요."), {"name_any": ["두부"]})
    )
    assert (
        plain["status"] == "plain"
        and plain["gold_hit"] is None
        and plain["citation_ok"]
    )
    leftover = fe.analyze_row(_row("R03", "recipe", _chat("두부조림 [2]")))
    assert leftover["citation_ok"] is False  # 일반 답에 번호가 남으면 서버 버그

    wrong = fe.analyze_row(
        _row(
            "S01",
            "seasonal",
            _chat("[1]", [_src(1, "seasonal", "m11-1", "11월 호박")]),
            {"names": ["늙은 호박"]},
        )
    )
    assert (
        wrong["gold_hit"] is False
        and wrong["sources"][0]["evidence_error"] == "NOT_FETCHED"
    )
    off = fe.analyze_row(
        _row("N01", "none", _chat("[1]", [_src(1, "recipe", "17", "두부")]))
    )
    assert off["status"] == "grounded" and off["gold_hit"] is None
    err = fe.analyze_row(
        {"id": "N02", "kind": "none", "q": "q", "error": {"code": "AI_BUSY"}}
    )
    assert err == {
        "id": "N02",
        "kind": "none",
        "q": "q",
        "elapsed_sec": None,
        "status": "error",
        "error": "AI_BUSY",
    }


@pytest.mark.parametrize("change", ["answer", "evidence", "rule", "question"])
def test_judgment_is_bound_to_answer_and_evidence(change):
    row = _row(
        "R01",
        "recipe",
        _chat("두부를 찌세요 [1]", [_src(1, "recipe", "17", "두부 계란찜")]),
        {"name_any": ["두부"]},
        [
            {
                "number": 1,
                "source_type": "recipe",
                "source_id": "17",
                "text": "두부를 찐다",
            }
        ],
    )
    first = fe.analyze_row(row)
    judgments = {
        "R01": {
            "verdict": "맞음",
            "note": "",
            "answer_sha256": first["answer_sha256"],
            "context_sha256": first["context_sha256"],
        }
    }
    assert ae.judgment_for(first, judgments)["verdict"] == "맞음"
    changed = json.loads(json.dumps(row))
    if change == "answer":
        changed["data"]["answer"] = "두부를 튀기세요 [1]"
    elif change == "evidence":
        changed["evidence"][0]["text"] = "두부를 튀긴다"
    elif change == "rule":
        changed["gold_rule"] = {"name_any": ["계란"]}
    else:
        changed["q"] = "다른 질문"
    verdict = ae.judgment_for(fe.analyze_row(changed), judgments)["verdict"]
    assert verdict.startswith("판정 없음")


def test_collect_posts_to_general_chat_without_region():
    calls = []

    def send(path, body, token):
        calls.append((path, body))
        if path == "/auth/guest":
            return {"data": {"access_token": "t"}}
        return {"data": _chat("답"), "meta": {"request_id": "r"}}

    questions = {
        "questions": [
            {"id": "W01", "kind": "welfare", "q": "복지", "ids": ["A"]},
            {"id": "R01", "kind": "recipe", "q": "레시피", "name_any": ["두부"]},
            {"id": "N01", "kind": "none", "q": "없음"},
        ]
    }
    res = ae.collect(
        questions,
        send,
        region=None,
        district=None,
        kinds=fe.DEFAULT_KINDS,
        pause=0,
        sleep=lambda s: None,
        path=fe.ENDPOINT,
    )
    assert [r["id"] for r in res["rows"]] == ["R01", "N01"]
    chat = [body for path, body in calls if path == "/ai/chat"]
    assert chat == [
        {"message": "레시피", "allow_external_processing": True},
        {"message": "없음", "allow_external_processing": True},
    ]


def test_report_counts_and_is_deterministic(tmp_path):
    rows = [
        _row(
            "R01",
            "recipe",
            _chat("두부를 찌세요 [1]", [_src(1, "recipe", "17", "두부 계란찜")]),
            {"name_any": ["두부"]},
            [
                {
                    "number": 1,
                    "source_type": "recipe",
                    "source_id": "17",
                    "text": "두부를 찐다",
                }
            ],
        ),
        _row("R02", "recipe", _chat("일반 답"), {"name_any": ["죽"]}),
        _row("N01", "none", _chat("날씨는 앱에서 볼 수 없어요")),
    ]
    results = {
        "base_url": "https://api.test",
        "questions_sha256": "q" * 64,
        "started_at": "2026-12-04 21:00:00",
        "finished_at": "2026-12-04 21:02:00",
        "guest_sessions": 1,
        "stopped": None,
        "rows": rows,
    }
    path = tmp_path / "rag_food_answer_eval_x.json"
    path.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    first = fe.analyze_row(rows[0])
    (tmp_path / "rag_food_answer_eval_x_judgments.json").write_text(
        json.dumps(
            {
                "results_sha256": ae.evaluation_sha256(results),
                "items": {
                    "R01": {
                        "verdict": "맞음",
                        "note": "자료대로",
                        "answer_sha256": first["answer_sha256"],
                        "context_sha256": first["context_sha256"],
                    }
                },
                "findings": ["해석 한 줄"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out = tmp_path / "report.md"
    args = ["report", "--results", str(path), "--report", str(out)]
    assert fe.main(args) == 0
    text = out.read_text(encoding="utf-8")
    assert "| 레시피·제철 질문에 근거가 붙음 | 1/2 (50%) |" in text
    assert "| 근거 붙은 답이 정답 자료(이름 규칙)를 인용 | 1/1 (100%) |" in text
    assert "| 정답 없음 질문에 근거가 붙지 않음 | 1/1 (100%) |" in text
    assert "| 사람 판정 (근거 붙은 답 1건) | 맞음 1 |" in text
    assert "**판정: 맞음** — 자료대로" in text and "## 4. 해석" in text
    assert fe.main(args) == 0 and out.read_text(encoding="utf-8") == text
