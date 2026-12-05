"""평가 보고서 그림(SVG) — 커밋된 평가 결과·생성 보고서와 서버 레시피 덤프로 그린다. 외부 그림 라이브러리 없음.

    uv run --no-sync python -m agetech_data.eval_charts \\
        --server-json data/processed/server_recipes_20261203.json      # 서버 GET /api/v1/recipes 전체 덤프

출력: docs/평가/img/*.svg (같은 입력이면 같은 출력). 색은 검증한 팔레트(파랑·주황·청록 / 파랑 단계 / 상태색)만 쓰고,
값은 막대 옆 글자와 보고서 표로도 읽을 수 있게 한다(색만으로 구분하지 않음).
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Sequence
from html import escape
from pathlib import Path

from agetech_data import paths

OUT_DIR = paths.REPO_ROOT / "docs" / "평가" / "img"
FONT = "'Malgun Gothic','Apple SD Gothic Neo','Noto Sans KR',sans-serif"
TEXT, MUTED, GRID, SURFACE = "#191919", "#666666", "#e3e3e3", "#ffffff"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
RAMP = ("#84b9f3", "#257de0", "#0f4a96")  # 순서형 파랑(Hit@1·3·5)
GOOD, WARN, CRIT = "#0aac23", "#fbb315", "#dc3c3d"  # 상태색 — 늘 글자 표시와 함께
W = 760


# ---------------------------------------------------------------- SVG 조각


class Svg:
    def __init__(self, height: int, title: str, subtitle: str = ""):
        self.h, self.parts = height, []
        self.text(24, 30, title, size=16, weight=700)
        if subtitle:
            self.text(24, 50, subtitle, size=12, fill=MUTED)

    def text(self, x, y, s, *, size=12, fill=TEXT, anchor="start", weight=400):
        self.parts.append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{escape(str(s))}</text>'
        )

    def line(self, x1, y1, x2, y2, *, stroke=GRID, width=1, dash=""):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" '
            f'stroke-width="{width}"{d}/>'
        )

    def path(self, d, fill):
        self.parts.append(f'<path d="{d}" fill="{fill}"/>')

    def circle(self, x, y, r, fill, opacity=1.0):
        self.parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}" fill-opacity="{opacity}"/>'
        )

    def swatch(self, x, y, color, label):
        self.parts.append(
            f'<rect x="{x}" y="{y - 9}" width="10" height="10" rx="2" fill="{color}"/>'
        )
        self.text(x + 15, y, label, size=12)
        return x + 15 + 12 * len(label) + 18

    def save(self, name: str) -> Path:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        body = "\n".join(self.parts)
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{self.h}" viewBox="0 0 {W} {self.h}" '
            f'font-family="{FONT}">\n<rect width="{W}" height="{self.h}" fill="{SURFACE}"/>\n{body}\n</svg>\n'
        )
        p = OUT_DIR / name
        p.write_bytes(svg.encode("utf-8"))
        return p


def vbar(x, y_top, w, y_base, r=4):
    """세로 막대 — 위(데이터 끝)만 둥글게, 바닥은 각지게."""
    h = y_base - y_top
    if h <= 0:
        return ""
    r = min(r, h / 2, w / 2)
    return (
        f"M{x:.1f},{y_base:.1f} L{x:.1f},{y_top + r:.1f} Q{x:.1f},{y_top:.1f} {x + r:.1f},{y_top:.1f} "
        f"L{x + w - r:.1f},{y_top:.1f} Q{x + w:.1f},{y_top:.1f} {x + w:.1f},{y_top + r:.1f} L{x + w:.1f},{y_base:.1f} Z"
    )


def hbar(x0, y, x1, h, *, round_end=True, r=4):
    """가로 막대 조각 — 오른쪽(데이터 끝)만 둥글게(round_end일 때)."""
    w = x1 - x0
    if w <= 0:
        return ""
    if not round_end:
        return f"M{x0:.1f},{y:.1f} H{x1:.1f} V{y + h:.1f} H{x0:.1f} Z"
    r = min(r, w / 2, h / 2)
    return (
        f"M{x0:.1f},{y:.1f} L{x1 - r:.1f},{y:.1f} Q{x1:.1f},{y:.1f} {x1:.1f},{y + r:.1f} "
        f"L{x1:.1f},{y + h - r:.1f} Q{x1:.1f},{y + h:.1f} {x1 - r:.1f},{y + h:.1f} L{x0:.1f},{y + h:.1f} Z"
    )


def _ink(fill: str) -> str:
    """막대 위 글자색 — 바탕이 밝으면 본문 검정, 어두우면 흰색(대비 4.5:1 쪽)."""

    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(fill[i : i + 2], 16) for i in (1, 3, 5))
    lum = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    return (
        "#ffffff" if (1.05 / (lum + 0.05)) >= ((lum + 0.05) / (0.0098 + 0.05)) else TEXT
    )


def stacked_row(svg, x0, y, width, h, parts, total):
    """parts = [(값, 색, 막대 안 글자)] — 조각 사이 2px 간격, 마지막 조각만 둥근 끝."""
    shown = [(v, c, t) for v, c, t in parts if v > 0]
    x = x0
    for i, (v, color, label) in enumerate(shown):
        seg = width * v / total
        last = i == len(shown) - 1
        x1 = x + seg - (0 if last else 2)
        svg.path(hbar(x, y, x1, h, round_end=last), color)
        if label and x1 - x >= 12 * len(label) * 0.62 + 10:
            svg.text(
                (x + x1) / 2,
                y + h / 2 + 4,
                label,
                size=12,
                fill=_ink(color),
                anchor="middle",
                weight=700,
            )
        x += seg


# ---------------------------------------------------------------- 그림 1: RAG 검색


def chart_rag_hit(report_md: Path) -> Path:
    rows = {}
    for line in report_md.read_text(encoding="utf-8").splitlines():
        m = re.match(
            r"\| 주제 묶음 \| (\S+(?: 식재료)?) \| (\d+) \| (\d+)% \| (\d+)% \| (\d+)% \| ([\d.]+) \|",
            line,
        )
        if m:
            rows[m.group(1)] = (int(m.group(2)), *(int(m.group(i)) for i in (3, 4, 5)))
    order = [("복지", "복지"), ("레시피", "레시피"), ("제철 식재료", "제철 식재료")]
    svg = Svg(
        330,
        "RAG 검색 — 정답이 상위 k개 안에 든 질문 비율",
        "주제 묶음 검색(서버 방식), 서버와 같은 인덱스 20261129T165412Z · 기획서 목표: Hit@5 80% 이상",
    )
    left, top, bottom, right = 70, 96, 290, W - 30
    x = left
    for color, label in zip(RAMP, ("Hit@1", "Hit@3", "Hit@5"), strict=True):
        x = svg.swatch(x, 76, color, label)
    for pct in (0, 25, 50, 75, 100):
        y = bottom - (bottom - top) * pct / 100
        svg.line(left, y, right, y)
        svg.text(left - 8, y + 4, f"{pct}%", size=11, fill=MUTED, anchor="end")
    y80 = bottom - (bottom - top) * 0.8
    svg.line(left, y80, right, y80, stroke=MUTED, width=1.5, dash="6 4")
    svg.text(right, y80 - 6, "목표 80%", size=11, fill=MUTED, anchor="end")
    group_w = (right - left) / len(order)
    bw = 24
    for gi, (key, label) in enumerate(order):
        n, *hits = rows[key]
        cx = left + group_w * gi + group_w / 2
        start = cx - (3 * bw + 2 * 6) / 2
        for bi, v in enumerate(hits):
            bx = start + bi * (bw + 6)
            yt = bottom - (bottom - top) * v / 100
            svg.path(vbar(bx, yt, bw, bottom), RAMP[bi])
            svg.text(bx + bw / 2, yt - 6, f"{v}", size=11, anchor="middle")
        svg.text(cx, bottom + 20, f"{label} ({n}문항)", size=12, anchor="middle")
    return svg.save("rag_hit.svg")


# ---------------------------------------------------------------- 그림 2: 복지 AI 답변


def _statuses(path: Path) -> dict:
    res = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for kind in ("welfare", "none"):
        rows = [r for r in res["rows"] if r["kind"] == kind]
        out[kind] = Counter(
            (r.get("data") or {}).get("answer_status", "error") for r in rows
        )
    return out


def _verdicts(path: Path) -> Counter:
    items = json.loads(path.read_text(encoding="utf-8"))["items"]
    return Counter(v["verdict"] for k, v in items.items() if k.startswith("W"))


def chart_answer_eval(samples: Path) -> Path:
    before = _statuses(samples / "rag_answer_eval_20261202.json")
    after = _statuses(samples / "rag_answer_eval_20261203.json")
    vb = _verdicts(samples / "rag_answer_eval_20261202_judgments.json")
    va = _verdicts(samples / "rag_answer_eval_20261203_judgments.json")
    svg = Svg(
        420,
        "복지 AI 답변 — 원인을 고친 #91 배포 전(12/02)과 뒤(12/03)",
        "실서버 공개 API, 대구 남구 이용자, 같은 24문항",
    )
    x = 24
    for color, label in ((BLUE, "AI 설명"), (ORANGE, "자료만"), (AQUA, "근거 없음")):
        x = svg.swatch(x, 78, color, label)
    left, width, h = 190, W - 190 - 60, 22
    rows = [
        ("복지 18문항 · 12/02", before["welfare"], 18),
        ("복지 18문항 · 12/03", after["welfare"], 18),
        ("정답 없음 6문항 · 12/02", before["none"], 6),
        ("정답 없음 6문항 · 12/03", after["none"], 6),
    ]
    y = 96
    for label, c, total in rows:
        svg.text(left - 10, y + h / 2 + 4, label, size=12, anchor="end")
        parts = [
            (c["generated"], BLUE, str(c["generated"])),
            (c["references_only"], ORANGE, str(c["references_only"])),
            (c["no_evidence"], AQUA, str(c["no_evidence"])),
        ]
        stacked_row(svg, left, y, width, h, parts, total)
        y += h + 14 + (10 if "12/03" in label else 0)
    y += 18
    svg.text(24, y, "AI 설명 답의 사람 판정(자료 원문과 대조)", size=13, weight=700)
    y += 24
    x = 24
    for color, label in ((GOOD, "맞음"), (WARN, "일부 맞음"), (CRIT, "틀림")):
        x = svg.swatch(x, y, color, label)
    y += 14
    for label, v in (("12/02 · AI 설명 10건", vb), ("12/03 · AI 설명 16건", va)):
        total = sum(v.values())
        svg.text(left - 10, y + h / 2 + 4, label, size=12, anchor="end")
        stacked_row(
            svg,
            left,
            y,
            width * total / 18,
            h,
            [
                (v["맞음"], GOOD, str(v["맞음"])),
                (v["일부 맞음"], WARN, str(v["일부 맞음"])),
                (v["틀림"], CRIT, str(v["틀림"])),
            ],
            total,
        )
        svg.text(
            left + width * total / 18 + 8,
            y + h / 2 + 4,
            f"틀림 {v['틀림']}",
            size=11,
            fill=MUTED,
        )
        y += h + 12
    return svg.save("answer_eval.svg")


# ---------------------------------------------------------------- 그림 3: 영양 구성


def _rank(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs, ys) -> float:
    rx, ry = _rank(xs), _rank(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    vx = sum((a - mx) ** 2 for a in rx) ** 0.5
    vy = sum((b - my) ** 2 for b in ry) ** 0.5
    return cov / (vx * vy)


def chart_nutrition(server_json: Path) -> Path:
    items = json.loads(server_json.read_text(encoding="utf-8"))["items"]
    pts = []
    for r in items:
        n, cn = r.get("nutrition") or {}, r.get("computed_nutrition") or {}
        codes = {i["code"] for i in (r.get("quality") or {}).get("issues", [])}
        dens = cn.get("density") or {}
        if (
            "nutrition_energy_mismatch" in codes
            or not n.get("energy_kcal")
            or n.get("carbohydrate_g") is None
        ):
            continue
        if dens.get("carbohydrate_energy_pct") is None:
            continue
        src = n["carbohydrate_g"] * 4 / n["energy_kcal"] * 100
        pts.append((min(src, 100.0), dens["carbohydrate_energy_pct"]))
    rho = spearman([p[0] for p in pts], [p[1] for p in pts])
    svg = Svg(
        560,
        "탄수화물이 열량에서 차지하는 비율 — 재료 계산과 원천 표기",
        f"게시 레시피 중 원천 영양값 이상 의심을 뺀 {len(pts):,}건, 점 하나 = 레시피 하나 · 순위상관 {rho:.2f}",
    )
    left, top, size = 90, 80, 420
    bottom, right = top + size, left + size
    for v in (0, 25, 50, 75, 100):
        x = left + size * v / 100
        y = bottom - size * v / 100
        svg.line(x, top, x, bottom)
        svg.line(left, y, right, y)
        svg.text(x, bottom + 18, f"{v}%", size=11, fill=MUTED, anchor="middle")
        svg.text(left - 8, y + 4, f"{v}%", size=11, fill=MUTED, anchor="end")
    svg.line(left, bottom, right, top, stroke=MUTED, width=1.5, dash="6 4")
    svg.text(right + 6, top + 4, "같은 값", size=11, fill=MUTED)
    for sx, cy in pts:
        svg.circle(
            left + size * sx / 100, bottom - size * min(cy, 100) / 100, 2.4, BLUE, 0.4
        )
    svg.text(
        (left + right) / 2,
        bottom + 40,
        "원천 표기로 계산한 비율(탄수화물 × 4 ÷ 열량)",
        size=12,
        anchor="middle",
    )
    svg.parts.append(
        f'<text x="{left - 52}" y="{(top + bottom) / 2}" font-size="12" fill="{TEXT}" text-anchor="middle" '
        f'transform="rotate(-90 {left - 52} {(top + bottom) / 2})">재료로 계산한 비율</text>'
    )
    note_x = right + 24
    for i, line in enumerate(
        (
            "대각선 가까이 모일수록",
            "계산과 원천의 구성이 같다.",
            "",
            "분량(몇 인분)과 상관없는",
            "비율이라 1인분 기준이 없는",
            "원천과도 비교할 수 있다.",
        )
    ):
        svg.text(note_x, top + 44 + i * 18, line, size=12, fill=MUTED)
    return svg.save("nutrition_carb.svg")


# ---------------------------------------------------------------- 그림 4·5: 추천


def _recommendation_spread(results_path: Path) -> dict:
    """추천 결과 하나 → 날짜·규칙·추천 수·레시피별 횟수(많은 순)."""
    res = json.loads(results_path.read_text(encoding="utf-8"))
    items = [i for r in res["runs"] for i in r.get("items", [])]
    versions = sorted(
        {r["rules_version"] for r in res["runs"] if r.get("rules_version")}
    )
    _, month, day = res["started_at"][:10].split("-")
    return {
        "res": res,
        "label": f"{int(month)}/{day} · {', '.join(versions) or '규칙 미상'}",
        "items": len(items),
        "counts": Counter(i["name"] for i in items).most_common(),
    }


def chart_recommendation(
    results_path: Path, before_paths: Sequence[Path] = ()
) -> tuple[Path, Path]:
    """추천이 몇 개 레시피에 몰렸나 — before_paths(옛 것부터)가 있으면 같은 시나리오를 규칙 판본별로 위아래로."""
    after = _recommendation_spread(results_path)
    spreads = [*(_recommendation_spread(p) for p in before_paths), after]
    res = after["res"]
    title = f"식단 추천 {after['items']}개가 몇 개 레시피에 몰렸나" + (
        " — 추천 규칙이 바뀔 때마다 같은 요청으로" if before_paths else ""
    )
    scenarios = len(
        {r["scenario"] for r in res["runs"] if r["scenario"].startswith("S")}
    )
    pools = {s["label"].split(" ")[0]: s["res"]["pool"]["recipes"] for s in spreads}
    pool_text = (
        f"{res['pool']['recipes']:,}개"
        if len(set(pools.values())) == 1
        else " · ".join(f"{day} {n:,}개" for day, n in pools.items())
    )
    svg = Svg(
        96 + len(spreads) * 36 + 58,
        title,
        f"같은 요청 {len(res['runs'])}번(이용자 조건 시나리오 {scenarios}개 × 끼니 4 + 같은 끼니 이어 요청) · "
        f"게시 레시피 {pool_text}",
    )
    shades = (RAMP[2], RAMP[1], RAMP[0])
    x = 24
    for color, label in zip(shades, ("가장 많이 나온 5개", "6~10위", "나머지 레시피")):
        x = svg.swatch(x, 78, color, label)
    left, width, h = 190, W - 190 - 140, 22
    y = 96
    for s in spreads:
        c = [n for _, n in s["counts"]]
        parts = [
            (sum(c[:5]), shades[0]),
            (sum(c[5:10]), shades[1]),
            (sum(c[10:]), shades[2]),
        ]
        svg.text(left - 10, y + h / 2 + 4, s["label"], size=12, anchor="end")
        stacked_row(
            svg, left, y, width, h, [(v, col, str(v)) for v, col in parts], s["items"]
        )
        svg.text(
            left + width + 10,
            y + h / 2 + 4,
            f"서로 다른 {len(s['counts'])}개",
            size=12,
            weight=700,
        )
        y += h + 14
    top = " · ".join(
        f"{s['label'].split(' ')[0]} {s['counts'][0][0]} {s['counts'][0][1]}회"
        for s in spreads
    )
    svg.text(24, y + 14, f"가장 많이 나온 레시피 — {top}", size=11, fill=MUTED)
    svg.text(
        24,
        y + 32,
        "막대 안 숫자는 추천 횟수(합 = 추천 수). 오른쪽은 추천에 한 번이라도 나온 레시피 수.",
        size=11,
        fill=MUTED,
    )
    p1 = svg.save("rec_concentration.svg")

    gaps = res.get("exclusion_gaps") or []
    svg = Svg(
        100 + len(gaps) * 34 + 44,
        "재료 제외를 글자로만 거르면 빠져나가는 레시피",
        "프로필 '제외 재료'에 낱말을 적었을 때 — 같은 식품이 든 게시 레시피(알레르기 판정 기준) 중",
    )
    x = 24
    for color, label in ((BLUE, "걸러짐"), (ORANGE, "글자가 달라 안 걸러짐")):
        x = svg.swatch(x, 74, color, label)
    left, width, h = 170, W - 170 - 120, 22
    vmax = max(g["detected"] for g in gaps)
    y = 90
    for g in gaps:
        svg.text(left - 10, y + h / 2 + 4, f"'{g['word']}' 제외", size=12, anchor="end")
        w = width * g["detected"] / vmax
        caught = g["detected"] - g["slipped"]
        stacked_row(
            svg,
            left,
            y,
            w,
            h,
            [(caught, BLUE, str(caught)), (g["slipped"], ORANGE, str(g["slipped"]))],
            g["detected"],
        )
        svg.text(
            left + w + 8,
            y + h / 2 + 4,
            f"{g['slipped'] / g['detected']:.0%} 빠짐",
            size=11,
            fill=MUTED,
        )
        y += h + 12
    svg.text(
        24,
        y + 14,
        "식단 추천 규칙 meal-rules-6(12/04 배포)부터 이 낱말들은 알레르기 판정으로도 걸러, 지금 추천에서는 빠지지 않는다.",
        size=11,
        fill=MUTED,
    )
    p2 = svg.save("exclusion_gap.svg")
    return p1, p2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="평가 보고서 그림(SVG)")
    ap.add_argument(
        "--server-json",
        type=Path,
        required=True,
        help="서버 GET /api/v1/recipes 전체 덤프",
    )
    ap.add_argument(
        "--recommendation",
        type=Path,
        default=paths.REPORTS_DIR / "samples" / "recommendation_eval_20261206.json",
    )
    ap.add_argument(
        "--recommendation-before",
        type=Path,
        nargs="*",
        default=[
            paths.REPORTS_DIR / "samples" / f"recommendation_eval_{day}.json"
            for day in ("20261203", "20261204")
        ],
        help="비교할 앞 추천 결과들(옛 것부터, 규칙 변경 전). 없는 파일은 빼고 그림",
    )
    args = ap.parse_args(argv)
    samples = paths.REPORTS_DIR / "samples"
    before = [p for p in args.recommendation_before if p.is_file()]
    made = [
        chart_rag_hit(paths.RAG_SEARCH_REPORT),
        chart_answer_eval(samples),
        chart_nutrition(args.server_json),
        *chart_recommendation(args.recommendation, before),
    ]
    for p in made:
        print(p.relative_to(paths.REPO_ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
