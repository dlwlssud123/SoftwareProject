import json
from datetime import UTC, datetime

import pytest

from app.jobs import daily_refresh as dr


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    for name in (
        "DAILY_REFRESH_STATUS",
        "WELFARE_PROCESSED",
        "RECIPES_API_ALL",
        "SEASONAL_RAW",
        "EPIS_RECIPES_RAW",
    ):
        monkeypatch.setattr(dr.paths, name, tmp_path / f"{name}.json")
    steps = dr.build_steps(welfare_only=True, verify=True)
    status = {
        "kind": dr.KIND,
        "status": "succeeded",
        "started_at": "2026-12-04T00:00:00+00:00",
        "finished_at": "2026-12-04T00:01:00+00:00",
        "planned": [step.name for step in steps],
        "steps": [{"name": step.name, "status": "ok"} for step in steps],
    }
    next(row for row in status["steps"] if row["name"] == "rag_index").update(
        status="skipped", reason="no_embed_env"
    )
    dr.paths.DAILY_REFRESH_STATUS.write_text(json.dumps(status), encoding="utf-8")
    for path in (dr.paths.WELFARE_PROCESSED, dr.paths.RECIPES_API_ALL):
        path.write_text(
            json.dumps({"records": [{"name": "fixture"}]}), encoding="utf-8"
        )
    dr.paths.SEASONAL_RAW.write_text(
        json.dumps({"meta": {"complete": True}, "items": [{}]}), encoding="utf-8"
    )
    return status


def check():
    return dr.rag_preflight(datetime(2026, 12, 4, tzinfo=UTC))


def save(status):
    dr.paths.DAILY_REFRESH_STATUS.write_text(json.dumps(status), encoding="utf-8")


def test_complete_weekly_inputs_allow_welfare_only_continuation(inputs):
    assert check() == {"ready": True, "reason": "inputs_verified"}


def test_complete_full_refresh_requires_its_import_and_contract_steps(inputs):
    for name in (
        "import_public_data",
        "recipes_contract",
        "import_seasonal",
        "import_public_data_verify",
    ):
        inputs["planned"].append(name)
        inputs["steps"].append({"name": name, "status": "ok"})
    save(inputs)
    assert check()["ready"]
    next(row for row in inputs["steps"] if row["name"] == "recipes_contract")[
        "status"
    ] = "skipped"
    save(inputs)
    assert not check()["ready"]


@pytest.mark.parametrize(
    "source", ["WELFARE_PROCESSED", "RECIPES_API_ALL", "SEASONAL_RAW"]
)
def test_missing_source_never_allows_partial_activation(inputs, source):
    getattr(dr.paths, source).unlink()
    assert not check()["ready"]


@pytest.mark.parametrize(
    "change",
    [
        "incomplete_seasonal",
        "stale_status",
        "failed_import",
        "skipped_import",
        "failed_verify",
        "rag_missing_input",
        "no_rag",
        "invalid_json",
        "empty_recipes",
        "skipped_seasonal_import",
    ],
)
def test_unready_runs_or_inputs_cannot_rebuild(inputs, change):
    if change == "incomplete_seasonal":
        dr.paths.SEASONAL_RAW.write_text(
            '{"meta":{"complete":false},"items":[{}]}', encoding="utf-8"
        )
    elif change == "stale_status":
        inputs["started_at"] = "2026-12-03T00:00:00+00:00"
    elif change in ("failed_import", "skipped_import", "failed_verify"):
        name = (
            "import_welfare_verify" if change == "failed_verify" else "import_welfare"
        )
        next(row for row in inputs["steps"] if row["name"] == name)["status"] = (
            "skipped" if change == "skipped_import" else "failed"
        )
    elif change == "rag_missing_input":
        next(row for row in inputs["steps"] if row["name"] == "rag_index")["reason"] = (
            "missing_input"
        )
    elif change == "no_rag":
        inputs["planned"].remove("rag_index")
    elif change == "invalid_json":
        dr.paths.RECIPES_API_ALL.write_text("invalid", encoding="utf-8")
    elif change == "empty_recipes":
        dr.paths.RECIPES_API_ALL.write_text('{"records":[]}', encoding="utf-8")
    elif change == "skipped_seasonal_import":
        inputs["planned"].append("import_seasonal")
        inputs["steps"].append({"name": "import_seasonal", "status": "skipped"})
    save(inputs)
    assert not check()["ready"]


def test_preflight_cli_is_read_only_and_requires_current_run(inputs):
    assert dr.main(["--rag-preflight", "--not-before", "2026-12-04T00:00:00Z"]) == 0
    assert dr.main(["--rag-preflight", "--not-before", "2026-12-05T00:00:00Z"]) == 3
    with pytest.raises(SystemExit) as error:
        dr.main(["--rag-preflight"])
    assert error.value.code == 2


def test_epis_snapshot_is_optional_but_must_be_complete_when_present(inputs, tmp_path):
    from test_epis_import import epis_snapshot

    assert check()["ready"]  # no EPIS snapshot: the index is built without EPIS recipes
    dr.paths.EPIS_RECIPES_RAW.write_bytes(epis_snapshot(tmp_path).read_bytes())
    assert check() == {"ready": True, "reason": "inputs_verified"}
    data = json.loads(dr.paths.EPIS_RECIPES_RAW.read_text(encoding="utf-8"))
    data["items"][0]["steps"].clear()
    dr.paths.EPIS_RECIPES_RAW.write_text(json.dumps(data), encoding="utf-8")
    assert check() == {"ready": False, "reason": "epis_snapshot_invalid"}
    dr.paths.EPIS_RECIPES_RAW.write_text("{broken", encoding="utf-8")
    assert check() == {"ready": False, "reason": "epis_snapshot_invalid"}


def test_planned_epis_import_must_succeed(inputs):
    inputs["planned"].append("import_epis_recipes")
    inputs["steps"].append({"name": "import_epis_recipes", "status": "failed"})
    save(inputs)
    assert not check()["ready"]
