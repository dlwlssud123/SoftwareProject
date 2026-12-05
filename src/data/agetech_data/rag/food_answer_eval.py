"""실서버 AI 도우미 음식 답변 평가 — 레시피·제철 질문을 공개 API(POST /api/v1/ai/chat)로 보내 근거가 붙는지·맞는지 잰다.

    # 1) 수집 — 서버의 AI 하루 한도를 쓴다. 기본은 레시피 14 + 제철 6 + 정답 없음 6 = 26건(게스트 세션 15건마다 새로).
    #    답을 다 받은 뒤 붙은 자료의 원문을 공개 조회 API로 받는다(한도 안 씀).
    uv run --no-sync python -m agetech_data.rag.food_answer_eval collect --base-url https://<API 주소> \\
        --out docs/data/samples/rag_food_answer_eval_<날짜>.json
    # 2) 보고서 — 수집 결과(+ 사람 판정 파일)로 docs/data/rag_food_answer_eval_report.md
    uv run --no-sync python -m agetech_data.rag.food_answer_eval report \\
        --results docs/data/samples/rag_food_answer_eval_<날짜>.json

AI 도우미(/ai/chat)는 질문이 게시 레시피·이달의 식재료 청크와 강하게 맞으면(근거 상태 ok, 1위 유사도 0.53 이상)
그 자료로 답하고 모델이 인용한 자료를 sources로 돌려준다. 맞지 않거나 모델 답의 인용 번호가 자료와 어긋나면
예전처럼 일반 답(sources 없음)이다(backend app/services/food_rag.py). 검색 순위는 rag_search_report.md가 본다.

잰 것
- 근거 붙음: 레시피·제철 질문은 자료가 붙어야(grounded), 정답 없음 질문은 붙지 않아야(plain) 맞다.
- 정답 자료 인용: 붙은 자료 제목이 질문의 정답 규칙(rag_eval_questions.json의 name_any·name_all·names —
  검색 평가와 같은 판정, evaluate.is_gold_title)에 맞는지.
- 인용 번호 일치: 답 글의 [n] 번호 집합 = 붙은 자료 번호 집합(서버도 같은 검사를 하므로 어긋나면 서버 버그).
  일반 답에는 [n]이 남지 않아야 한다(서버가 지운다).
- 한자 섞임: 답 글에 근거 원문에 없는 한자가 있으면 표시.
- 근거 원문: 붙은 자료를 공개 조회 API(GET /recipes/{id}, GET /seasonal-foods)로 받아 색인과 같은 규칙
  (rag.chunks)으로 청크 글을 다시 만들어 결과에 남긴다. 사람 판정은 답을 이 글과 대조한다.
- 사람 판정(판정 파일): 근거가 붙은 답 — 맞음·일부 맞음·틀림.
- 응답 시간: 요청을 보내고 응답을 다 받을 때까지(이 PC 기준, 공개 터널 왕복 포함).

판정 파일·해석 문단의 지문 규칙은 answer_eval과 같다(답 지문 + 질문·근거 지문, 해석은 전체 결과 지문).
같은 입력이면 같은 출력(보고서에 만든 시각을 넣지 않음 — 수집 시각은 결과 파일에서 옮김).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from collections import Counter
from pathlib import Path

from agetech_data import paths
from agetech_data.rag import answer_eval as ae
from agetech_data.rag.chunks import recipe_chunks, seasonal_chunks
from agetech_data.rag.evaluate import is_gold_title
from agetech_data.recommend_eval import http_getter

ENDPOINT = "/ai/chat"
DEFAULT_KINDS = ("recipe", "seasonal", "none")
FOOD_KINDS = ("recipe", "seasonal")
KIND_LABEL = {"recipe": "레시피", "seasonal": "제철", "none": "정답 없음"}
STATUSES = ("grounded", "plain")
STATUS_LABEL = {"grounded": "근거 붙음", "plain": "일반 답"}
GOLD_KEYS = ("name_any", "name_all", "names")
VERDICTS = ("맞음", "일부 맞음", "틀림")
_SEASONAL_ID = re.compile(r"^m(\d{1,2})-")


# ---------------------------------------------------------------- 근거 원문


def source_text(source: dict, get) -> str:
    """붙은 자료 하나 → 색인과 같은 규칙으로 만든 청크 글(청크가 여럿이면 빈 줄로 잇는다).

    get(path) → 응답 JSON (recommend_eval.http_getter — 토큰 없이 공개 조회만)."""
    sid = source["source_id"]
    if source["source_type"] == "recipe":
        record = get(f"/recipes/{urllib.parse.quote(sid, safe='')}")["data"]
        chunks = recipe_chunks(record, "eval")
    else:
        params: dict = {"q": source["title"].split(" ", 1)[-1], "limit": 50}
        if m := _SEASONAL_ID.match(sid):
            params["month"] = int(m.group(1))
        items = get("/seasonal-foods?" + urllib.parse.urlencode(params))["data"][
            "items"
        ]
        item = next((i for i in items if i.get("source_id") == sid), None)
        if item is None:
            raise ae.ApiError(404, "SEASONAL_NOT_FOUND", sid)
        row = get(f"/seasonal-foods/{item['id']}")["data"]
        # 공개 API는 게시·상세 있는 식재료만 준다
        chunks = seasonal_chunks(
            {**row, "is_published": True, "detail_status": "ok"}, "eval"
        )
    if not chunks:
        raise ae.ApiError(404, "NO_CHUNKS", sid)
    return "\n\n".join(c.content for c in chunks)


def attach_evidence(rows: list[dict], get) -> None:
    """근거가 붙은 행마다 row['evidence'] = [{number, source_type, source_id, text | error}]. 같은 자료는 한 번만 받는다."""
    cache: dict[tuple[str, str], dict] = {}
    for row in rows:
        sources = (row.get("data") or {}).get("sources") or []
        if not sources:
            continue
        evidence = []
        for s in sources:
            key = (s["source_type"], s["source_id"])
            if key not in cache:
                try:
                    cache[key] = {"text": source_text(s, get)}
                except (ae.ApiError, KeyError, TypeError) as e:
                    # 응답 형식이 달라도 수집한 답은 남기고, 이 자료만 '원문 못 받음'으로 둔다
                    code = getattr(e, "code", None) or (
                        f"HTTP {e.status}"
                        if isinstance(e, ae.ApiError)
                        else "BAD_RESPONSE"
                    )
                    cache[key] = {"error": code}
            evidence.append(
                {
                    "number": s["number"],
                    "source_type": s["source_type"],
                    "source_id": s["source_id"],
                    **cache[key],
                }
            )
        row["evidence"] = evidence


# ---------------------------------------------------------------- 자동 점검


def context_sha256(row: dict) -> str:
    return ae.evaluation_sha256(
        {
            "id": row["id"],
            "kind": row["kind"],
            "q": row["q"],
            "gold_rule": row.get("gold_rule") or {},
            "data": row.get("data"),
            "evidence": row.get("evidence") or [],
        }
    )


def analyze_row(row: dict) -> dict:
    data = row.get("data")
    out = {
        "id": row["id"],
        "kind": row["kind"],
        "q": row["q"],
        "elapsed_sec": row.get("elapsed_sec"),
    }
    if data is None:
        code = (row.get("error") or {}).get("code") or f"HTTP {row.get('http_status')}"
        return {**out, "status": "error", "error": code}
    question = {"kind": row["kind"], **(row.get("gold_rule") or {})}
    sources = data.get("sources") or []
    evidence = {e["number"]: e for e in row.get("evidence") or []}
    reference = "\n".join(
        f"{s['title']}\n{evidence.get(s['number'], {}).get('text', '')}"
        for s in sources
    )
    cited = {
        int(n) for group in ae._CITE.findall(data["answer"]) for n in group.split(",")
    }
    listed = [
        {
            "number": s["number"],
            "source_type": s["source_type"],
            "source_id": s["source_id"],
            "title": s["title"],
            "gold": is_gold_title(question, s["source_type"], s["title"]),
            "evidence_error": evidence.get(s["number"], {}).get("error")
            or (None if s["number"] in evidence else "NOT_FETCHED"),
        }
        for s in sources
    ]
    out.update(
        status="grounded" if sources else "plain",
        answer=data["answer"],
        answer_sha256=ae.answer_sha256(data["answer"]),
        context_sha256=context_sha256(row),
        sources=listed,
        gold_hit=(
            any(s["gold"] for s in listed)
            if sources and row["kind"] in FOOD_KINDS
            else None
        ),
        cited_numbers=sorted(cited),
        citation_ok=cited == {s["number"] for s in sources},
        han_flags=[h for h in ae.han_flags(data["answer"]) if h not in reference],
    )
    return out


# ---------------------------------------------------------------- 보고서


def _sources_cell(r: dict) -> str:
    if not r.get("sources"):
        return "—"
    return "<br>".join(
        f"[{s['number']}] {'**' if s['gold'] else ''}{ae._cell(s['title'])}{'**' if s['gold'] else ''}"
        for s in r["sources"]
    )


def _flags_cell(r: dict) -> str:
    parts = []
    if not r["citation_ok"]:
        parts.append(f"인용 번호 {r['cited_numbers']}")
    parts += [f"한자 {x}" for x in r["han_flags"]]
    parts += [
        f"[{s['number']}] 원문 못 받음({s['evidence_error']})"
        for s in r["sources"]
        if s["evidence_error"]
    ]
    return ", ".join(parts) if parts else "—"


def render(
    results: dict,
    analyzed: list[dict],
    judgments: dict,
    *,
    results_rel: str,
    judgments_rel: str | None,
    questions_sha: str,
    findings: list[str] = (),
) -> str:
    rows = analyzed
    meta = [r for r in rows if r["status"] != "error"]
    models = sorted(
        {
            row["data"]["model"]
            for row in results["rows"]
            if row.get("data") and row["data"].get("model")
        }
    )
    L: list[str] = []
    w = L.append
    w("# AI 도우미 음식 답변 평가 보고서 (실서버, 레시피·이달의 식재료 근거)")
    w("")
    w(
        "> 이 파일은 `uv run --no-sync python -m agetech_data.rag.food_answer_eval report "
        f"--results {results_rel}`로 생성됩니다. 직접 고치지 마세요."
    )
    w(
        "> 사람 판정은 "
        + (f"`{judgments_rel}`" if judgments_rel else "`<결과 이름>_judgments.json`")
        + "에 적고 다시 생성합니다."
    )
    w("")
    w("| 항목 | 값 |")
    w("|---|---|")
    w(
        f"| API | `{results['base_url']}` `POST /api/v1/ai/chat` (게스트 세션 {results['guest_sessions']}개, "
        "지역·프로필 없음 — 앱 AI 도우미와 같은 입력) |"
    )
    w(
        f"| 수집 | {results['started_at']} ~ {results['finished_at']} (KST), 질문을 하나씩 차례로 보냄 |"
    )
    w(f"| 대화 모델 | {', '.join(f'`{m}`' for m in models) or '—'} |")
    w(
        f"| 질문 | `src/data/agetech_data/resources/rag_eval_questions.json` (sha256 `{questions_sha[:12]}`) 중 "
        f"{', '.join(f'{KIND_LABEL.get(k, k)} {n}' for k, n in Counter(r['kind'] for r in rows).items())} — "
        f"요청 {len(rows)}건{' · 멈춤: ' + results['stopped'] if results.get('stopped') else ''} |"
    )
    w(
        f"| 결과 원본 | `{results_rel}` (답 글·붙은 자료·근거 원문 — 공개 조회 API로 받아 색인 규칙으로 만든 글) |"
    )
    w(f"| 결과 지문 | `{ae.evaluation_sha256(results)}` |")
    w("")

    w("## 1. 요약")
    w("")
    w("| 질문 | 요청 | 근거 붙음 | 일반 답 | 오류 |")
    w("|---|---:|---:|---:|---:|")
    for kind in DEFAULT_KINDS:
        part = [r for r in rows if r["kind"] == kind]
        if not part:
            continue
        c = Counter(r["status"] for r in part)
        w(
            f"| {KIND_LABEL[kind]} | {len(part)} | {c['grounded']} | {c['plain']} | {c['error']} |"
        )
    w("")
    food = [r for r in rows if r["kind"] in FOOD_KINDS]
    food_grounded = [r for r in food if r["status"] == "grounded"]
    grounded = [r for r in meta if r["status"] == "grounded"]
    none_q = [r for r in meta if r["kind"] == "none"]
    w("| 점검 | 결과 |")
    w("|---|---|")
    w(f"| 레시피·제철 질문에 근거가 붙음 | {ae._pct(len(food_grounded), len(food))} |")
    w(
        f"| 근거 붙은 답이 정답 자료(이름 규칙)를 인용 | "
        f"{ae._pct(sum(bool(r['gold_hit']) for r in food_grounded), len(food_grounded))} |"
    )
    w(
        f"| 인용 번호 일치(근거 붙은 답 [n] = 붙은 자료, 일반 답은 [n] 없음) | "
        f"{ae._pct(sum(r['citation_ok'] for r in meta), len(meta))} |"
    )
    w(
        f"| 한자가 섞인 답 | {ae._pct(sum(bool(r['han_flags']) for r in meta), len(meta))} |"
    )
    missing = sum(bool(s["evidence_error"]) for r in grounded for s in r["sources"])
    if missing:
        w(f"| 근거 원문을 못 받은 자료 | {missing}개 (판정 근거 부족) |")
    if none_q:
        w(
            f"| 정답 없음 질문에 근거가 붙지 않음 | "
            f"{ae._pct(sum(r['status'] == 'plain' for r in none_q), len(none_q))} |"
        )
    verdicts = Counter(
        (ae.judgment_for(r, judgments) or {}).get("verdict", "판정 없음")
        for r in grounded
    )
    w(
        f"| 사람 판정 (근거 붙은 답 {len(grounded)}건) | "
        f"{', '.join(f'{k} {v}' for k, v in sorted(verdicts.items())) or '—'} |"
    )
    w("")
    w(
        "응답 시간(초, 이 PC → 공개 터널 → 서버, 질문 임베딩·검색·대화 모델·자료 재확인 포함):"
    )
    w("")
    w("| 구분 | 건수 | 중앙값 | 90% | 최대 |")
    w("|---|---:|---:|---:|---:|")
    w(ae._time_row("전체", [r["elapsed_sec"] for r in meta]))
    for s in STATUSES:
        w(
            ae._time_row(
                STATUS_LABEL[s], [r["elapsed_sec"] for r in meta if r["status"] == s]
            )
        )
    w("")

    w("## 2. 질문별 결과")
    w("")
    w(
        "굵은 글씨 = 정답 규칙에 맞는 자료. 근거 붙음이면 모델이 인용한 자료만 붙는다(서버가 인용 번호를 검사)."
    )
    w("")
    w("| ID | 질문 | 상태 | 붙은 자료 | 자동 표시 | 판정 | 초 |")
    w("|---|---|---|---|---|---|---:|")
    for r in rows:
        if r["status"] == "error":
            w(
                f"| {r['id']} | {ae._cell(r['q'])} | 오류 `{r['error']}` | — | — | — | "
                f"{r['elapsed_sec'] or 0:.1f} |"
            )
            continue
        j = ae.judgment_for(r, judgments) if r["status"] == "grounded" else None
        w(
            f"| {r['id']} | {ae._cell(r['q'])} | {STATUS_LABEL[r['status']]} | {_sources_cell(r)} | "
            f"{_flags_cell(r)} | {j['verdict'] if j else '—'} | {r['elapsed_sec']:.1f} |"
        )
    w("")

    w("## 3. 근거 붙은 답과 판정")
    w("")
    w(
        "일반 답(자료 없음)은 예전 AI 도우미와 같은 답이라 싣지 않는다 — 답 글은 결과 원본에 있다."
    )
    w("")
    for r in grounded:
        w(f"### {r['id']} {r['q']}")
        w("")
        w(f"- {KIND_LABEL[r['kind']]} 질문 · {r['elapsed_sec']:.1f}초")
        w(f"- 답 지문: `{r['answer_sha256']}`")
        w(f"- 질문·근거 지문: `{r['context_sha256']}`")
        w("")
        for line in r["answer"].splitlines() or [r["answer"]]:
            w(f"> {line}" if line.strip() else ">")
        w("")
        for s in r["sources"]:
            kind = "레시피" if s["source_type"] == "recipe" else "이달의 식재료"
            w(
                f"- [{s['number']}] {s['title']} ({kind} `{s['source_id']}`){' — 정답 규칙' if s['gold'] else ''}"
            )
        flags = _flags_cell(r)
        if flags != "—":
            w(f"- 자동 표시: {flags}")
        j = ae.judgment_for(r, judgments)
        if j:
            w(
                f"- **판정: {j['verdict']}**"
                + (f" — {j['note']}" if j.get("note") else "")
            )
        w("")

    if findings:
        w("## 4. 해석")
        w("")
        for f in findings:
            w(f"- {f}")
        w("")
    w(f"## {5 if findings else 4}. 읽는 법·한계")
    w("")
    w(
        "- 한 번 수집한 결과다. 대화 모델은 같은 질문에도 답이 조금씩 달라질 수 있고, 근거가 붙는지는 모델이 인용 "
        "번호를 맞게 달았는지에도 달려 있다(어긋나면 서버가 자료를 떼고 일반 답으로 돌려준다)."
    )
    w(
        "- 일반 답이 된 까닭(1위 유사도가 0.53 아래인지, 모델이 인용하지 않았는지·번호가 어긋났는지)은 응답에 없고 "
        "서버 로그로만 나눌 수 있다: 번호가 어긋나면 `Food answer used without sources reason=citations…`·`url`, "
        "PR #105 배포부터는 인용 없이 답하면 `reason=no_citations`, 그 뒤로 이유 줄이 없으면 유사도 미달이다. "
        "오류는 `AI response rejected reason=…`."
    )
    w(
        "- 근거 원문은 수집 직후 공개 조회 API로 받은 게시 자료를 색인과 같은 규칙으로 다시 만든 글이다. 모델은 "
        "자료마다 질문과 가장 가까운 청크 하나(PR #105부터 1위 자료는 다음으로 가까운 청크까지 둘)만 받으므로, "
        "여러 청크로 나뉜 자료(이달의 식재료 대부분)는 판정 근거가 모델이 본 글보다 넓다."
    )
    w(
        "- 정답 규칙은 이름만 본다(검색 평가와 같음). 규칙 밖 자료를 인용해도 질문에 맞으면 사람 판정에서 맞음으로 본다."
    )
    w(
        "- 판정 기준: **맞음** = 질문에 맞는 레시피·식재료를 자료 내용대로 설명(재료·순서·고르는 법·보관법이 자료와 "
        "같음, 빠뜨린 내용은 메모만) / **일부 맞음** = 맞는 자료지만 자료에 없는 분량·시간·효능을 덧붙이거나, 질문과 "
        "먼 자료를 섞거나, 한자 섞임·꼬인 문장으로 읽기 어려움 / **틀림** = 질문과 다른 자료를 답으로 내놓거나 자료와 "
        "반대되는 내용."
    )
    w("")
    return "\n".join(L)


# ---------------------------------------------------------------- 명령


def _status(row: dict) -> str:
    data = row.get("data")
    if data is None:
        return (row.get("error") or {}).get("code") or "error"
    return "grounded" if data.get("sources") else "plain"


def cmd_collect(args) -> int:
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    header = {
        "about": "AI 도우미 음식 답변 평가 수집 결과 (agetech_data.rag.food_answer_eval collect)",
        "base_url": args.base_url.rstrip("/"),
        "questions_sha256": ae._sha(args.questions),
        "started_at": ae._now(),
    }

    def save(rows, sessions):
        ae._write_json(
            args.out,
            {
                **header,
                "finished_at": ae._now(),
                "guest_sessions": sessions,
                "rows": rows,
            },
        )
        last = rows[-1]
        print(f"{last['id']} {_status(last)} {last.get('elapsed_sec')}s", flush=True)

    res = ae.collect(
        questions,
        ae.http_sender(args.base_url, args.timeout),
        region=None,
        district=None,
        kinds=tuple(args.kinds.split(",")),
        ids=set(args.ids.split(",")) if args.ids else None,
        per_session=args.per_session,
        pause=args.pause,
        on_row=save,
        path=ENDPOINT,
    )
    if not res["rows"]:
        print("보낸 질문이 없습니다.", file=sys.stderr)
        return 1
    finished = ae._now()
    by_id = {q["id"]: q for q in questions["questions"]}
    for row in res["rows"]:
        q = by_id[row["id"]]
        row["gold_rule"] = {k: q[k] for k in GOLD_KEYS if k in q}
    attach_evidence(res["rows"], http_getter(args.base_url, args.timeout))
    ae._write_json(
        args.out,
        {
            **header,
            "finished_at": finished,
            "guest_sessions": res["guest_sessions"],
            "stopped": res["stopped"],
            "rows": res["rows"],
        },
    )
    c = Counter(_status(r) for r in res["rows"])
    print(f"{len(res['rows'])}/{len(res['planned'])}건 {dict(c)} → {ae._rel(args.out)}")
    return 0 if not res["stopped"] else 2


def cmd_report(args) -> int:
    results = json.loads(args.results.read_text(encoding="utf-8"))
    judgments_path = args.judgments or args.results.with_name(
        args.results.stem + "_judgments.json"
    )
    judgments, findings = ae.load_judgments(judgments_path, results)
    analyzed = [analyze_row(r) for r in results["rows"]]
    text = render(
        results,
        analyzed,
        judgments,
        results_rel=ae._rel(args.results),
        judgments_rel=ae._rel(judgments_path) if judgments_path.is_file() else None,
        questions_sha=results.get("questions_sha256", ""),
        findings=findings,
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(text, encoding="utf-8", newline="\n")
    c = Counter(r["status"] for r in analyzed)
    reviewed = sum(
        (ae.judgment_for(r, judgments) or {}).get("verdict") in VERDICTS
        for r in analyzed
        if r["status"] == "grounded"
    )
    print(f"{len(analyzed)}건 {dict(c)}, 판정 {reviewed}건 → {ae._rel(args.report)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="실서버 AI 도우미 음식 답변 평가")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser(
        "collect", help="평가 질문을 서버 API로 보내 결과 JSON 저장 (AI 하루 한도를 씀)"
    )
    c.add_argument(
        "--base-url",
        required=True,
        help="API 주소 (예: https://<터널>.trycloudflare.com)",
    )
    c.add_argument("--out", type=Path, required=True)
    c.add_argument("--questions", type=Path, default=paths.RAG_EVAL_QUESTIONS)
    c.add_argument(
        "--kinds",
        default=",".join(DEFAULT_KINDS),
        help="질문 종류 (쉼표, 기본 recipe,seasonal,none)",
    )
    c.add_argument("--ids", help="이 질문 ID만 (쉼표)")
    c.add_argument(
        "--per-session",
        type=int,
        default=15,
        help="게스트 세션 하나로 보낼 건수 (사용자 한도 30보다 작게)",
    )
    c.add_argument("--pause", type=float, default=2.0, help="요청 사이 쉬는 초")
    c.add_argument("--timeout", type=float, default=120.0)
    r = sub.add_parser("report", help="결과 JSON → 보고서")
    r.add_argument("--results", type=Path, required=True)
    r.add_argument(
        "--judgments", type=Path, help="사람 판정 (기본: <결과 이름>_judgments.json)"
    )
    r.add_argument("--report", type=Path, default=paths.RAG_FOOD_ANSWER_EVAL_REPORT)
    args = ap.parse_args(argv)
    return cmd_collect(args) if args.cmd == "collect" else cmd_report(args)


if __name__ == "__main__":
    raise SystemExit(main())
