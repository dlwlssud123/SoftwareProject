"""실서버 복지 답변 평가 — 자동 점검·수집 흐름·보고서 (서버 없이)."""

import io
import json
import urllib.request
from email.message import Message
from urllib.response import addinfourl

import pytest
from agetech_data.rag import answer_eval as ae


def test_authenticated_collector_never_follows_cross_origin_redirects(monkeypatch):
    seen = []

    class Transport(urllib.request.HTTPHandler):
        def http_open(self, request):
            seen.append(request)
            headers = Message()
            status = 302 if len(seen) == 1 else 200
            if status == 302:
                headers["Location"] = "http://other.test/capture"
            response = addinfourl(io.BytesIO(b"{}"), headers, request.full_url, status)
            response.msg = "Found" if status == 302 else "OK"
            return response

    original = urllib.request.build_opener
    monkeypatch.setattr(
        urllib.request,
        "build_opener",
        lambda *handlers: original(Transport(), *handlers),
    )
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, **kwargs: original(Transport()).open(req, **kwargs),
    )
    with pytest.raises(ae.ApiError) as error:
        ae.http_sender("http://source.test")("/ai/welfare-chat", {}, "fixture-token")
    assert error.value.status == 302
    assert (
        len(seen) == 1 and seen[0].get_header("Authorization") == "Bearer fixture-token"
    )


@pytest.mark.parametrize(
    "change", ["question", "source", "status", "region", "gold", "legacy"]
)
def test_human_judgment_is_bound_to_question_and_evidence(change):
    row = {
        "id": "W01",
        "kind": "welfare",
        "q": "얼마인가요?",
        "gold_ids": ["A"],
        "elapsed_sec": 1.0,
        "data": _data(
            "generated", "월 30만 원 [1]", [_source(1, "A", excerpt="월 30만 원")]
        ),
    }
    analyzed = ae.analyze_row(row)
    judgment = {
        "answer_sha256": analyzed["answer_sha256"],
        "context_sha256": analyzed.get("context_sha256"),
        "verdict": "맞음",
    }
    changed = json.loads(json.dumps(row))
    if change == "question":
        changed["q"] = "신청 방법은?"
    elif change == "source":
        changed["data"]["sources"][0]["excerpt"] = "월 20만 원"
    elif change == "status":
        changed["data"]["answer_status"] = "references_only"
    elif change == "region":
        changed["data"]["district"] = "중구"
    elif change == "gold":
        changed["gold_ids"] = ["B"]
    else:
        judgment.pop("context_sha256")
    actual = ae.judgment_for(ae.analyze_row(changed), {"W01": judgment})
    assert actual is None or actual["verdict"] != "맞음"


def test_findings_require_the_exact_results_snapshot(tmp_path):
    results = {
        "rows": [{"data": {"answer": "같은 답", "sources": [{"excerpt": "원문"}]}}]
    }
    path = tmp_path / "judgments.json"
    path.write_text(
        json.dumps(
            {
                "results_sha256": ae.evaluation_sha256(results),
                "items": {},
                "findings": ["기존 해석"],
            }
        ),
        encoding="utf-8",
    )
    assert ae.load_judgments(path, results)[1] == ["기존 해석"]
    changed = json.loads(json.dumps(results))
    changed["rows"][0]["data"]["sources"][0]["excerpt"] = "바뀐 원문"
    assert ae.load_judgments(path, changed)[1] == []


def test_grouped_citations_match_the_welfare_api_contract():
    row = {
        "id": "W01",
        "kind": "welfare",
        "q": "질문",
        "gold_ids": ["A"],
        "elapsed_sec": 1,
        "data": _data(
            "generated", "두 자료 [1, 2]", [_source(1, "A"), _source(2, "B")]
        ),
    }
    analyzed = ae.analyze_row(row)
    assert analyzed["cited_numbers"] == [1, 2] and analyzed["citation_ok"]
    assert ae.number_flags("자료 [1, 2]", "") == []


def test_number_flags_find_added_frequency():
    # 12/01 실서버 답: 원문은 '지원 주기: 주'뿐인데 답에 '주 1회'
    ref = "대구광역시 저소득 재가노인 식사배달\n지원 내용: 도시락 및 밑반찬 배달\n지원 주기: 주"
    flags = ae.number_flags("도시락 및 밑반찬을 주 1회 배달해요 [1].", ref)
    assert flags == [{"text": "주 1회", "kind": "missing"}]


def test_number_flags_accept_same_amount_in_other_forms():
    ref = "지원 대상: 만 65세 이상\n지원 금액: 월 300,000원, 연 2회"
    answer = "65세 이상이면 월 30만 원을 받을 수 있어요 [1]. 연 2회 [1]"
    assert ae.number_flags(answer, ref) == []
    # 숫자는 있지만 앞말이 다름 → 표현 다름
    assert ae.number_flags("월 2회 지원 [1]", ref) == [
        {"text": "월 2회", "kind": "context"}
    ]
    # 인용 번호는 숫자로 세지 않음
    assert ae.number_flags("자료 [3] 참고", "") == []


def test_region_flags():
    ref = "전국 공통 사업\n보건복지부"
    assert ae.region_flags("대구광역시에서 지원해요 [1]", ref) == ["대구광역시"]
    assert (
        ae.region_flags("대구에서 지원해요 [1]", "대구광역시 남구 사업") == []
    )  # 줄임말도 같은 시도
    assert ae.region_flags("남구에서 지원해요", ref, district="남구") == ["남구"]
    assert ae.region_flags("남구에서 지원해요", "대구 남구청", district="남구") == []


def test_han_flags():
    # 12/02 실서버 답(W14)에 섞인 중국어 글자
    assert ae.han_flags(
        "장수축하물품을一次성 제공. 신청은 거주地 행정복지센터 [1]"
    ) == ["一次", "地"]
    assert ae.han_flags("한글만 [1]") == []
    gen = {
        "id": "W14",
        "kind": "welfare",
        "q": "q",
        "gold_ids": [],
        "elapsed_sec": 1.0,
        "data": _data(
            "generated",
            "子 3인 가구와 一次성 [1]",
            [_source(1, "A", excerpt="“자(子)”3인")],
        ),
    }
    assert ae.analyze_row(gen)["han_flags"] == ["一次"]  # 원문에 있는 한자는 빼고


def _source(n, sid, title="사업", excerpt="본문"):
    return {
        "number": n,
        "service_id": sid,
        "scope": "welfare_central",
        "title": title,
        "excerpt": excerpt,
        "url": None,
        "checked_at": None,
    }


def _data(status, answer, sources):
    return {
        "answer": answer,
        "provider": "NVIDIA",
        "model": "m",
        "answer_status": status,
        "evidence_status": "ok",
        "index_version": "v1",
        "region": "대구광역시",
        "district": "남구",
        "notes": [],
        "sources": sources,
        "notice": "…",
    }


def test_analyze_row_generated_and_references():
    gen = {
        "id": "W01",
        "kind": "welfare",
        "q": "질문",
        "gold_ids": ["A"],
        "elapsed_sec": 3.2,
        "data": _data(
            "generated",
            "기초연금은 월 30만 원 [1]",
            [_source(1, "A", "기초연금", "월 300,000원")],
        ),
    }
    r = ae.analyze_row(gen)
    assert (
        r["status"] == "generated"
        and r["gold_hit"] is True
        and r["citation_ok"] is True
    )
    assert r["number_flags"] == [] and r["region_flags"] == []
    bad = {**gen, "data": _data("generated", "설명 [1] [2]", [_source(1, "B")])}
    r = ae.analyze_row(bad)
    assert r["citation_ok"] is False and r["gold_hit"] is False
    ref = {
        **gen,
        "data": _data(
            "references_only", "고정 문구", [_source(1, "B"), _source(2, "A")]
        ),
    }
    r = ae.analyze_row(ref)
    assert r["gold_hit"] is True and "citation_ok" not in r
    none = {
        "id": "N01",
        "kind": "none",
        "q": "q",
        "gold_ids": [],
        "elapsed_sec": 1.0,
        "data": _data("no_evidence", "없음", []),
    }
    assert ae.analyze_row(none)["gold_hit"] is None
    err = {
        "id": "W02",
        "kind": "welfare",
        "q": "q",
        "gold_ids": ["A"],
        "http_status": 503,
        "elapsed_sec": 1.0,
        "error": {"code": "RAG_SEARCH_UNAVAILABLE", "message": "…"},
    }
    assert ae.analyze_row(err) == {
        "id": "W02",
        "kind": "welfare",
        "q": "q",
        "elapsed_sec": 1.0,
        "status": "error",
        "error": "RAG_SEARCH_UNAVAILABLE",
    }


QUESTIONS = {
    "questions": [
        {"id": f"W{i:02d}", "kind": "welfare", "q": f"질문{i}", "ids": ["A"]}
        for i in range(1, 5)
    ]
    + [
        {"id": "R01", "kind": "recipe", "q": "레시피"},
        {"id": "N01", "kind": "none", "q": "없음"},
    ]
}


class FakeServer:
    def __init__(self, fail=None):
        self.calls, self.tokens, self.fail = [], 0, fail or {}

    def __call__(self, path, body, token):
        self.calls.append((path, body, token))
        if path == "/auth/guest":
            self.tokens += 1
            return {"data": {"access_token": f"t{self.tokens}"}}
        queue = self.fail.get(body["message"])
        if queue:
            raise queue.pop(0)
        return {
            "data": _data("generated", "답 [1]", [_source(1, "A")]),
            "meta": {"request_id": "r"},
        }


def test_collect_rotates_sessions_and_skips_other_kinds():
    srv = FakeServer()
    res = ae.collect(
        QUESTIONS,
        srv,
        region="대구광역시",
        district="남구",
        per_session=2,
        pause=0,
        sleep=lambda s: None,
    )
    assert [r["id"] for r in res["rows"]] == [
        "W01",
        "W02",
        "W03",
        "W04",
        "N01",
    ]  # 레시피 질문은 보내지 않음
    assert res["guest_sessions"] == 3 and res["stopped"] is None
    chat = [c for c in srv.calls if c[0] == "/ai/welfare-chat"]
    assert [c[2] for c in chat] == ["t1", "t1", "t2", "t2", "t3"]
    assert chat[0][1] == {
        "message": "질문1",
        "allow_external_processing": True,
        "region": "대구광역시",
        "district": "남구",
    }


def test_collect_retries_busy_and_new_session_on_user_limit():
    limit = ae.ApiError(429, "AI_DAILY_LIMIT", "한도")
    srv = FakeServer(
        {"질문1": [ae.ApiError(429, "AI_BUSY", "바쁨", "3")], "질문2": [limit]}
    )
    slept = []
    res = ae.collect(
        QUESTIONS,
        srv,
        region=None,
        district=None,
        kinds=("welfare",),
        pause=0,
        sleep=slept.append,
    )
    assert [r["data"]["answer_status"] for r in res["rows"]] == ["generated"] * 4
    assert res["rows"][0]["attempts"] == 2 and 3 in slept
    assert res["guest_sessions"] == 2  # 질문2에서 새 세션
    assert "region" not in srv.calls[1][1]


def test_collect_stops_on_global_limit():
    def limit():
        return ae.ApiError(429, "AI_DAILY_LIMIT", "한도")

    srv = FakeServer({"질문2": [limit(), limit()]})
    res = ae.collect(
        QUESTIONS,
        srv,
        region=None,
        district=None,
        kinds=("welfare",),
        pause=0,
        sleep=lambda s: None,
    )
    assert [r["id"] for r in res["rows"]] == ["W01", "W02"]
    assert (
        res["stopped"] == "AI_DAILY_LIMIT(전체)"
        and res["rows"][1]["error"]["code"] == "AI_DAILY_LIMIT"
    )


def test_render_attaches_judgment_only_for_same_answer(tmp_path):
    rows = [
        {
            "id": "W01",
            "kind": "welfare",
            "q": "질문",
            "gold_ids": ["A"],
            "elapsed_sec": 3.0,
            "data": _data(
                "generated",
                "주 1회 배달 [1]",
                [_source(1, "A", "식사배달", "지원 주기: 주")],
            ),
        },
        {
            "id": "N01",
            "kind": "none",
            "q": "강아지",
            "gold_ids": [],
            "elapsed_sec": 1.0,
            "data": _data("no_evidence", "고정", []),
        },
    ]
    results = {
        "base_url": "https://x",
        "guest_sessions": 1,
        "started_at": "s",
        "finished_at": "f",
        "region": "대구광역시",
        "district": "남구",
        "rows": rows,
    }
    analyzed = [ae.analyze_row(r, "남구") for r in rows]
    sha = analyzed[0]["answer_sha256"]
    judged = {
        "W01": {
            "answer_sha256": sha,
            "context_sha256": analyzed[0]["context_sha256"],
            "verdict": "일부 맞음",
            "note": "주 1회 덧붙임",
        },
        "N01": {
            "answer_sha256": analyzed[1]["answer_sha256"],
            "context_sha256": analyzed[1]["context_sha256"],
            "verdict": "적절",
        },
    }
    text = ae.render(
        results,
        analyzed,
        judged,
        results_rel="r.json",
        judgments_rel=None,
        questions_sha="abc",
    )
    assert (
        "**판정: 일부 맞음** — 주 1회 덧붙임" in text
        and "주 1회 |" not in text.split("## 2.")[0]
    )
    assert "| 사람 판정 (AI 설명 + 정답 없음 질문 2건) | 일부 맞음 1, 적절 1 |" in text
    assert "## 4. 해석" not in text
    with_findings = ae.render(
        results,
        analyzed,
        judged,
        results_rel="r.json",
        judgments_rel=None,
        questions_sha="abc",
        findings=["원인은 X"],
    )
    assert (
        "## 4. 해석\n\n- 원인은 X" in with_findings
        and "## 5. 읽는 법·한계" in with_findings
    )
    assert (
        "| 원문에 없는 숫자 표현이 있는 답 | 1/1 (100%) (숫자부터 없음 1건) |" in text
    )
    stale = {"W01": {"answer_sha256": "0" * 64, "verdict": "맞음"}}
    assert "판정 없음(답이 바뀜)" in ae.render(
        results,
        analyzed,
        stale,
        results_rel="r.json",
        judgments_rel=None,
        questions_sha="abc",
    )
