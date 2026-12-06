import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent
KEYS = (
    "FOODSAFETY_API_KEY",
    "DATA_GO_KR_SERVICE_KEY",
    "WELFARE_API_KEY",
    "MAFRA_API_KEY",
    "MAFRA_INGREDIENT_API_KEY",
    "MAFRA_STEPS_API_KEY",
)
STUB_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$DOCKER_LOG"
case "$*" in
  *" --rag-preflight "*) exit "${PREFLIGHT_EXIT:-0}" ;;
  *" ps --quiet db") echo db-container ;;
  *" ps --status running --quiet embedding") [[ -n "${EMBED_RUNNING:-}" ]] && echo embed-container ;;
  *pg_dump*) printf 'fake database dump' ;;
  *"inspect --format "*) echo "$STUB_DB_OWNER" ;;
  *" tar -C /opt/valueflow/src/data -cf - agetech_data") tar -C "$STUB_SRC" -cf - agetech_data ;;
esac
if [[ -n "${FAIL_ON:-}" && "$*" == *"$FAIL_ON"* ]]; then
  exit 1
fi
exit 0
"""


def compose_available() -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(
        ["docker", "compose", "version"], check=False, capture_output=True
    )
    return probe.returncode == 0


@unittest.skipUnless(
    shutil.which("bash") and shutil.which("flock"),
    "needs bash and flock (Linux server tools)",
)
class RefreshScriptTest(unittest.TestCase):
    def test_unready_inputs_never_replace_the_active_rag_index(self):
        with tempfile.TemporaryDirectory() as temporary:
            base, root = self.deployment(temporary)
            result = self.run_refresh(
                base, root, "--welfare-only", EMBED_RUNNING="1", PREFLIGHT_EXIT="3"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("RAG index: not rebuilt (inputs not ready)", result.stdout)
            self.assertFalse(self.lines(base, "agetech_data.rag.index"))
            self.assertFalse(self.lines(base, "load_rag_index"))

    def test_epis_only_backs_up_then_runs_only_epis_collection_and_import(self):
        with tempfile.TemporaryDirectory() as temporary:
            base, root = self.deployment(temporary)
            result = self.run_refresh(
                base, root, "--epis-only", STUB_DB_OWNER=str(root)
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Database backup:", result.stdout)
            self.assertIn("EPIS import: applied and verified", result.stdout)
            backup = next((root / "backups").glob("before-epis-recipes-*.dump"))
            self.assertEqual(backup.read_text(), "fake database dump")

            log = (base / "docker.log").read_text().splitlines()
            backup_step = next(i for i, line in enumerate(log) if "pg_dump" in line)
            collect_step = next(
                i
                for i, line in enumerate(log)
                if "agetech_data.refresh --source epis_recipes" in line
            )
            apply_step = next(
                i for i, line in enumerate(log) if "import_epis_recipes --apply" in line
            )
            verify_step = next(
                i
                for i, line in enumerate(log)
                if "import_epis_recipes --verify" in line
            )
            map_step = next(
                i for i, line in enumerate(log) if "map_recipe_foods --apply" in line
            )
            map_verify_step = next(
                i for i, line in enumerate(log) if "map_recipe_foods --verify" in line
            )
            self.assertLess(backup_step, collect_step)
            self.assertLess(collect_step, apply_step)
            self.assertLess(apply_step, verify_step)
            # new EPIS revisions get their ingredient nutrition before the job ends
            self.assertLess(verify_step, map_step)
            self.assertLess(map_step, map_verify_step)
            self.assertIn("Recipe food mapping: applied and verified", result.stdout)
            self.assertFalse(self.lines(base, "daily_refresh"))
            self.assertFalse(self.lines(base, "agetech_data.rag.index"))
            # no index files in this deployment: nothing to rebind
            self.assertFalse(self.lines(base, "load_rag_index"))
            self.assertIn("RAG index: not rebuilt (no index files to rebind)", result.stdout)

    def test_epis_only_rebinds_the_existing_index_without_embedding(self):
        with tempfile.TemporaryDirectory() as temporary:
            base, root = self.deployment(temporary)
            rag = root / "data/processed/rag"
            rag.mkdir(parents=True)
            (rag / "manifest.json").write_text("{}")
            (rag / "rag_chunk.csv").write_text("")
            result = self.run_refresh(
                base, root, "--epis-only", STUB_DB_OWNER=str(root), EMBED_RUNNING="1"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            log = (base / "docker.log").read_text().splitlines()
            map_verify_step = next(
                i for i, line in enumerate(log) if "map_recipe_foods --verify" in line
            )
            [load] = [i for i, line in enumerate(log) if "load_rag_index --apply" in line]
            [check] = [
                i for i, line in enumerate(log) if "load_rag_index --verify" in line
            ]
            self.assertLess(map_verify_step, load)
            self.assertLess(load, check)
            self.assertFalse(self.lines(base, "agetech_data.rag.index"))
            self.assertIn("RAG index: existing index rebound", result.stdout)

            failed = self.run_refresh(
                base,
                root,
                "--epis-only",
                STUB_DB_OWNER=str(root),
                FAIL_ON="load_rag_index",
            )
            self.assertEqual(failed.returncode, 4)
            self.assertIn("RAG index: failed (rag_load)", failed.stdout)

            # e.g. the rebound version was active before: --apply keeps the current one
            mismatch = self.run_refresh(
                base,
                root,
                "--epis-only",
                STUB_DB_OWNER=str(root),
                FAIL_ON="load_rag_index --verify",
            )
            self.assertEqual(mismatch.returncode, 4)
            self.assertIn("RAG index: failed (rag_load_verify)", mismatch.stdout)

    def test_server_key_setup_uses_stdin_and_keeps_a_private_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            base, root = self.deployment(temporary)
            secret = "a" * 64
            result = self.run_refresh(
                base, root, "--set-mafra-key", input_text=f"{secret}\n"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("MAFRA_API_KEY updated", result.stdout)
            self.assertNotIn(secret, result.stdout + result.stderr)
            self.assertIn("MAFRA_API_KEY=" + secret, (root / ".env").read_text())
            self.assertEqual((root / ".env").stat().st_mode & 0o777, 0o600)
            backup = next((root / "backups").glob("before-mafra-key-*.env"))
            self.assertEqual(backup.read_text(), "POSTGRES_PASSWORD=x\n")
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertFalse((base / "docker.log").exists())

    def test_server_key_setup_rejects_invalid_stdin_without_changing_env(self):
        with tempfile.TemporaryDirectory() as temporary:
            base, root = self.deployment(temporary)
            before = (root / ".env").read_bytes()
            result = self.run_refresh(
                base, root, "--set-mafra-key", input_text="not-a-key\n"
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((root / ".env").read_bytes(), before)
            self.assertFalse((root / "backups").exists())

    def run_refresh(
        self,
        base: Path,
        root: Path,
        *args: str,
        input_text: str | None = None,
        **extra: str,
    ):
        env = {
            **os.environ,
            "PATH": f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "DOCKER_LOG": str(base / "docker.log"),
            "STUB_SRC": str(base / "src"),
            **extra,
        }
        return subprocess.run(
            ["bash", str(DEPLOY / "refresh.sh"), str(root), *args],
            env=env,
            check=False,
            capture_output=True,
            input=input_text,
            text=True,
        )

    @staticmethod
    def lines(base: Path, needle: str) -> list[str]:
        log = base / "docker.log"
        text = log.read_text() if log.exists() else ""
        return [line for line in text.splitlines() if needle in line]

    def deployment(self, temporary: str) -> tuple[Path, Path]:
        base = Path(temporary).resolve()
        root = base / "deploy"
        root.mkdir()
        (root / ".env").write_text("POSTGRES_PASSWORD=x\n")
        (root / "compose.yaml").write_text("services: {}\n")
        shutil.copy(DEPLOY / "refresh.compose.yaml", root / "refresh.compose.yaml")
        (base / "bin").mkdir()
        (base / "bin/docker").write_text(STUB_DOCKER)
        (base / "bin/docker").chmod(0o755)
        # the data package inside the API image (copied out for the embedding container)
        (base / "src/agetech_data").mkdir(parents=True)
        (base / "src/agetech_data/__init__.py").write_text("")
        return base, root

    def test_rag_index_is_built_in_embedding_image_and_loaded_from_api(self):
        with tempfile.TemporaryDirectory() as temporary:
            base, root = self.deployment(temporary)
            result = self.run_refresh(
                base, root, "--welfare-only", "--verify", EMBED_RUNNING="1"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("RAG index: rebuilt", result.stdout)
            log = (base / "docker.log").read_text().splitlines()
            refresh = next(i for i, line in enumerate(log) if "daily_refresh" in line)
            steps = [line for line in log[refresh + 1 :] if " run " in line]
            self.assertEqual(len(steps), 6)
            preflight, copy, index, export, load, verify = steps
            self.assertIn("daily_refresh --rag-preflight --not-before", preflight)
            # the API image's data package (current main), not the one baked into the embedding image
            self.assertTrue(
                copy.endswith("api tar -C /opt/valueflow/src/data -cf - agetech_data")
            )
            self.assertTrue(
                (root / ".state/rag-code/agetech_data/__init__.py").is_file()
            )
            for line in (index, export):
                self.assertIn(f"--file {root}/compose.yaml --profile rag run", line)
                self.assertIn("--env HOME=/tmp --env HF_HUB_OFFLINE=1", line)
                self.assertIn(
                    f"--volume {root}/data:/opt/valueflow/data:rw "
                    f"--volume {root}/.state/rag-code/agetech_data:"
                    "/opt/valueflow/src/data/agetech_data:ro embedding",
                    line,
                )
                # the embedding container gets no public-data keys or refresh override
                self.assertNotIn("refresh.compose.yaml", line)
            self.assertTrue(
                index.endswith(
                    "embedding python -m agetech_data.rag.index --threads 2 --batch-size 8"
                )
            )
            self.assertTrue(
                export.endswith("embedding python -m agetech_data.rag.export")
            )
            self.assertTrue(
                load.endswith("api python -m app.jobs.load_rag_index --apply")
            )
            self.assertTrue(
                verify.endswith("api python -m app.jobs.load_rag_index --verify")
            )

            (base / "docker.log").unlink()
            result = self.run_refresh(base, root, "--welfare-only", EMBED_RUNNING="1")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(self.lines(base, "load_rag_index --verify"))

    def test_rag_index_is_skipped_or_reported_when_it_cannot_run(self):
        cases = [
            # (arguments, extra environment, exit code, RAG line)
            (
                ("--dry-run",),
                {"EMBED_RUNNING": "1"},
                0,
                "RAG index: not rebuilt (dry run)",
            ),
            (
                ("--welfare-only",),
                {"EMBED_RUNNING": "1", "FAIL_ON": "daily_refresh"},
                1,
                "RAG index: not rebuilt (refresh failed with exit 1)",
            ),
            (
                ("--welfare-only",),
                {},
                0,
                "RAG index: not rebuilt (embedding service is not running)",
            ),
            (
                ("--welfare-only",),
                {"EMBED_RUNNING": "1", "FAIL_ON": "tar -C /opt/valueflow/src/data"},
                4,
                "RAG index: failed (copy_code)",
            ),
            (
                ("--welfare-only",),
                {"EMBED_RUNNING": "1", "FAIL_ON": "agetech_data.rag.index"},
                4,
                "RAG index: failed (rag_index)",
            ),
        ]
        for args, extra, code, line in cases:
            with (
                self.subTest(args=args, extra=extra),
                tempfile.TemporaryDirectory() as temporary,
            ):
                base, root = self.deployment(temporary)
                result = self.run_refresh(base, root, *args, **extra)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(line, result.stdout)
                self.assertFalse(self.lines(base, "load_rag_index"))

    def test_override_carries_keys_only_for_the_refresh_container(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = base / "deploy"
            root.mkdir()
            (root / ".env").write_text("POSTGRES_PASSWORD=x\n")
            (root / "compose.yaml").write_text("services: {}\n")
            (base / "bin").mkdir()
            (base / "bin/docker").write_text(STUB_DOCKER)
            (base / "bin/docker").chmod(0o755)

            result = self.run_refresh(base, root, "--welfare-only", "--verify")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("refresh.compose.yaml not found", result.stderr)
            run = self.lines(base, "daily_refresh")[-1]
            self.assertNotIn("refresh.compose.yaml", run)

            shutil.copy(DEPLOY / "refresh.compose.yaml", root / "refresh.compose.yaml")
            result = self.run_refresh(base, root, "--welfare-only", "--verify")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("not found", result.stderr)
            run = self.lines(base, "daily_refresh")[-1]
            self.assertIn(
                f"--file {root}/compose.yaml --file {root}/refresh.compose.yaml run",
                run,
            )
            self.assertIn(f"--volume {root}/data:/opt/valueflow/data:rw api", run)
            self.assertTrue(
                run.endswith(
                    "api python -m app.jobs.daily_refresh --welfare-only --verify"
                )
            )
            for (
                key
            ) in KEYS:  # values come from .env inside Compose, never the command line
                self.assertNotIn(key, run)


@unittest.skipUnless(compose_available(), "needs the docker compose CLI")
class RefreshComposeTest(unittest.TestCase):
    def config(self, root: Path, *files: str) -> dict:
        command = ["docker", "compose", "--project-directory", str(root)]
        command += ["--env-file", str(root / ".env")]
        for name in files:
            command += ["--file", str(DEPLOY / name)]
        result = subprocess.run(
            [*command, "config", "--format", "json"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["services"]["api"]

    def test_keys_and_memory_apply_only_with_the_refresh_override(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".env").write_text(
                "API_IMAGE=valueflow-backend:test\nPOSTGRES_PASSWORD=p\n"
                "DATABASE_URL=postgresql+psycopg://u:p@db:5432/v\nKAKAO_APP_ID=1\n"
                "FOODSAFETY_API_KEY=food-test-key\nDATA_GO_KR_SERVICE_KEY=data+test/key==\n"
                "WELFARE_API_KEY=welfare-test-key\nMAFRA_API_KEY=epis-test-key\n"
                "MAFRA_INGREDIENT_API_KEY=ingredient-test-key\nMAFRA_STEPS_API_KEY=steps-test-key\n"
            )
            api = self.config(root, "compose.yaml")
            self.assertFalse(set(KEYS) & set(api["environment"]))
            refresh = self.config(root, "compose.yaml", "refresh.compose.yaml")
            self.assertEqual(
                refresh["environment"]["FOODSAFETY_API_KEY"], "food-test-key"
            )
            self.assertEqual(
                refresh["environment"]["DATA_GO_KR_SERVICE_KEY"], "data+test/key=="
            )
            self.assertEqual(
                refresh["environment"]["WELFARE_API_KEY"], "welfare-test-key"
            )
            self.assertEqual(refresh["environment"]["MAFRA_API_KEY"], "epis-test-key")
            self.assertEqual(
                refresh["environment"]["MAFRA_INGREDIENT_API_KEY"],
                "ingredient-test-key",
            )
            self.assertEqual(
                refresh["environment"]["MAFRA_STEPS_API_KEY"], "steps-test-key"
            )
            self.assertEqual(int(refresh["mem_limit"]), 1536 * 1024 * 1024)
            self.assertEqual(int(api["mem_limit"]), 768 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
