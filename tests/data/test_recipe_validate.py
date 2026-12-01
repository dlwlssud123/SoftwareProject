import json

from agetech_data.recipes.report import render_report
from agetech_data.recipes.validate import build_result, check_recipe, main


def _row(seq, name="테스트", parts="두부 20g(2×2×2cm)", **manual):
    row = {"RCP_SEQ": seq, "RCP_NM": name, "RCP_PARTS_DTLS": parts, "ATT_FILE_NO_MAIN": "http://img/main.png",
           # 4×10 + 4×5 + 9×4.4 = 99.6 ≈ 원문 열량 100 (영양 점검 통과)
           "INFO_ENG": "100", "INFO_CAR": "10", "INFO_PRO": "5", "INFO_FAT": "4.4", "INFO_NA": "200", "INFO_WGT": ""}
    row.update({f"MANUAL{i:02d}": "" for i in range(1, 21)})
    row.update({f"MANUAL_IMG{i:02d}": "" for i in range(1, 21)})
    row.update(manual)
    return row


GOOD = _row("1", MANUAL01="1. 씻는다", MANUAL02="2. 끓인다")
GAP = _row("2", MANUAL01="1. 씻는다", MANUAL03="3. 끓인다")
FIRST_MISSING = _row("3", MANUAL02="2. 썬다", MANUAL03="3. 끓인다")
NO_PARTS = _row("4", parts="", MANUAL01="1. 씻는다")


def test_status_rules():
    assert check_recipe(GOOD).status == "ok"
    assert check_recipe(GAP).status == "flagged"
    assert check_recipe(FIRST_MISSING).status == "hold"
    assert check_recipe(NO_PARTS).status == "hold"
    assert check_recipe(_row("5", name="", MANUAL01="1. a")).status == "hold"


def test_raw_hash_tracks_source_row():
    a, b = check_recipe(GOOD), check_recipe(dict(reversed(list(GOOD.items()))))
    assert a.raw_sha256 == b.raw_sha256                       # 키 순서와 무관
    assert a.raw_sha256 != check_recipe(GAP).raw_sha256


def _write(tmp_path, rows, meta=None):
    inp = tmp_path / "recipes.json"
    inp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    m = tmp_path / "recipe_source.json"
    m.write_text(json.dumps(meta or {"provider": "식품안전나라", "service": "COOKRCP01"}), encoding="utf-8")
    return inp, m


def test_cli_writes_outputs_and_does_not_touch_input(tmp_path):
    inp, meta = _write(tmp_path, [GOOD, GAP, FIRST_MISSING])
    before = inp.read_bytes()
    out, rep = tmp_path / "out" / "v.json", tmp_path / "rep" / "r.md"
    code = main(["--input", str(inp), "--source-meta", str(meta), "--output-json", str(out), "--report", str(rep)])
    assert code == 0 and inp.read_bytes() == before
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["summary"]["status"] == {"ok": 1, "flagged": 1, "hold": 1}
    assert data["recipes"][2]["missing_step_nos"] == [1]
    assert "| 3 | 테스트 |" in rep.read_text(encoding="utf-8")


def test_cli_fail_on(tmp_path):
    inp, meta = _write(tmp_path, [GOOD, GAP])
    common = ["--input", str(inp), "--source-meta", str(meta), "--output-json", str(tmp_path / "v.json"), "--no-report"]
    assert main(common + ["--fail-on", "hold"]) == 0
    assert main(common + ["--fail-on", "flagged"]) == 1


def test_accepts_raw_api_response_shape(tmp_path):
    inp, meta = _write(tmp_path, {"COOKRCP01": {"row": [GOOD]}})
    assert build_result(inp, meta)["summary"]["recipes"] == 1


def test_accepts_refresh_collected_shape_and_prefers_embedded_meta(tmp_path):
    """갱신 수집본({"meta", "items"})은 파일 안 메타를 쓰고, 기본 --source-meta(앱 50건용)를 섞지 않는다."""
    embedded = {"provider": "식품안전나라", "service": "COOKRCP01", "fetched_at": "2026-10-31T16:29:00+00:00",
                "total_count": 1156}
    inp, meta = _write(tmp_path, {"meta": embedded, "items": [GOOD, GAP]}, meta={"fetchedAt": "앱 50건 메타"})
    res = build_result(inp, meta)
    assert res["summary"]["recipes"] == 2
    assert res["input"]["source_meta"] == embedded and res["input"]["source_meta_path"] is None
    assert "2026-10-31T16:29:00+00:00" in render_report(res) and "전체 1156건 중" in render_report(res)


def test_report_is_deterministic(tmp_path):
    inp, meta = _write(tmp_path, [GOOD, GAP])
    assert render_report(build_result(inp, meta)) == render_report(build_result(inp, meta))


def test_v1_nutrition_blank_summary_remains_compatible(tmp_path):
    inp, meta = _write(tmp_path, [GOOD, GAP])
    summary = build_result(inp, meta)["summary"]
    expected = ("INFO_WGT", "INFO_ENG", "INFO_CAR", "INFO_PRO", "INFO_FAT", "INFO_NA")
    assert summary["nutrition_blank"] == {key: summary["field_blank"][key] for key in expected}


def test_ingredient_list_of_another_dish_is_held_only_while_the_source_text_is_the_same(monkeypatch):
    from agetech_data.recipes import validate

    row = _row("587", name="두부 카프리제", parts="소고기(100g), 돼지고기(100g)", MANUAL01="1. 토마토를 썬다")
    table = {"587": {"source_id": "587", "parts_sha256": validate.parts_sha256(row),
                     "official_url": "https://example.test/587", "reason": "목록이 다른 요리의 것"}}
    monkeypatch.setattr(validate, "load_ingredient_mismatch", lambda: table)
    held = check_recipe(row)
    [issue] = [i for i in held.all_issues if i.code == "ingredients_other_dish"]
    assert held.status == "hold" and issue.detail["official_url"] == "https://example.test/587"
    # 원문 재료가 바뀌면(보완되면) 표는 더 이상 적용되지 않는다
    fixed = dict(row, RCP_PARTS_DTLS="두부(100g), 토마토(100g)")
    assert check_recipe(fixed).status == "ok"
    # 다른 레시피 번호에는 적용되지 않는다
    assert check_recipe(dict(row, RCP_SEQ="586")).status == "ok"


def test_ingredient_mismatch_table_matches_the_collected_source():
    import pytest

    from agetech_data import paths
    from agetech_data.recipes.validate import load_ingredient_mismatch, load_rows, parts_sha256

    table = load_ingredient_mismatch()
    assert table and all(e["official_document_sha256"] and e["verified_at"] for e in table.values())
    if not paths.RECIPES_ALL_RAW.is_file():
        pytest.skip("전체 레시피 수집본 없음(gitignore)")
    rows = {str(r["RCP_SEQ"]): r for r in load_rows(paths.RECIPES_ALL_RAW)}
    assert all(parts_sha256(rows[sid]) == e["parts_sha256"] for sid, e in table.items())
