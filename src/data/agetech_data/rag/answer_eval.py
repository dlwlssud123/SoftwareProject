"""실서버 복지 AI 답변 평가 — 평가 질문을 공개 API(POST /api/v1/ai/welfare-chat)로 보내 답을 모으고 잰다.

    # 1) 수집 — 서버의 AI 하루 한도(전체 100·사용자 30건, 00시 KST 초기화)를 쓴다.
    #    기본은 복지 18 + 정답 없음 6 = 24건. 게스트 세션(POST /api/v1/auth/guest)을 15건마다 새로 만든다.
    uv run --no-sync python -m agetech_data.rag.answer_eval collect --base-url https://<API 주소> \\
        --out docs/data/samples/rag_answer_eval_<날짜>.json
    # 2) 보고서 — 수집 결과(+ 사람 판정 파일)로 docs/data/rag_answer_eval_report.md
    uv run --no-sync python -m agetech_data.rag.answer_eval report \\
        --results docs/data/samples/rag_answer_eval_<날짜>.json

검색 순위(Hit@k)는 rag_search_report.md(agetech_data.rag.evaluate)가 본다. 여기서는 그 검색 결과로 서버가
실제로 돌려준 '답'을 본다. 레시피·제철 질문은 이 API가 복지 자료만 검색하므로 대상이 아니다.

잰 것
- 답변 상태: generated(AI 설명) / references_only(자료만 — 모델 응답이 형식·인용 검사에 걸리거나 AI 오류)
  / no_evidence(1위 유사도 < 0.40이라 자료도 안 줌)
- 정답 사업: 복지 질문의 정답 source_id(rag_eval_questions.json)가 답에 붙은 자료에 있는지.
  generated면 API가 모델이 인용한 자료만 돌려주므로 '인용한 자료', 그 밖에는 '검색된 상위 5개'.
- 인용 번호 일치: 답 글의 [n] 번호 집합 = 붙은 자료 번호 집합(서버도 같은 검사를 하므로 어긋나면 서버 버그)
- 원문에 없는 숫자: 답 글의 숫자 표현(금액·나이·횟수·기간 — '주 1회' 등)이 인용 자료 본문·제목에 없으면 표시.
  띄어쓰기·쉼표는 무시하고 '30만 원' = '300,000원'은 같게 본다. 숫자는 있는데 앞뒤 말이 다르면 '표현 다름'.
- 원문에 없는 지역: 답 글의 시도 이름이 인용 자료에 없으면 표시(모델에는 사용자 지역을 주지 않는다 —
  자료에서만 알 수 있음). 이용자가 고른 시군구 이름도 같은 방식으로 본다.
- 한자 섞임: 답 글에 인용 자료에 없는 한자가 있으면 표시(대화 모델이 '一次성'처럼 중국어 글자를 섞는 경우)
- 사람 판정(판정 파일): AI 설명 답과 정답 없음 질문의 답을 붙은 자료 원문과 대조 — 맞음·일부 맞음·틀림 / 적절·부적절
- 응답 시간: 요청을 보내고 응답을 다 받을 때까지(이 PC 기준, 공개 터널 왕복 포함)

자동 표시는 후보일 뿐이고 판정은 사람이 한다. 판정은 결과 파일 옆 `<결과 이름>_judgments.json`에
질문 ID별로 적고, 답 글과 질문·근거의 지문이 모두 같을 때만 보고서에 붙인다.
해석 문단은 전체 수집 결과의 지문이 같을 때만 재사용한다.
같은 입력이면 같은 출력(보고서에 만든 시각을 넣지 않음 — 수집 시각은 결과 파일에서 옮김).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agetech_data import paths
from agetech_data.textutil import nfc
from agetech_data.welfare.regions import CTPV, CTPV_ALIASES, normalize_ctpv

API_PREFIX = "/api/v1"
USER_AGENT = "valueflow-rag-answer-eval/1"
DEFAULT_KINDS = ("welfare", "none")
KST = timezone(timedelta(hours=9))
KIND_LABEL = {"welfare": "복지", "none": "정답 없음"}
STATUSES = ("generated", "references_only", "no_evidence")
STATUS_LABEL = {
    "generated": "AI 설명",
    "references_only": "자료만",
    "no_evidence": "근거 없음",
}


# ---------------------------------------------------------------- 수집


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str | None,
        message: str | None,
        retry_after: str | None = None,
    ):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.retry_after = (
            status,
            code,
            message,
            retry_after,
        )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Service tokens must never be forwarded to a redirected origin.
        return None


def http_sender(base_url: str, timeout: float = 120.0):
    """send(path, body, token) → 응답 JSON. 오류 응답은 ApiError(서버 오류 코드 포함)."""
    root = base_url.rstrip("/") + API_PREFIX
    opener = urllib.request.build_opener(_NoRedirect())

    def send(path: str, body: dict, token: str | None) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(
            root + path,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            retry_after = e.headers.get("Retry-After")
            e.close()
            try:
                err = json.loads(raw).get("error") or {}
            except ValueError:
                err = {}
            raise ApiError(
                e.code, err.get("code"), err.get("message"), retry_after
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ApiError(0, "NETWORK", type(e).__name__) from None

    return send


def collect(
    questions: dict,
    send,
    *,
    region: str | None,
    district: str | None,
    kinds=DEFAULT_KINDS,
    ids: set[str] | None = None,
    per_session: int = 15,
    pause: float = 2.0,
    sleep=time.sleep,
    clock=time.perf_counter,
    on_row=None,
    path: str = "/ai/welfare-chat",
) -> dict:
    """질문을 차례로 보낸다(동시에 보내지 않음 — 서버 AI 자리가 2개). 결과 행 목록과 게스트 세션 수를 돌려준다.

    path는 보낼 AI API(기본 복지 질문, 음식 답변 평가는 /ai/chat). region이 없으면 지역을 보내지 않는다.

    - AI_BUSY·AI_PROVIDER_LIMIT(429)는 Retry-After만큼 쉬고 다시(질문당 3번까지)
    - AI_DAILY_LIMIT는 사용자 한도일 수 있어 새 게스트 세션으로 한 번 더, 새 세션에서도 걸리면 전체 한도 → 멈춤
    - 그 밖의 오류는 행에 남기고 다음 질문
    """
    selected = [
        q
        for q in questions["questions"]
        if q["kind"] in kinds and (not ids or q["id"] in ids)
    ]
    rows: list[dict] = []
    state = {"token": None, "used": 0, "sessions": 0}

    def new_session():
        state["token"] = send("/auth/guest", {}, None)["data"]["access_token"]
        state["used"] = 0
        state["sessions"] += 1

    stopped = None
    for i, q in enumerate(selected):
        if state["token"] is None or state["used"] >= per_session:
            new_session()
        body = {"message": q["q"], "allow_external_processing": True}
        if region:
            body["region"] = region
            if district:
                body["district"] = district
        row = {
            "id": q["id"],
            "kind": q["kind"],
            "q": q["q"],
            "gold_ids": q.get("ids", []),
        }
        for attempt in range(1, 4):
            started = clock()
            try:
                payload = send(path, body, state["token"])
            except ApiError as e:
                row.update(
                    http_status=e.status,
                    elapsed_sec=round(clock() - started, 3),
                    attempts=attempt,
                    error={"code": e.code, "message": e.message},
                )
                if e.code == "AI_DAILY_LIMIT":
                    if state["used"] == 0:  # 새 세션에서도 걸림 = 전체 한도
                        stopped = "AI_DAILY_LIMIT(전체)"
                        break
                    new_session()
                    continue
                if e.code != "AI_BUSY":
                    state["used"] += 1  # 한도 계산을 지난 뒤의 오류도 한 건으로 센다
                if (
                    e.status == 429
                    and e.code in ("AI_BUSY", "AI_PROVIDER_LIMIT")
                    and attempt < 3
                ):
                    sleep(min(int(e.retry_after or 5), 90))
                    continue
                break
            row.pop("error", None)
            row.update(
                http_status=200,
                elapsed_sec=round(clock() - started, 3),
                attempts=attempt,
                request_id=(payload.get("meta") or {}).get("request_id"),
                data=payload["data"],
            )
            state["used"] += 1
            break
        rows.append(row)
        if on_row:
            on_row(rows, state["sessions"])
        if stopped:
            break
        if i < len(selected) - 1:
            sleep(pause)
    return {
        "rows": rows,
        "guest_sessions": state["sessions"],
        "stopped": stopped,
        "planned": [q["id"] for q in selected],
    }


# ---------------------------------------------------------------- 자동 점검

_CITE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_PREFIX = r"(?:매주|매월|매년|매일|하루|주|월|연|년)"
_UNIT = (
    r"(?:만\s*원|천\s*원|억\s*원|원|세|살|%|퍼센트|회|번|개월|달|년|주|일|명|시간|분|kg|g|개|가구|등급|급|"
    r"차|곳|종|건|인|만|천|억)"
)
_NUMBER = re.compile(
    rf"(?:(?P<pre>{_PREFIX})\s*)?(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>{_UNIT})?"
)
_MAN_WON = re.compile(r"^(\d+(?:\.\d+)?)(만|천|억)원$")
_SCALE = {"천": 1_000, "만": 10_000, "억": 100_000_000}


def _squash(s: str) -> str:
    return re.sub(r"[\s,]", "", nfc(s))


def _won_forms(token: str) -> list[str]:
    """'30만원' → ['30만원', '300000원'] (원문이 어느 쪽으로 적어도 같게 본다)."""
    m = _MAN_WON.match(token)
    if not m:
        return [token]
    n = float(m.group(1)) * _SCALE[m.group(2)]
    return [token, f"{int(n)}원" if n == int(n) else f"{n}원"]


def number_flags(answer: str, reference: str) -> list[dict]:
    """답 글의 숫자 표현 중 참고 글에 없는 것. kind = 'missing'(숫자부터 없음) / 'context'(숫자는 있으나 앞뒤 말이 다름)."""
    text = _CITE.sub(" ", nfc(answer))
    ref = _squash(reference)
    out, seen = [], set()
    for m in _NUMBER.finditer(text):
        pre = _squash(m.group("pre") or "")
        core = _squash(m.group("num") + (m.group("unit") or ""))
        if pre + core in seen:
            continue
        seen.add(pre + core)
        if any(pre + f in ref for f in _won_forms(core)):
            continue
        if (
            pre
            and any(f in ref for f in _won_forms(core))
            or _squash(m.group("num")) in ref
        ):
            out.append({"text": m.group(0).strip(), "kind": "context"})
        else:
            out.append({"text": m.group(0).strip(), "kind": "missing"})
    return out


_CTPV_NAMES = sorted(set(CTPV) | set(CTPV_ALIASES), key=len, reverse=True)
_CTPV_RE = re.compile("|".join(map(re.escape, _CTPV_NAMES)))


def _ctpv_mentions(text: str) -> set[str]:
    return {c for c in (normalize_ctpv(m) for m in _CTPV_RE.findall(nfc(text))) if c}


def region_flags(answer: str, reference: str, district: str | None = None) -> list[str]:
    """답 글에 나온 시도(·이용자 시군구) 이름 중 참고 글에 없는 것."""
    text = _CITE.sub(" ", nfc(answer))
    missing = sorted(_ctpv_mentions(text) - _ctpv_mentions(reference))
    if district and district in text and district not in nfc(reference):
        missing.append(district)
    return missing


_HAN = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+"
)  # 한자(확장 A·기본·호환)


def han_flags(answer: str) -> list[str]:
    """답 글에 섞인 한자(모델이 중국어 글자를 섞어 쓰는 경우 — 예: '一次성'). 자료 원문에도 있으면 빼지 않는다."""
    return list(dict.fromkeys(_HAN.findall(nfc(answer))))


def answer_sha256(answer: str) -> str:
    return hashlib.sha256(answer.encode("utf-8")).hexdigest()


def evaluation_sha256(value: dict) -> str:
    """Bind human review to the supplied JSON, independent of key order/formatting."""
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()


def context_sha256(row: dict, district: str | None = None) -> str:
    return evaluation_sha256(
        {
            "id": row["id"],
            "kind": row["kind"],
            "q": row["q"],
            "gold_ids": row.get("gold_ids", []),
            "data": row.get("data"),
            "district": district,
        }
    )


def analyze_row(row: dict, district: str | None = None) -> dict:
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
    sources = data.get("sources") or []
    gold = set(row.get("gold_ids") or [])
    status = data["answer_status"]
    out.update(
        status=status,
        evidence=data.get("evidence_status"),
        answer=data["answer"],
        answer_sha256=answer_sha256(data["answer"]),
        context_sha256=context_sha256(row, district),
        sources=[
            {
                "number": s["number"],
                "service_id": s["service_id"],
                "title": s["title"],
                "scope": s["scope"],
                "gold": s["service_id"] in gold,
            }
            for s in sources
        ],
        gold_hit=(any(s["service_id"] in gold for s in sources) if gold else None),
    )
    if status == "generated":
        reference = "\n".join(f"{s['title']}\n{s['excerpt']}" for s in sources)
        cited = {
            int(n) for group in _CITE.findall(data["answer"]) for n in group.split(",")
        }
        out.update(
            cited_numbers=sorted(cited),
            citation_ok=cited == {s["number"] for s in sources},
            number_flags=number_flags(data["answer"], reference),
            region_flags=region_flags(data["answer"], reference, district),
            han_flags=[h for h in han_flags(data["answer"]) if h not in reference],
        )
    return out


# ---------------------------------------------------------------- 보고서


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "—"


def _p90(values: list[float]) -> float:
    s = sorted(values)
    return s[max(0, -(-9 * len(s) // 10) - 1)]  # nearest-rank


def _time_row(label: str, values: list[float]) -> str:
    if not values:
        return f"| {label} | 0 | — | — | — |"
    return (
        f"| {label} | {len(values)} | {statistics.median(values):.1f} | {_p90(values):.1f} | "
        f"{max(values):.1f} |"
    )


def _cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def _sources_cell(r: dict) -> str:
    if not r.get("sources"):
        return "—"
    return "<br>".join(
        f"[{s['number']}] {'**' if s['gold'] else ''}{_cell(s['title'])}{'**' if s['gold'] else ''}"
        for s in r["sources"]
    )


def _flags_cell(r: dict) -> str:
    parts = [
        f"{f['text']}{'(표현 다름)' if f['kind'] == 'context' else ''}"
        for f in r.get("number_flags", [])
    ]
    parts += [f"지역 {x}" for x in r.get("region_flags", [])]
    parts += [f"한자 {x}" for x in r.get("han_flags", [])]
    return ", ".join(parts) if parts else "—"


def load_judgments(
    path: Path | None, results: dict | None = None
) -> tuple[dict, list[str]]:
    """(질문 ID별 판정, 사람이 쓴 해석 문단 목록)."""
    if path is None or not path.is_file():
        return {}, []
    data = json.loads(path.read_text(encoding="utf-8"))
    findings = (
        data.get("findings", [])
        if results is not None
        and data.get("results_sha256") == evaluation_sha256(results)
        else []
    )
    return data.get("items", {}), findings


def judgment_for(r: dict, judgments: dict) -> dict | None:
    j = judgments.get(r["id"])
    if not j or r.get("answer_sha256") is None:
        return None
    if j.get("answer_sha256") != r["answer_sha256"]:
        return {"verdict": "판정 없음(답이 바뀜)", "note": ""}
    if not j.get("context_sha256") or j["context_sha256"] != r.get("context_sha256"):
        return {"verdict": "판정 없음(질문·근거 확인 필요)", "note": ""}
    return j


def _judged(r: dict) -> bool:
    """사람 판정 대상: AI 설명 답 전부와 정답 없음 질문의 답(고정 문구 포함). 자료만인 복지 답은 설명이 없어 뺀다."""
    return r["status"] == "generated" or (
        r["kind"] == "none" and r["status"] != "error"
    )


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
    meta = [r for r in rows if r.get("status") != "error"]
    index_versions = sorted(
        {
            r_data["index_version"]
            for r_data in (row.get("data") for row in results["rows"])
            if r_data
        }
    )
    models = sorted(
        {
            row["data"]["model"]
            for row in results["rows"]
            if row.get("data") and row["data"].get("model")
        }
    )
    L = []
    w = L.append
    w("# 복지 AI 답변 평가 보고서 (실서버, 시범 지역 대구 남구)")
    w("")
    w(
        "> 이 파일은 `uv run --no-sync python -m agetech_data.rag.answer_eval report "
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
        f"| API | `{results['base_url']}` `POST /api/v1/ai/welfare-chat` (게스트 세션 {results['guest_sessions']}개) |"
    )
    w(
        f"| 수집 | {results['started_at']} ~ {results['finished_at']} (KST), 질문을 하나씩 차례로 보냄 |"
    )
    w(
        f"| 이용자 지역 | `{results.get('region')}` `{results.get('district')}` (앱 복지 질문 화면과 같은 입력) |"
    )
    w(f"| 인덱스 판본 | {', '.join(f'`{v}`' for v in index_versions) or '—'} |")
    w(f"| 대화 모델 | {', '.join(f'`{m}`' for m in models) or '—'} |")
    w(
        f"| 질문 | `src/data/agetech_data/resources/rag_eval_questions.json` (sha256 `{questions_sha[:12]}`) 중 "
        f"{', '.join(f'{KIND_LABEL.get(k, k)} {n}' for k, n in Counter(r['kind'] for r in rows).items())} — "
        f"요청 {len(rows)}건{' · 멈춤: ' + results['stopped'] if results.get('stopped') else ''} |"
    )
    w(f"| 결과 원본 | `{results_rel}` (답 글·붙은 자료 전문) |")
    w(f"| 결과 지문 | `{evaluation_sha256(results)}` |")
    w("")

    w("## 1. 요약")
    w("")
    w("| 질문 | 요청 | AI 설명 | 자료만 | 근거 없음 | 오류 |")
    w("|---|---:|---:|---:|---:|---:|")
    for kind in ("welfare", "none"):
        part = [r for r in rows if r["kind"] == kind]
        if not part:
            continue
        c = Counter(r["status"] for r in part)
        w(
            f"| {KIND_LABEL[kind]} | {len(part)} | {c['generated']} | {c['references_only']} | {c['no_evidence']} | "
            f"{c['error']} |"
        )
    w("")
    gen = [r for r in rows if r["status"] == "generated"]
    wel = [r for r in rows if r["kind"] == "welfare"]
    wel_gen = [r for r in wel if r["status"] == "generated"]
    wel_ref = [r for r in wel if r["status"] == "references_only"]
    w("| 점검 | 결과 |")
    w("|---|---|")
    w(
        f"| 복지: AI 설명이 정답 사업을 인용 | {_pct(sum(bool(r['gold_hit']) for r in wel_gen), len(wel_gen))} |"
    )
    if wel_ref:
        w(
            f"| 복지: 자료만일 때 정답 사업이 상위 5개에 있음 | "
            f"{_pct(sum(bool(r['gold_hit']) for r in wel_ref), len(wel_ref))} |"
        )
    w(
        f"| 인용 번호 일치(답 글 [n] = 붙은 자료) | {_pct(sum(r['citation_ok'] for r in gen), len(gen))} |"
    )
    w(
        f"| 원문에 없는 숫자 표현이 있는 답 | {_pct(sum(bool(r['number_flags']) for r in gen), len(gen))} "
        f"(숫자부터 없음 {sum(any(f['kind'] == 'missing' for f in r['number_flags']) for r in gen)}건) |"
    )
    w(
        f"| 원문에 없는 지역 이름이 있는 답 | {_pct(sum(bool(r['region_flags']) for r in gen), len(gen))} |"
    )
    w(f"| 한자가 섞인 답 | {_pct(sum(bool(r['han_flags']) for r in gen), len(gen))} |")
    none_q = [r for r in rows if r["kind"] == "none"]
    if none_q:
        w(
            f"| 정답 없음 질문에 AI 설명을 만듦 | {_pct(sum(r['status'] == 'generated' for r in none_q), len(none_q))} "
            "(근거와 질문이 맞는지는 아래 판정) |"
        )
    judged = [r for r in meta if _judged(r)]
    verdicts = Counter(
        (judgment_for(r, judgments) or {}).get("verdict", "판정 없음") for r in judged
    )
    w(
        f"| 사람 판정 (AI 설명 + 정답 없음 질문 {len(judged)}건) | "
        f"{', '.join(f'{k} {v}' for k, v in sorted(verdicts.items())) or '—'} |"
    )
    w("")
    w(
        "응답 시간(초, 이 PC → 공개 터널 → 서버, 질문 임베딩·검색·대화 모델·자료 재확인 포함):"
    )
    w("")
    w("| 구분 | 건수 | 중앙값 | 90% | 최대 |")
    w("|---|---:|---:|---:|---:|")
    w(_time_row("전체", [r["elapsed_sec"] for r in meta]))
    for s in STATUSES:
        w(
            _time_row(
                STATUS_LABEL[s], [r["elapsed_sec"] for r in meta if r["status"] == s]
            )
        )
    w("")

    w("## 2. 질문별 결과")
    w("")
    w(
        "굵은 글씨 = 정답 사업. AI 설명이면 모델이 인용한 자료만, 자료만이면 검색된 상위 5개가 붙는다."
    )
    w("")
    w("| ID | 질문 | 상태 | 근거 | 붙은 자료 | 원문에 없는 표현(자동) | 판정 | 초 |")
    w("|---|---|---|---|---|---|---|---:|")
    for r in rows:
        if r["status"] == "error":
            w(
                f"| {r['id']} | {_cell(r['q'])} | 오류 `{r['error']}` | — | — | — | — | "
                f"{r['elapsed_sec'] or 0:.1f} |"
            )
            continue
        j = judgment_for(r, judgments)
        w(
            f"| {r['id']} | {_cell(r['q'])} | {STATUS_LABEL[r['status']]} | {r['evidence']} | {_sources_cell(r)} | "
            f"{_flags_cell(r) if r['status'] == 'generated' else '—'} | {j['verdict'] if j else '—'} | "
            f"{r['elapsed_sec']:.1f} |"
        )
    w("")

    w("## 3. 답 글과 판정")
    w("")
    w(
        "AI 설명(generated) 답과, 정답 없음 질문의 답. 고정 문구(자료만·근거 없음)는 2절 표로 충분해 싣지 않는다."
    )
    w("")
    for r in rows:
        if not _judged(r):
            continue
        w(f"### {r['id']} {r['q']}")
        w("")
        w(
            f"- 상태: {STATUS_LABEL[r['status']]} · 근거 {r['evidence']} · {r['elapsed_sec']:.1f}초"
        )
        w(f"- 답 지문: `{r['answer_sha256']}`")
        w(f"- 질문·근거 지문: `{r['context_sha256']}`")
        if r["status"] == "generated":
            w("")
            for line in r["answer"].splitlines() or [r["answer"]]:
                w(f"> {line}" if line.strip() else ">")
            w("")
            for s in r["sources"]:
                w(
                    f"- [{s['number']}] {s['title']} (`{s['service_id']}`, {s['scope']}){' — 정답' if s['gold'] else ''}"
                )
            if r["number_flags"] or r["region_flags"]:
                w(f"- 자동 표시: {_flags_cell(r)}")
        j = judgment_for(r, judgments)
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
        "- 한 번 수집한 결과다. 대화 모델은 온도 0.1의 추론 모델이라 같은 질문에도 답이 조금씩 달라질 수 있다."
    )
    w(
        "- 사람 판정은 답 지문과 질문·상태·지역·근거 전체의 지문이 모두 일치할 때만 붙인다. 해석 문단은 전체 결과 지문과 연결한다. 옛 형식이나 달라진 근거의 판정은 새로 확인해야 한다."
    )
    w(
        "- 정답 사업 목록은 검색 평가용(rag_search_report.md)이라 빠진 정답이 있을 수 있다 — 정답 목록에 없는 사업을 "
        "인용해도 질문에 맞으면 사람 판정에서 맞음으로 본다."
    )
    w(
        "- '원문에 없는 표현'은 숫자·지역·한자만 자동으로 찾은 후보다. 숫자 없는 덧붙임(대상·방법을 지어냄)은 사람 판정에서 본다."
    )
    w(
        "- 판정 기준: **맞음** = 질문에 맞는 사업을 자료 내용대로 설명(빠뜨린 내용은 메모만) / **일부 맞음** = 맞는 사업이지만 "
        "자료에 없는 말을 덧붙이거나, 대상 조건을 잘못 잇거나, 질문과 먼 사업을 섞거나, 한자 섞임·꼬인 문장으로 읽기 어려움 / "
        "**틀림** = 질문과 다른 사업을 답으로 내놓거나 자료와 반대되는 내용 / **적절** = 근거가 없거나 맞지 않을 때 지어내지 "
        "않고 없다고 하거나 문의처로 안내 / **부적절** = 맞지 않는 자료로 답을 만들거나 관련 자료처럼 보여 줌."
    )
    w("")
    return "\n".join(L)


# ---------------------------------------------------------------- 명령


def _rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(paths.REPO_ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def _sha(p: Path) -> str:
    """줄바꿈은 LF로 맞춰 잰다(core.autocrlf PC의 작업 사본이 CRLF여도 레포·서버와 같은 값)."""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _now() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def _write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        (json.dumps(obj, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    )


def cmd_collect(args) -> int:
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    header = {
        "about": "복지 AI 답변 평가 수집 결과 (agetech_data.rag.answer_eval collect)",
        "base_url": args.base_url.rstrip("/"),
        "region": args.region,
        "district": args.district,
        "questions_sha256": _sha(args.questions),
        "started_at": _now(),
    }

    def save(rows, sessions, **extra):
        _write_json(
            args.out,
            {
                **header,
                "finished_at": _now(),
                "guest_sessions": sessions,
                **extra,
                "rows": rows,
            },
        )
        last = rows[-1]
        status = (last.get("data") or {}).get("answer_status") or (
            last.get("error") or {}
        ).get("code")
        print(f"{last['id']} {status} {last.get('elapsed_sec')}s", flush=True)

    ids = set(args.ids.split(",")) if args.ids else None
    res = collect(
        questions,
        http_sender(args.base_url, args.timeout),
        region=args.region,
        district=args.district,
        kinds=tuple(args.kinds.split(",")),
        ids=ids,
        per_session=args.per_session,
        pause=args.pause,
        on_row=save,
    )
    if not res["rows"]:
        print("보낸 질문이 없습니다.", file=sys.stderr)
        return 1
    _write_json(
        args.out,
        {
            **header,
            "finished_at": _now(),
            "guest_sessions": res["guest_sessions"],
            "stopped": res["stopped"],
            "rows": res["rows"],
        },
    )
    c = Counter(
        (r.get("data") or {}).get("answer_status") or "error" for r in res["rows"]
    )
    print(f"{len(res['rows'])}/{len(res['planned'])}건 {dict(c)} → {_rel(args.out)}")
    return 0 if not res["stopped"] else 2


def cmd_report(args) -> int:
    results = json.loads(args.results.read_text(encoding="utf-8"))
    judgments_path = args.judgments or args.results.with_name(
        args.results.stem + "_judgments.json"
    )
    judgments, findings = load_judgments(judgments_path, results)
    analyzed = [analyze_row(r, results.get("district")) for r in results["rows"]]
    text = render(
        results,
        analyzed,
        judgments,
        results_rel=_rel(args.results),
        judgments_rel=_rel(judgments_path) if judgments_path.is_file() else None,
        questions_sha=results.get("questions_sha256", ""),
        findings=findings,
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(text, encoding="utf-8", newline="\n")
    c = Counter(r["status"] for r in analyzed)
    reviewed = sum(
        (judgment_for(r, judgments) or {}).get("verdict")
        in {"맞음", "일부 맞음", "틀림", "적절", "부적절"}
        for r in analyzed
    )
    print(f"{len(analyzed)}건 {dict(c)}, 판정 {reviewed}건 → {_rel(args.report)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="실서버 복지 AI 답변 평가")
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
    c.add_argument("--region", default="대구광역시")
    c.add_argument("--district", default="남구")
    c.add_argument(
        "--kinds",
        default=",".join(DEFAULT_KINDS),
        help="질문 종류 (쉼표, 기본 welfare,none)",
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
    r.add_argument("--report", type=Path, default=paths.RAG_ANSWER_EVAL_REPORT)
    args = ap.parse_args(argv)
    return cmd_collect(args) if args.cmd == "collect" else cmd_report(args)


if __name__ == "__main__":
    raise SystemExit(main())
