import csv
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "data_bundle", Path(__file__).with_name("make-data-bundle.py")
)
data_bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data_bundle)
DEPLOY = Path(__file__).resolve().parent


def snapshot(source, **overrides):
    items = [{"id": "1", "name": "쌀죽"}]
    meta = {**data_bundle.SNAPSHOTS[source][1]}
    if source in data_bundle.SERVICE_IDS:
        meta["service"] = f"표준데이터 ({data_bundle.SERVICE_IDS[source]})"
    meta.update(
        complete=True,
        item_count=1,
        items_sha256=data_bundle.items_sha256(items, source),
        fetched_at="2026-11-27T16:00:00+00:00",
    )
    if source != "seasonal":
        meta["total_count"] = 1
    meta.update(overrides)
    return json.dumps({"meta": meta, "items": items}, ensure_ascii=False).encode()


def rag_files(snapshots: dict, rows=2, **overrides):
    manifest = {
        "index_version": "20261127T000000Z",
        "built_at": "2026-11-27T00:00:00+00:00",
        "model_id": data_bundle.MODEL_ID,
        "dim": data_bundle.DIM,
        "count": rows,
        "by_source_type": {"recipe": rows},
        "data_versions": sorted(
            f"{s}:{hashlib.sha256(snapshots[s]).hexdigest()[:12]}"
            for s in data_bundle.RAG_SOURCES
        ),
    }
    manifest.update(overrides)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["index_version", "chunk_id", "content", "embedding_model"])
    for n in range(rows):
        writer.writerow(
            ["20261127T000000Z", f"c{n}", "여러 줄\n내용", data_bundle.MODEL_ID]
        )
    return json.dumps(manifest).encode(), out.getvalue().encode()


def make_root(root: Path, **rag_overrides) -> dict:
    raws = {s: snapshot(s) for s in data_bundle.SNAPSHOTS}
    for source, (name, _) in data_bundle.SNAPSHOTS.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(raws[source])
    for name in data_bundle.CACHES:
        (root / name).write_text('{"WLF1": {"sig": "s", "detail": {}}}', "utf-8")
    manifest, rows = rag_files(raws, **rag_overrides)
    (root / data_bundle.RAG_MANIFEST).parent.mkdir(parents=True, exist_ok=True)
    (root / data_bundle.RAG_MANIFEST).write_bytes(manifest)
    (root / data_bundle.RAG_CSV).write_bytes(rows)
    (root / "deploy").mkdir(exist_ok=True)
    for name in data_bundle.SCRIPTS:
        text = (DEPLOY / name).read_bytes().replace(b"\n", b"\r\n")
        (root / "deploy" / name).write_bytes(text)
    return raws


class DataBundleTest(unittest.TestCase):
    def test_each_source_checksum_format(self):
        for source in data_bundle.SNAPSHOTS:
            with self.subTest(source=source):
                info = data_bundle.snapshot_info(snapshot(source), source)
                self.assertEqual(info["count"], 1)

    def test_incomplete_or_wrong_snapshot_is_rejected(self):
        for source, metadata in (
            ("welfare_local", {"complete": False}),
            ("welfare_central", {"total_count": 2}),
            ("seasonal", {"items_sha256": "bad"}),
            ("welfare_local", {"kind": "central"}),
            ("meal_facilities", {"service": "other"}),
        ):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                data_bundle.snapshot_info(snapshot(source, **metadata), source)

    def test_credentials_are_rejected(self):
        for metadata in (
            {"serviceKey": "private-test-value"},
            {"endpoint": "https://example.org/?serviceKey=private-test-value"},
        ):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                data_bundle.snapshot_info(snapshot("recipes", **metadata), "recipes")

    def test_env_key_value_anywhere_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            make_root(root)
            (root / ".env").write_text("DATA_GO_KR_SERVICE_KEY=private+test/value==\n")
            (root / data_bundle.CACHES[1]).write_text(
                '{"x": {"detail_xml": "<a>private%2Btest%2Fvalue%3D%3D</a>"}}', "utf-8"
            )
            with self.assertRaisesRegex(ValueError, "detail_cache_local"):
                data_bundle.build_bundle(root, root / "out.tar.gz")

    def test_rag_index_must_match_the_snapshots(self):
        raws = {s: snapshot(s) for s in data_bundle.SNAPSHOTS}
        infos = {s: data_bundle.snapshot_info(raws[s], s) for s in raws}
        stale = dict(raws, welfare_local=snapshot("welfare_local", fetched_at="old"))
        cases = {
            "other snapshot": rag_files(stale),
            "other model": rag_files(raws, model_id="other@1"),
            "row count": rag_files(raws, count=3),
        }
        for label, (manifest, rows) in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                data_bundle.rag_info(manifest, rows, infos)
        manifest, rows = rag_files(raws)
        self.assertEqual(data_bundle.rag_info(manifest, rows, infos)["count"], 2)

    def test_allowlist_archive_and_failed_build_keeps_previous(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            make_root(root)
            (root / ".env").write_text("POSTGRES_PASSWORD=private-test-value\n")
            (root / "data/processed/users.dump").write_bytes(b"private-test-value")
            output = root / "bundle.tar.gz"
            data_bundle.build_bundle(root, output)
            with tarfile.open(output) as archive:
                data_names = (
                    {name for name, _ in data_bundle.SNAPSHOTS.values()}
                    | set(data_bundle.CACHES)
                    | {data_bundle.RAG_MANIFEST, data_bundle.RAG_CSV}
                )
                self.assertEqual(
                    set(archive.getnames()),
                    data_names
                    | set(data_bundle.SCRIPTS)
                    | {"files.sha256", "manifest.json"},
                )
                self.assertNotIn(b"\r\n", archive.extractfile("seed-data.sh").read())
                listed = archive.extractfile("files.sha256").read().decode()
                self.assertEqual(
                    {line.split("  ", 1)[1] for line in listed.splitlines()}, data_names
                )
            original = output.read_bytes()
            name = data_bundle.SNAPSHOTS["seasonal"][0]
            (root / name).write_bytes(snapshot("seasonal", complete=False))
            with self.assertRaises(ValueError):
                data_bundle.build_bundle(root, output)
            self.assertEqual(output.read_bytes(), original)


STUB_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$DOCKER_LOG"
case "$*" in
  *" ps --quiet db") echo db-container ;;
  inspect*) echo "$DEPLOY_ROOT" ;;
  *" exec -T db "*) echo dump ;;
esac
"""


@unittest.skipUnless(
    shutil.which("bash") and shutil.which("flock") and shutil.which("sha256sum"),
    "needs bash, flock and sha256sum (Linux server tools)",
)
class SeedDataScriptTest(unittest.TestCase):
    def run_seed(self, base: Path, bundle: Path, deploy: Path):
        env = {
            **os.environ,
            "PATH": f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "DOCKER_LOG": str(base / "docker.log"),
            "DEPLOY_ROOT": str(deploy),
        }
        return subprocess.run(
            ["bash", str(bundle / "seed-data.sh"), str(deploy)],
            env=env,
            capture_output=True,
            text=True,
        )

    def test_installs_then_imports_and_refuses_other_snapshots(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            source = base / "source"
            source.mkdir()
            make_root(source)
            data_bundle.build_bundle(source, base / "bundle.tar.gz")
            bundle, deploy = base / "bundle", base / "deploy"
            with tarfile.open(base / "bundle.tar.gz") as archive:
                archive.extractall(bundle, filter="data")
            deploy.mkdir()
            (deploy / ".env").write_text("POSTGRES_PASSWORD=x\n")
            (deploy / "compose.yaml").write_text("services: {}\n")
            (base / "bin").mkdir()
            (base / "bin/docker").write_text(STUB_DOCKER)
            (base / "bin/docker").chmod(0o755)

            result = self.run_seed(base, bundle, deploy)
            self.assertEqual(result.returncode, 0, result.stderr)
            for line in (bundle / "files.sha256").read_text().splitlines():
                name = line.split("  ", 1)[1]
                self.assertEqual(
                    (deploy / name).read_bytes(), (bundle / name).read_bytes()
                )
            self.assertEqual(len(list((deploy / "backups").glob("*.dump"))), 1)
            runs = [
                line.split(" api ", 1)[1]
                for line in (base / "docker.log").read_text().splitlines()
                if " run --rm " in line
            ]
            self.assertEqual(
                runs,
                [
                    "alembic upgrade head",
                    "python -m app.jobs.daily_refresh --skip-refresh --verify",
                    "python -m app.jobs.load_rag_index --apply",
                    "python -m app.jobs.load_rag_index --verify",
                ],
            )
            run_line = next(
                line
                for line in (base / "docker.log").read_text().splitlines()
                if " run --rm " in line
            )
            self.assertIn(f"--file {bundle}/seed.compose.yaml run", run_line)
            self.assertIn(
                f"--volume {deploy}/data:/opt/valueflow/data:rw api", run_line
            )

            # Rerun after a failed import: identical files are kept and the import repeats.
            self.assertEqual(self.run_seed(base, bundle, deploy).returncode, 0)

            # A newer snapshot already on the server is never replaced.
            newer = deploy / data_bundle.SNAPSHOTS["welfare_local"][0]
            newer.write_bytes(snapshot("welfare_local", fetched_at="2026-12-01"))
            before = (base / "docker.log").read_text()
            result = self.run_seed(base, bundle, deploy)
            self.assertEqual(result.returncode, 2)
            self.assertIn("already exists with other content", result.stderr)
            self.assertEqual(
                (base / "docker.log").read_text().count(" run --rm "),
                before.count(" run --rm "),
            )

            # A damaged bundle stops before touching the server.
            (bundle / data_bundle.RAG_CSV).write_bytes(b"damaged")
            self.assertNotEqual(self.run_seed(base, bundle, deploy).returncode, 0)


if __name__ == "__main__":
    unittest.main()
