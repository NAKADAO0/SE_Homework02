"""Run the optional acceptance entry point against a loopback HTTP service."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from http_fixture import completion, http_service
from se02.providers import MockProvider, ProviderRequest

PROJECT = Path(__file__).resolve().parents[1]
CREDENTIAL = "acceptance-fixture-key"


def respond(record):
    request = ProviderRequest.from_dict(json.loads(record["body"]["messages"][1]["content"]))
    return {"body": completion(MockProvider("repair_pass").complete(request))}


class LiveAcceptanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def invoke(self, *args, **settings):
        env = {k: v for k, v in os.environ.items() if not k.startswith("SE02_")}
        env.update(settings, PYTHONPATH=str(PROJECT / "src"), PYTHONUTF8="1")
        result = subprocess.run(
            [sys.executable, str(PROJECT / "examples/live_acceptance.py"), *args],
            cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertNotIn(CREDENTIAL, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_missing_settings_explain_how_to_configure_without_creating_a_run(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 2)
        self.assertIn("SE02_API_KEY", result.stderr)
        self.assertIn("--config", result.stderr)
        self.assertFalse((self.root / "runs").exists())

    def test_toml_and_environment_drive_repair_and_evidence(self):
        with http_service(responder=respond) as (base, requests):
            (self.root / "test.toml").write_text(
                f'base_url = "{base}"\nmodel = "from-file"\noutput_dir = "results"\nmax_repairs = 1\n',
                encoding="utf-8",
            )
            result = self.invoke("--config", "test.toml", "--evidence", "copy",
                                 SE02_API_KEY=CREDENTIAL, SE02_MODEL="override")
        self.assertEqual(result.returncode, 0, result.stderr)
        metadata = json.loads(result.stdout)
        self.assertEqual(metadata["status"], "succeeded")
        self.assertEqual(metadata["repair_count"], 1)
        self.assertEqual(len(requests), 4)
        for record in requests:
            self.assertEqual(record["body"]["model"], "override")
            self.assertEqual(record["body"]["reasoning_effort"], "low")
        run = self.root / "results" / metadata["run_id"]
        self.assertEqual((self.root / "copy/state.json").read_bytes(), (run / "state.json").read_bytes())
        self.assertEqual(json.loads((self.root / "copy/acceptance.json").read_text("utf-8")), metadata)
        for path in (self.root / "copy").rglob("*"):
            if path.is_file():
                self.assertNotIn(CREDENTIAL.encode(), path.read_bytes())

    def test_http_planning_sends_the_same_criteria_to_each_downstream_role(self):
        with http_service(responder=respond) as (base, requests):
            result = self.invoke("--with-analyst", "--evidence", "planned", SE02_BASE_URL=base,
                                 SE02_API_KEY=CREDENTIAL, SE02_MODEL="fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        contexts = [json.loads(row["body"]["messages"][1]["content"]) for row in requests]
        self.assertEqual([x["role"] for x in contexts], ["analyst", "coder", "reviewer", "fixer", "reviewer"])
        self.assertNotIn("criteria", contexts[0])
        criteria = json.loads((self.root / "planned/criteria.json").read_text("utf-8"))
        self.assertTrue(all(x["criteria"] == criteria for x in contexts[1:]))
        self.assertTrue((self.root / "planned/acceptance.json").is_file())
        self.assertEqual(contexts[3]["review"]["assessments"][1]["issue_id"], "EMPTY_SUM")

    def test_injected_defect_skips_model_generation_and_respects_zero_budget(self):
        with http_service(responder=respond) as (base, requests):
            result = self.invoke("--inject-defect", SE02_BASE_URL=base, SE02_API_KEY=CREDENTIAL,
                                 SE02_MODEL="fixture", SE02_MAX_REPAIRS="0")
        self.assertEqual(result.returncode, 3, result.stderr)
        metadata = json.loads(result.stdout)
        self.assertEqual(metadata["initial_code"], "known-defect-fixture")
        self.assertEqual(metadata["status"], "needs_attention")
        self.assertEqual(metadata["repair_count"], 0)
        self.assertFalse(metadata["generated_code_executed"])
        self.assertEqual(len(requests), 1)
        self.assertEqual(json.loads(requests[0]["body"]["messages"][1]["content"])["role"], "reviewer")

    def test_invalid_inputs_are_rejected_before_http_or_storage(self):
        (self.root / "task.txt").write_text("explain " + CREDENTIAL, encoding="utf-8")
        with http_service(responder=respond) as (base, requests):
            for args, settings in [
                (["--task", "task.txt"], {}),
                (["--task", "missing.txt"], {}),
                (["--evidence", "."], {}),
                ([], {"SE02_PROVIDER": "mock"}),
                ([], {"SE02_MODEL": CREDENTIAL}),
            ]:
                with self.subTest(args=args, setting=list(settings)):
                    env = dict(SE02_BASE_URL=base, SE02_API_KEY=CREDENTIAL, SE02_MODEL="fixture")
                    result = self.invoke(*args, **(env | settings))
                    self.assertEqual(result.returncode, 2)
        self.assertEqual(requests, [])
        self.assertFalse((self.root / "runs").exists())
