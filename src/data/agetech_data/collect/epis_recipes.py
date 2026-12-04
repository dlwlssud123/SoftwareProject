"""Collect all three EPIS tables; publish no partially authorized recipe dataset."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from agetech_data.net import CollectError, Fatal, Fetcher, fetch_with_retry, http_fetch
from agetech_data.settings import load_secret
from agetech_data.textutil import sha256_json

SERVICE = "EPIS_RECIPE"
PROVIDER = "농림수산식품교육문화정보원"
TABLES = {
    "basic": "Grid_20150827000000000226_1",
    "ingredients": "Grid_20150827000000000227_1",
    "steps": "Grid_20150827000000000228_1",
}
DOCUMENTATION = "https://www.data.go.kr/data/15057205/openapi.do"
URL = "http://211.237.50.150:7080/openapi/{key}/json/{service}/{start}/{end}"


def numeric_id(value) -> str:
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,16}", text) or int(text) < 1:
        raise ValueError("EPIS: positive numeric source ID required")
    return str(int(text))


def _page(service, status, text):
    if status != 200:
        raise Fatal(f"HTTP {status}")
    data = json.loads(text)
    block = data.get(service, data) if isinstance(data, dict) else {}
    if not isinstance(block, dict):
        raise Fatal("응답 구조 오류")
    result = block.get("result", {})
    code = result.get("code") if isinstance(result, dict) else None
    if code != "INFO-000":
        safe_code = (
            code
            if isinstance(code, str) and re.fullmatch(r"(?:INFO|ERROR)-[0-9]{3}", code)
            else "unknown"
        )
        raise Fatal(f"결과 코드 {safe_code}")
    total = block.get("totalCnt")
    if not re.fullmatch(r"[0-9]{1,6}", str(total)) or not 0 < int(total) <= 100000:
        raise Fatal("전체 건수 오류")
    rows = block.get("row")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise Fatal("행 구조 오류")
    return rows, int(total)


def _table(name, key, *, fetch, sleep, secrets, page_size):
    service, rows, total = TABLES[name], [], None
    start = 1
    while total is None or start <= total:
        url = URL.format(
            key=quote(key, safe=""),
            service=service,
            start=start,
            end=start + page_size - 1,
        )
        found, reported = fetch_with_retry(
            url,
            lambda status, text: _page(service, status, text),
            what=f"농정원 {name}",
            secrets=secrets,
            fetch=fetch,
            sleep=sleep,
        )
        if total is not None and total != reported:
            raise CollectError(f"농정원 {name}: 수집 중 전체 건수가 바뀌었습니다.")
        total = reported
        expected = min(page_size, total - start + 1)
        if len(found) != expected:
            raise CollectError(
                f"농정원 {name}: 일부 행만 받은 수집본은 게시하지 않습니다."
            )
        try:
            ordered = all(
                numeric_id(row.get("ROW_NUM")) == str(start + offset)
                for offset, row in enumerate(found)
            )
        except ValueError:
            ordered = False
        if not ordered:
            raise CollectError(f"농정원 {name}: 페이지 순번이 일치하지 않습니다.")
        rows.extend(found)
        start += page_size
    return rows


def collect_epis_recipes(
    key: str,
    *,
    ingredient_key=None,
    steps_key=None,
    fetch: Fetcher = http_fetch,
    sleep=time.sleep,
    log=print,
    page_size=1000,
) -> dict:
    keys = {
        "basic": key,
        "ingredients": ingredient_key or key,
        "steps": steps_key or key,
    }
    if not 1 <= page_size <= 1000:
        raise CollectError("농정원: 페이지 크기는 1~1000이어야 합니다.")
    if any(not value or value == "sample" for value in keys.values()):
        raise CollectError(
            "농정원: 세 서비스에 승인된 인증키가 필요합니다. sample 키로 전체 수집하지 않습니다."
        )
    secrets = tuple(keys.values())
    tables = {
        name: _table(
            name, value, fetch=fetch, sleep=sleep, secrets=secrets, page_size=page_size
        )
        for name, value in keys.items()
    }
    try:
        basics, grouped, orphan_details = (
            {},
            {"ingredients": defaultdict(list), "steps": defaultdict(list)},
            {"ingredients": [], "steps": []},
        )
        for row in tables["basic"]:
            sid = numeric_id(row.get("RECIPE_ID"))
            if sid in basics:
                raise ValueError("EPIS: duplicate recipe ID")
            basics[sid] = row
        for name, field in (("ingredients", "IRDNT_SN"), ("steps", "COOKING_NO")):
            seen = set()
            for row in tables[name]:
                sid, order = (
                    numeric_id(row.get("RECIPE_ID")),
                    numeric_id(row.get(field)),
                )
                if sid not in basics:
                    orphan_details[name].append(row)
                    continue
                if name == "ingredients" and (sid, order) in seen:
                    raise ValueError("EPIS: duplicate ingredient row")
                seen.add((sid, order))
                grouped[name][sid].append(row)
            for entries in grouped[name].values():
                entries.sort(key=lambda row: int(row[field]))
        items = [
            {
                "source_id": sid,
                "basic": row,
                "ingredients": grouped["ingredients"][sid],
                "steps": grouped["steps"][sid],
            }
            for sid, row in sorted(basics.items(), key=lambda pair: int(pair[0]))
        ]
    except ValueError as error:
        raise CollectError(str(error)) from None
    meta = {
        "provider": PROVIDER,
        "service": SERVICE,
        "documentation": DOCUMENTATION,
        "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "complete": True,
        "total_count": len(items),
        "item_count": len(items),
        "items_sha256": sha256_json(items),
        # Some source detail rows refer to recipes no longer present in the
        # basic table. Keep them for audit and table checks, but never attach
        # them to another recipe or expose them as candidates.
        "orphan_details": orphan_details,
        "tables": {
            name: {
                "service": TABLES[name],
                "total_count": len(rows),
                "sha256": sha256_json(rows),
            }
            for name, rows in tables.items()
        },
    }
    log(
        f"EPIS_RECIPE: {len(items)}개 · 재료 {len(tables['ingredients'])}행 · 단계 {len(tables['steps'])}행"
    )
    return {"meta": meta, "items": items}


def main(argv=None) -> int:
    from agetech_data import paths

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=paths.EPIS_RECIPES_RAW)
    args = parser.parse_args(argv)
    try:
        payload = collect_epis_recipes(
            load_secret("MAFRA_API_KEY"),
            ingredient_key=load_secret("MAFRA_INGREDIENT_API_KEY"),
            steps_key=load_secret("MAFRA_STEPS_API_KEY"),
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=args.output.parent,
            prefix=args.output.name,
            suffix=".tmp",
            delete=False,
        ) as output:
            json.dump(payload, output, ensure_ascii=False, indent=2)
            output.write("\n")
            temporary = Path(output.name)
        temporary.replace(args.output)
    except (CollectError, OSError) as error:
        print(str(error))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
