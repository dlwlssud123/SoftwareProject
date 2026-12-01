import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent
KEYS = ("FOODSAFETY_API_KEY", "DATA_GO_KR_SERVICE_KEY", "WELFARE_API_KEY")
STUB_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$DOCKER_LOG"
case "$*" in
  *" ps --quiet db") echo db-container ;;
esac
"""


def compose_available() -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(["docker", "compose", "version"], capture_output=True)
    return probe.returncode == 0


@unittest.skipUnless(
    shutil.which("bash") and shutil.which("flock"),
    "needs bash and flock (Linux server tools)",
)
class RefreshScriptTest(unittest.TestCase):
    def run_refresh(self, base: Path, root: Path, *args: str):
        env = {
            **os.environ,
            "PATH": f"{base / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "DOCKER_LOG": str(base / "docker.log"),
        }
        return subprocess.run(
            ["bash", str(DEPLOY / "refresh.sh"), str(root), *args],
            env=env,
            capture_output=True,
            text=True,
        )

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
            run = (base / "docker.log").read_text().splitlines()[-1]
            self.assertNotIn("refresh.compose.yaml", run)

            shutil.copy(DEPLOY / "refresh.compose.yaml", root / "refresh.compose.yaml")
            result = self.run_refresh(base, root, "--welfare-only", "--verify")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("not found", result.stderr)
            run = (base / "docker.log").read_text().splitlines()[-1]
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
            [*command, "config", "--format", "json"], capture_output=True, text=True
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
            self.assertEqual(refresh["environment"]["WELFARE_API_KEY"], "")
            self.assertEqual(int(refresh["mem_limit"]), 1536 * 1024 * 1024)
            self.assertEqual(int(api["mem_limit"]), 768 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
