"""CLI and web choose registered roles by name and retain trace data after restart."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from se02.agents import ReviewRegistry
from se02.cli import main
from se02.domain.graph import template
from se02.domain.parallel import AgentSpec
from se02.providers.mock import GOOD_CODE
from se02.web.manager import ApiError, JobManager


class ParallelEntryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            status = main([str(arg) for arg in args])
        return status, json.loads(buf.getvalue())

    def test_select_and_inspect_roles_via_cli(self):
        status, result = self.cli("demo", "--json", "--quiet", "--output-dir", self.root,
                                  "--parallel-agent", "signature", "--parallel-agent", "complexity")
        self.assertEqual(status, 0)
        self.assertEqual([x["role"] for x in result["parallel"]["branches"]],
                         ["reviewer", "signature", "complexity"])
        status, data = self.cli("inspect", result["run_dir"], "--json")
        self.assertEqual(status, 0)
        panel = data["versions"][0]["parallel"]
        self.assertEqual(panel, result["parallel"])
        self.assertTrue(all(b["elapsed_ms"] >= 0 for b in panel["branches"]))
        self.assertNotIn(GOOD_CODE.strip(), json.dumps(data))

    def test_cli_rejects_unregistered_or_incompatible_selections(self):
        file = self.root / "plan.json"
        file.write_text(json.dumps(template(parallel_agents=("complexity",)).to_dict()), "utf8")
        for extra in (("--parallel-agent", "absent"), ("--parallel-agent", "signature", "--graph", file)):
            status, data = self.cli("demo", "--json", "--quiet", "--output-dir", self.root, *extra)
            self.assertEqual(status, 2)
            self.assertIn("error", data)
        self.assertEqual(list(self.root.iterdir()), [file])

    def test_web_discovers_custom_manifest_and_validates_references_on_restore(self):
        class Counts:
            role = "counts"
            spec = AgentSpec(role=role, label="行计数", description="记录首行位置。")

            def run(self, ctx):
                return ctx.result(self.role, "第一个函数", lines=(1,))

        manager = JobManager(root=self.root, registry=ReviewRegistry({"counts": Counts()}))
        self.addCleanup(manager.close)
        graph = template(parallel_agents=("counts",), analyst="after", limit=1).to_dict()
        self.assertIn(Counts.spec.to_dict(), manager.catalog()["agents"])
        self.assertEqual(manager.preview({"graph": graph})["graph"], graph)
        job = manager.submit({"mode": "mock", "scenario": "repair_pass", "graph": graph})
        manager.close()
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        saved = restored.snapshot(job["id"])
        self.assertEqual(saved["status"], "succeeded", saved.get("error"))
        self.assertEqual(saved["plan"]["parallel_agents"], [Counts.spec.to_dict()])
        self.assertEqual(len(saved["panels"]), 2)
        branch = saved["panels"][0]["branches"][-1]
        self.assertEqual((branch["role"], branch["label"], branch["summary"], branch["lines"]),
                         ("counts", "行计数", "第一个函数", [1]))
        self.assertEqual(restored.download(job["id"]), GOOD_CODE.encode())
        with self.assertRaises(ApiError):
            restored.submit({"mode": "mock", "graph": graph})
        target = next((self.root / "artifacts" / job["id"]).glob("*/parallel/v2.json"))
        target.write_text("{}", encoding="utf-8")
        with self.assertRaises(ApiError):
            restored.download(job["id"])

    def test_web_cannot_install_roles_or_set_provider_fields(self):
        manager = JobManager(root=self.root)
        self.addCleanup(manager.close)
        for selection in (["reviewer"], ["unknown"], ["complexity", "complexity"], ["signature.path"],
                          [{"module": "os"}], "complexity"):
            graph = dict(template().to_dict(), parallel_agents=selection)
            with self.subTest(selection=selection):
                with self.assertRaises(ApiError):
                    manager.submit({"mode": "mock", "graph": graph})
                with self.assertRaises(ApiError):
                    manager.preview({"graph": graph})
        with self.assertRaises(ApiError):
            manager.submit({"mode": "mock", "review_specs": [dict(role="addon", module="x")]})
        self.assertEqual(manager.runs()["runs"], [])
