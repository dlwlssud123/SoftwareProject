import copy
import json
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote

import pytest
from agetech_data.collect import epis_recipes as client
from agetech_data.recipes.epis import effective_recipe, validate_snapshot
from agetech_data.recipes.validate import check_recipe

FIXTURE = Path(__file__).parent / "fixtures" / "epis_recipe_tables.json"


def tables():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def fetcher(data, calls=None, fail=None):
    def fetch(url):
        if calls is not None:
            calls.append(url)
        service, start, end = url.rsplit("/", 3)[-3:]
        name = next(name for name, value in client.TABLES.items() if value == service)
        if name == fail:
            return 200, json.dumps({"result": {"code": "INFO-100"}})
        rows = data[name]
        return 200, json.dumps(
            {
                service: {
                    "result": {"code": "INFO-000"},
                    "totalCnt": len(rows),
                    "row": rows[int(start) - 1 : int(end)],
                }
            }
        )

    return fetch


def collected(data=None, **kwargs):
    return client.collect_epis_recipes(
        "basic-secret",
        fetch=fetcher(data or tables()),
        sleep=lambda _: None,
        log=lambda _: None,
        page_size=2,
        **kwargs,
    )


def test_comparison_requires_more_than_a_matching_name_and_never_merges():
    from agetech_data.recipes.compare_epis import compare

    items = collected()["items"][:1]
    same = effective_recipe(items[0])
    same["RCP_SEQ"] = "1"
    report = compare([same], items)
    candidate = report["items"][0]["candidates"][0]
    assert candidate["classification"] == "strong_duplicate_candidate"
    assert candidate["amount_comparison"]["state"] == "close"
    assert report["review_required"] and not report["automatic_merge"]
    # Same name with missing portion evidence remains a manual review.
    same["RCP_PARTS_DTLS"] = "닭고기 100g, 쌀 80g"
    candidate = compare([same], items)["items"][0]["candidates"][0]
    assert candidate["classification"] == "manual_review"
    assert candidate["amount_comparison"]["state"] == "unknown"
    # Explicitly different ingredient quantities never imply duplication.
    same["RCP_PARTS_DTLS"] = "[2인분]\n닭고기 900g, 쌀 80g"
    candidate = compare([same], items)["items"][0]["candidates"][0]
    assert candidate["classification"] == "manual_review"
    assert candidate["amount_comparison"]["state"] == "different"


def test_refresh_epis_requires_explicit_selection():
    from agetech_data.refresh.sources import SOURCES

    assert not SOURCES["epis_recipes"].default_enabled
    assert all(
        src.default_enabled for name, src in SOURCES.items() if name != "epis_recipes"
    )


def test_complete_three_tables_page_and_join_without_publishing_credentials():
    calls = []
    result = client.collect_epis_recipes(
        "basic-secret",
        ingredient_key="ingredient/secret",
        steps_key="steps-secret",
        fetch=fetcher(tables(), calls),
        page_size=2,
        sleep=lambda _: None,
        log=lambda _: None,
    )
    assert len(calls) == 5
    assert any(quote("ingredient/secret", safe="") in url for url in calls)
    assert "secret" not in json.dumps(result)
    items, meta = validate_snapshot(result)
    assert meta["complete"] and len(items) == 2
    assert len(items[0]["ingredients"]) == len(items[0]["steps"]) == 2
    row = effective_recipe(items[0])
    assert row["RCP_SEQ"] == "epis:1"
    assert row["EPIS_META"]["cooking_minutes"] == 20
    assert row["EPIS_META"]["energy_text"] == "520Kcal"
    assert "INFO_ENG" not in row
    assert check_recipe(row).nutrition.ingredient_servings == 2


def test_unmatched_detail_rows_are_retained_but_never_attached_to_candidates():
    data = tables()
    data["ingredients"].append(
        {
            "ROW_NUM": 4,
            "RECIPE_ID": 99,
            "IRDNT_SN": 1,
            "IRDNT_NM": "보존용",
            "IRDNT_CPCTY": "1개",
            "IRDNT_TY_NM": "주재료",
        }
    )
    data["steps"].append(
        {
            "ROW_NUM": 4,
            "RECIPE_ID": 99,
            "COOKING_NO": 1,
            "COOKING_DC": "보존용 원문",
            "STEP_TIP": "",
        }
    )
    result = collected(data)
    items, meta = validate_snapshot(result)
    assert len(items) == 2
    assert len(meta["orphan_details"]["ingredients"]) == 1
    assert len(meta["orphan_details"]["steps"]) == 1
    assert all(item["source_id"] != "99" for item in items)


def test_duplicate_source_step_numbers_use_source_row_order_and_keep_raw_rows():
    data = tables()
    data["steps"][0]["COOKING_NO"] = 2
    data["steps"][1]["COOKING_NO"] = 2
    result = collected(data)
    items, _ = validate_snapshot(result)
    effective = effective_recipe(items[0])
    assert effective["MANUAL01"] == "1. 닭고기를 익힌다."
    assert effective["MANUAL02"] == "2. 밥 위에 닭고기를 담는다."
    assert [row["COOKING_NO"] for row in items[0]["steps"]] == [2, 2]


@pytest.mark.parametrize("name", ["ingredients", "steps"])
def test_missing_service_approval_rejects_whole_collection(name):
    with pytest.raises(client.CollectError, match="INFO-100") as error:
        client.collect_epis_recipes(
            "private-key",
            fetch=fetcher(tables(), fail=name),
            page_size=2,
            sleep=lambda _: None,
            log=lambda _: None,
        )
    assert "private-key" not in str(error.value)


@pytest.mark.parametrize("mutation", ["duplicate", "bad_order"])
def test_corrupt_rows_never_form_a_complete_snapshot(mutation):
    data = tables()
    if mutation == "duplicate":
        data["basic"][1]["RECIPE_ID"] = 1
    else:
        data["steps"][1]["ROW_NUM"] = 1
    with pytest.raises(client.CollectError):
        collected(data)


def test_network_errors_never_echo_credentials_or_request_urls():
    def fail(url):
        raise URLError(url)

    with pytest.raises(client.CollectError) as error:
        client.collect_epis_recipes(
            "private-key", fetch=fail, sleep=lambda _: None, log=lambda _: None
        )
    assert "private-key" not in str(error.value)
    assert "openapi/" not in str(error.value)


def test_loader_rejects_detail_removal_and_tampered_metadata():
    result = collected()
    for mutate in (
        lambda d: d["items"][0]["ingredients"].pop(),
        lambda d: d["meta"].update(complete=False),
        lambda d: d["meta"]["tables"]["steps"].update(total_count=999),
        lambda d: d["meta"]["orphan_details"]["steps"].append(
            {"ROW_NUM": 999, "RECIPE_ID": 99, "COOKING_NO": 1}
        ),
    ):
        changed = copy.deepcopy(result)
        mutate(changed)
        with pytest.raises(ValueError):
            validate_snapshot(changed)


def test_failed_cli_preserves_previous_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "last.json"
    path.write_text("last-good", encoding="utf-8")

    def fail(*args, **kwargs):
        raise client.CollectError("농정원 ingredients 실패 (결과 코드 INFO-100)")

    monkeypatch.setattr(client, "collect_epis_recipes", fail)
    monkeypatch.setattr(client, "load_secret", lambda _: "unit-test-only")
    assert client.main(["--output", str(path)]) == 1
    assert path.read_text(encoding="utf-8") == "last-good"


def test_contract_records_are_korean_only_with_public_id_and_db_row_hash(tmp_path):
    # RAG 청크가 DB 게시 판본(recipe_revisions.effective_sha256)에 이어지는 값
    import hashlib

    from agetech_data.recipes.contract import build_epis
    from agetech_data.textutil import sha256_json

    payload = collected()
    path = tmp_path / "epis.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    result = build_epis(path)
    items, _ = validate_snapshot(payload)
    [rec] = result["records"]
    korean = next(i for i in items if i["basic"]["NATION_NM"] == "한식")
    assert (rec["recipe_id"], rec["name"]) == ("epis:1", "검증닭고기덮밥")
    assert rec["source"]["effective_sha256"] == sha256_json(effective_recipe(korean))
    assert rec["source"]["raw_sha256"] == sha256_json(korean)
    assert (rec["source"]["service"], rec["source"]["fetched_at"]) == ("EPIS_RECIPE", payload["meta"]["fetched_at"])
    assert result["input"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
