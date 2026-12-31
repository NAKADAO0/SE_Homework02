"""User input and provider setup shared by the shell and browser."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from se02.cli import main
from se02.config import Settings, load_config
from se02.domain import ValidationError
from se02.providers import HttpProvider
from se02.web.manager import ApiError, JobManager


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_cli_and_web_reject_a_credential_in_the_task_before_queuing_it(self):
        secret = "local-credential-example"
        task_text = "review " + secret
        task = self.root / "task.txt"
        task.write_text(task_text, encoding="utf-8")
        output = StringIO()
        with patch.dict("os.environ", {"SE02_API_KEY": secret}, clear=True), \
                redirect_stdout(output), redirect_stderr(StringIO()):
            status = main(["run", "--task", str(task), "--provider", "mock",
                           "--output-dir", str(self.root / "cli"), "--json"])
        self.assertEqual(status, 2)
        self.assertNotIn(secret, output.getvalue())
        self.assertIn("credential", json.loads(output.getvalue())["error"])
        self.assertFalse((self.root / "cli").exists())
        manager = JobManager(root=self.root / "web", settings=Settings(api_key=secret))
        self.addCleanup(manager.close)
        with self.assertRaises(ApiError):
            manager.submit({"task": task_text})
        self.assertEqual(manager.runs(), {"runs": []})

    def test_cli_and_web_construct_the_same_live_transport(self):
        settings = {"SE02_BASE_URL": "https://gateway.example.test/v1/", "SE02_MODEL": "fixture",
                    "SE02_API_KEY": "fixture-key", "SE02_MAX_RETRIES": "2",
                    "SE02_TIMEOUT": "3.5", "SE02_RETRY_DELAY": "0.125"}
        task = self.root / "task.txt"
        task.write_text("implement total", encoding="utf-8")
        with patch.dict("os.environ", settings, clear=True), patch("se02.providers.HttpProvider") as build:
            # Do not let the mock reach a model or the filesystem workflow.
            build.side_effect = ValidationError("test stop")
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["run", "--task", str(task), "--json"]), 2)
            with self.assertRaisesRegex(ValidationError, "test stop"):
                JobManager(settings=load_config(), root=self.root / "web")
        self.assertEqual(build.call_count, 2)
        self.assertEqual(build.call_args_list[0].kwargs, build.call_args_list[1].kwargs)
        self.assertEqual(build.call_args.kwargs["timeout"], 3.5)
        self.assertEqual(build.call_args.kwargs["retry_delay"], 0.125)

    def test_settings_and_direct_http_provider_agree_on_invalid_endpoints(self):
        for endpoint in ("https://example.test:0", "https://example.test/bad path",
                         "https://@example.test", "https://example.test/\n"):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValidationError):
                    load_config({"base_url": endpoint}, environ={})
                with self.assertRaises(ValidationError):
                    HttpProvider(base_url=endpoint, api_key="fixture", model="fixture")

    def test_env_numeric_conversion_happens_after_cli_override(self):
        cfg = load_config({"timeout": 4.5}, environ={"SE02_TIMEOUT": "stale"})
        self.assertEqual(cfg.timeout, 4.5)
        with self.assertRaises(ValidationError):
            load_config(environ={"SE02_TIMEOUT": "stale"})

    def test_config_error_never_echoes_a_value(self):
        with self.assertRaises(ValidationError) as error:
            load_config({"base_url": "https://user:example-password@fixture.test"}, environ={})
        self.assertNotIn("example-password", str(error.exception))
