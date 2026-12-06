"""Package every public-data snapshot and the RAG index built from them for one server import.

The server can import snapshots but cannot embed yet (no KURE environment there), and its data/
folder starts empty. This bundle carries what it needs once: complete snapshots of all six
sources, the welfare detail caches (later daily runs then reuse details within the API quota) and
the RAG CSV/manifest embedded from exactly these snapshots. No .env, keys or user database.

    python deploy/make-data-bundle.py        # -> dist/valueflow-public-data.tar.gz
"""

import csv
import hashlib
import io
import json
import os
import re
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, quote_plus, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/data"))
from agetech_data.rag.embedder import DIM, MODEL_ID  # noqa: E402

# source -> (path, expected metadata). The RAG manifest names the same sources in data_versions.
SNAPSHOTS = {
    "recipes": ("data/raw/recipes/cookrcp01_all.json", {"service": "COOKRCP01"}),
    "nutrition": (
        "data/raw/nutrition/foodntr_v03_representative.json",
        {"service": "식품의약품안전처_식품영양성분DB정보", "api_version": "03"},
    ),
    "welfare_central": ("data/raw/welfare/central_elderly.json", {"kind": "central"}),
    "welfare_local": ("data/raw/welfare/local_elderly.json", {"kind": "local"}),
    "meal_facilities": ("data/raw/facilities/free_meal.json", {}),
    "seasonal": ("data/raw/seasonal/food_month.json", {}),
}
SERVICE_IDS = {
    "meal_facilities": "tn_pubr_public_free_mlsv_api",
    "seasonal": "allbaroFoodMonth",
}
CACHES = (
    "data/raw/welfare/detail_cache_central.json",
    "data/raw/welfare/detail_cache_local.json",
)
RAG_MANIFEST = "data/processed/rag/manifest.json"
RAG_CSV = "data/processed/rag/rag_chunk.csv"
RAG_SOURCES = ("recipes", "seasonal", "welfare_central", "welfare_local")
# Optional seventh source: EPIS (농정원) Korean recipes. rag.index adds them when the snapshot exists
# (data_versions 'epis_recipes:<sha12>'); the bundle then carries the same snapshot and
# seed-data.sh imports it before loading the index, so those chunks match published recipes.
EPIS = "epis_recipes"
EPIS_SNAPSHOT = "data/raw/recipes/epis_recipes.json"
SCRIPTS = ("seed-data.sh", "seed.compose.yaml")
SECRET_FIELDS = {
    "apikey",
    "servicekey",
    "password",
    "authorization",
    "accesstoken",
    "clientsecret",
}
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|DATABASE_URL)$")


def reject_credentials(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if re.sub(r"[^a-z]", "", key.lower()) in SECRET_FIELDS:
                raise ValueError("Credential-like metadata must not be packaged")
            reject_credentials(item)
    elif isinstance(value, list):
        for item in value:
            reject_credentials(item)
    elif isinstance(value, str) and value.startswith(("http://", "https://")):
        url = urlsplit(value)
        if url.username or url.password:
            raise ValueError("Credentials in a URL must not be packaged")
        reject_credentials(parse_qs(url.query))


def secret_values(root: Path) -> set[bytes]:
    """Values of key-like settings from the environment and the repo .env, in every URL form."""
    pairs = dict(os.environ)
    env = root / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.strip().partition("=")
            if sep and not name.startswith("#"):
                pairs.setdefault(name.strip(), value.strip().strip("\"'"))
    found = set()
    for name, value in pairs.items():
        if SECRET_NAME.search(name.upper()) and len(value) >= 12:
            found |= {
                v.encode("utf-8") for v in (value, quote(value), quote_plus(value))
            }
    return found


def items_sha256(items, source: str) -> str:
    # Each collector's own format (agetech_data.textutil.sha256_json; nutrition keeps json defaults).
    options = {"ensure_ascii": False, "sort_keys": True}
    if source != "nutrition":
        options["separators"] = (",", ":")
    return hashlib.sha256(json.dumps(items, **options).encode("utf-8")).hexdigest()


def snapshot_info(raw: bytes, source: str) -> dict:
    data = json.loads(raw.decode("utf-8-sig"))
    meta, items = data["meta"], data["items"]
    expected = SNAPSHOTS[source][1]
    if any(meta.get(k) != v for k, v in expected.items()) or SERVICE_IDS.get(
        source, ""
    ) not in str(meta.get("service", "")):
        raise ValueError(f"{source}: unexpected source service/kind")
    if (
        not isinstance(items, list)
        or not items
        or meta.get("complete") is not True
        or meta.get("item_count") != len(items)
        or meta.get("total_count", len(items)) != len(items)
    ):
        raise ValueError(
            f"{source}: a complete snapshot with matching counts is required"
        )
    if meta.get("items_sha256") != items_sha256(items, source):
        raise ValueError(f"{source}: snapshot item checksum mismatch")
    reject_credentials(data)
    return {
        "path": SNAPSHOTS[source][0],
        "count": len(items),
        "fetched_at": meta.get("fetched_at"),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def epis_info(raw: bytes) -> dict:
    from agetech_data.recipes.epis import validate_snapshot

    try:
        data = json.loads(raw.decode("utf-8-sig"))
        items, meta = validate_snapshot(data)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValueError(
            f"{EPIS}: a complete verified snapshot is required ({error})"
        ) from None
    reject_credentials(data)
    return {
        "path": EPIS_SNAPSHOT,
        "count": len(items),
        "fetched_at": meta.get("fetched_at"),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def rag_info(manifest_raw: bytes, csv_raw: bytes, snapshots: dict) -> dict:
    manifest = json.loads(manifest_raw.decode("utf-8"))
    if manifest.get("model_id") != MODEL_ID or manifest.get("dim") != DIM:
        raise ValueError(
            "RAG index must use the documented KURE model, revision and dimension"
        )
    # data_versions = '<source>:<first 12 hex of the raw snapshot file>' the index was built from.
    built_from = set(manifest.get("data_versions") or [])
    bundled = {
        f"{s}:{snapshots[s]['sha256'][:12]}"
        for s in (*RAG_SOURCES, EPIS)
        if s in snapshots
    }
    if built_from != bundled:
        raise ValueError(
            "RAG index was not built from these snapshots; rerun welfare_build, "
            "recipes_contract, rag.index and rag.export"
        )
    rows = csv.DictReader(io.StringIO(csv_raw.decode("utf-8"), newline=""))
    count = 0
    for row in rows:
        count += 1
        if (
            row.get("index_version") != manifest["index_version"]
            or row.get("embedding_model") != MODEL_ID
        ):
            raise ValueError("RAG CSV rows do not match the manifest version and model")
    if not count or count != manifest.get("count"):
        raise ValueError("RAG CSV row count does not match the manifest")
    return {
        "index_version": manifest["index_version"],
        "built_at": manifest.get("built_at"),
        "count": count,
        "by_source_type": manifest.get("by_source_type"),
        "model_id": MODEL_ID,
    }


def build_bundle(root: Path, output: Path) -> dict:
    data: dict[str, bytes] = {}
    snapshots = {}
    for source, (name, _) in SNAPSHOTS.items():
        raw = (root / name).read_bytes()
        snapshots[source] = snapshot_info(raw, source)
        data[name] = raw
    for name in CACHES:
        raw = (root / name).read_bytes()
        reject_credentials(json.loads(raw.decode("utf-8")))
        data[name] = raw
    data[RAG_MANIFEST] = (root / RAG_MANIFEST).read_bytes()
    data[RAG_CSV] = (root / RAG_CSV).read_bytes()
    built_from = json.loads(data[RAG_MANIFEST].decode("utf-8")).get("data_versions") or []
    if any(str(v).startswith(f"{EPIS}:") for v in built_from):
        try:
            raw = (root / EPIS_SNAPSHOT).read_bytes()
        except FileNotFoundError:
            raise ValueError(
                f"The RAG index includes {EPIS} but {EPIS_SNAPSHOT} is missing"
            ) from None
        snapshots[EPIS] = epis_info(raw)
        data[EPIS_SNAPSHOT] = raw
    rag = rag_info(data[RAG_MANIFEST], data[RAG_CSV], snapshots)
    reject_credentials(json.loads(data[RAG_MANIFEST]))
    for secret in secret_values(root):
        for name, raw in data.items():
            if secret in raw:
                raise ValueError(
                    f"A credential value from the environment appears in {name}"
                )

    manifest = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "snapshots": snapshots,
        "rag": rag,
    }
    payloads = dict(data)
    for name in SCRIPTS:
        payloads[name] = (root / "deploy" / name).read_bytes().replace(b"\r\n", b"\n")
    payloads["files.sha256"] = "".join(
        f"{hashlib.sha256(raw).hexdigest()}  {name}\n" for name, raw in data.items()
    ).encode("utf-8")
    payloads["manifest.json"] = (
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish only a complete archive; a failed build keeps the previous bundle.
    pending = output.with_suffix(output.suffix + ".pending")
    with tarfile.open(pending, "w:gz") as archive:
        for name, raw in payloads.items():
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            info.mode = 0o700 if name.endswith(".sh") else 0o600
            archive.addfile(info, io.BytesIO(raw))
    pending.replace(output)
    return manifest


if __name__ == "__main__":
    destination = ROOT / "dist/valueflow-public-data.tar.gz"
    print(json.dumps(build_bundle(ROOT, destination), ensure_ascii=False, indent=2))
    print(f"Ready: {destination} ({destination.stat().st_size // 1024} KiB)")
