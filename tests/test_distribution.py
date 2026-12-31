"""Exercise the actual release outside the checkout, with no inherited source path."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from se02 import __version__


ROOT = Path(__file__).resolve().parents[1]


class DistributionTests(unittest.TestCase):
    def test_build_twice_and_check_each_packaged_scenario(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            releases = [folder / f"source-{n}.zip" for n in (1, 2)]
            for archive in releases:
                subprocess.run([sys.executable, "-B", str(ROOT / "scripts/build_release.py"),
                                "--output", str(archive)], cwd=folder, check=True,
                               capture_output=True, timeout=30)
                expected = archive.with_suffix(".zip.sha256").read_text(encoding="utf-8").split()[0]
                self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), expected)
            self.assertEqual(releases[0].read_bytes(), releases[1].read_bytes())

            checkout = folder / "unpacked"
            with zipfile.ZipFile(releases[0]) as package:
                self.assertIsNone(package.testzip())
                self.assertIn("scripts/check_workbench.py", package.namelist())
                self.assertIn("docs/PROJECTS.md", package.namelist())
                for ext in ("html", "css", "js"):
                    self.assertIn("src/se02/web/static/project." + ext, package.namelist())
                self.assertIn("tests/test_project_example.py", package.namelist())
                manifest = json.loads(package.read("MANIFEST.json"))
                self.assertEqual(set(package.namelist()), set(manifest["files"]) | {"MANIFEST.json"})
                self.assertEqual(manifest["version"], __version__)
                for name, metadata in manifest["files"].items():
                    data = package.read(name)
                    self.assertEqual(metadata["sha256"], hashlib.sha256(data).hexdigest(), name)
                    self.assertEqual(metadata["size"], len(data), name)
                package.extractall(checkout)

            env = {k: v for k, v in os.environ.items() if not k.startswith("SE02_")}
            env.update(PYTHONPATH=str(checkout / "src"), PYTHONUTF8="1", PYTHONNOUSERSITE="1")
            project = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_project_example.py"],
                cwd=checkout, env=env, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(project.returncode, 0, project.stderr)
            self.assertNotIn("Ran 0 tests", project.stderr)
            cases = [
                ("direct_pass", 0, "succeeded", 0), ("repair_pass", 0, "succeeded", 1),
                ("always_reject", 3, "needs_attention", 2), ("call_failure", 1, "failed", 0),
            ]
            for name, expected_exit, status, repairs in cases:
                with self.subTest(scenario=name):
                    proc = subprocess.run(
                        [sys.executable, "-B", "-m", "se02", "demo", "--scenario", name, "--json", "--quiet"],
                        cwd=checkout, env=env, encoding="utf-8", capture_output=True, timeout=30,
                    )
                    self.assertEqual(proc.returncode, expected_exit, proc.stderr)
                    payload = json.loads(proc.stdout)
                    state = payload["state"]
                    self.assertEqual((state["status"], state["repair_count"]), (status, repairs))
                    directory = Path(payload["run_dir"])
                    self.assertTrue(directory.is_relative_to(checkout.resolve()))
                    record = json.loads((directory / "run.json").read_text(encoding="utf-8"))
                    self.assertEqual(record["workflow_version"], manifest["version"])
                    self.assertEqual(record["run_id"], state["run_id"])
                    self.assertLessEqual(repairs, record["plan"]["max_repairs"])
                    inspected = subprocess.run(
                        [sys.executable, "-B", "-m", "se02", "inspect", str(directory), "--json"],
                        cwd=checkout, env=env, encoding="utf-8", capture_output=True, timeout=30,
                    )
                    self.assertEqual(inspected.returncode, 0, inspected.stderr + inspected.stdout)
                    report = json.loads(inspected.stdout)
                    self.assertEqual((report["status"], report["repair_count"]), (status, repairs))
                    self.assertEqual(report["workflow_version"], manifest["version"])
                    self.assertEqual(report["provider_attempts"], 0)
                    self.assertEqual(report["message_count"], len(state["message_refs"]))
                    self.assertNotIn("source", report)
