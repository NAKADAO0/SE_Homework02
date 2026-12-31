"""The web designer and every submitted graph use the same validated plan."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

from se02.config import Settings
from se02.domain.graph import template
from se02.providers import MockProvider
from se02.providers.mock import BAD_CODE, GOOD_CODE
from se02.web.manager import ApiError, JobManager


class DesignerTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.provider = Mock(wraps=MockProvider("repair_pass"))
        self.settings = Settings(api_key="sensitive-unittest-value")
        self.start()

    def start(self):
        self.manager = JobManager(root=self.root, provider_factory=lambda: self.provider, settings=self.settings)
        self.addCleanup(self.manager.close)

    def wait(self, ident, *, version=0):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            item = self.manager.snapshot(ident)
            if (version and (item.get("pending_decision") or {}).get("version") == version
                    or not version and item["status"] not in ("running", "pending")):
                return item
            time.sleep(.025)
        self.fail(f"run did not reach expected state, got {item['status']}")

    def test_validate_graph_without_running_it_or_persisting_content(self):
        compiled = self.manager.preview({"template": {"entry": "task", "analyst": "after", "limit": 1}})
        self.assertEqual(compiled["intro"], ["coder", "analyst"])
        self.assertTrue(compiled["can_amend"])
        self.assertEqual(compiled["max_calls"], 5)
        self.assertEqual(self.manager.preview({"graph": compiled["graph"]}), compiled)
        for value in (None, {}, {"graph": []}, {"template": {"model": "x"}},
                      {"template": {}, "task": "text"}, {"template": {"limit": False}}):
            with self.subTest(value=value), self.assertRaises(ApiError):
                self.manager.preview(value)
        self.provider.complete.assert_not_called()
        self.assertEqual(self.manager.runs()["runs"], [])

    def test_graph_is_the_single_source_of_configuration(self):
        graph = template(analyst="after", limit=1, rule="unmet").to_dict()
        for bad in [{"graph": graph, "max_repairs": 2}, {"graph": graph, "with_analyst": False},
                    {"graph": graph, "with_analyst": 1}, {"graph": graph, "max_repairs": True},
                    {"graph": graph, "compare": True}, {"graph": graph, "mode": "http", "task": " "},
                    {"graph": {"nodes": []}}, {"graph": None}, {"change_request": "change"},
                    {"graph": graph, "change_request": "change"},
                    {"graph": template(entry="upload").to_dict()},
                    {"graph": graph, "source": "pass", "filename": "file.py"},
                    {"graph": graph, "mode": "http", "task": "x", "change_request": "sensitive-unittest-value"}]:
            with self.subTest(keys=bad.keys()), self.assertRaises(ApiError) as raised:
                self.manager.submit(bad)
            self.assertNotIn("sensitive-unittest-value", str(raised.exception))
        self.assertEqual(self.manager.runs()["runs"], [])
        self.provider.complete.assert_not_called()

    def test_online_task_change_is_visible_only_after_coding_and_survives_reload(self):
        graph = template(analyst="after", limit=1).to_dict()
        change = "空列表的结果为 0。"
        job = self.manager.submit({"mode": "http", "task": "实现 total(values)。",
                                   "graph": graph, "change_request": change})
        ident = job["id"]
        saved = self.wait(ident)
        self.assertEqual(saved["status"], "succeeded", saved["error"])
        self.assertEqual(saved["inspection"]["decisions"][0]["target"], "fixer")
        self.assertEqual(saved["graph"], saved["plan"]["graph"])
        self.assertEqual(saved["graph"], graph)
        self.assertEqual(saved["change_request"], change)
        calls = [v.args[0] for v in self.provider.complete.call_args_list]
        self.assertEqual([r.role for r in calls], ["coder", "analyst", "reviewer", "fixer", "reviewer"])
        self.assertNotIn(change, calls[0].task.description)
        self.assertTrue(all(change in r.task.description for r in calls[1:]))
        self.manager.close()
        self.start()
        restored = self.manager.snapshot(ident)
        for key in ("status", "graph", "change_request", "plan", "inspection", "messages", "events", "versions"):
            self.assertEqual(restored[key], saved[key])
        self.assertEqual(self.manager.download(ident), GOOD_CODE.encode())
        self.manager.close()
        path = self.root / "ui_metadata" / (ident + ".json")
        meta = json.loads(path.read_text("utf8"))
        meta["change_request"] = "不相关的新说明"
        path.write_text(json.dumps(meta), "utf8")
        self.start()
        self.assertEqual(self.manager.snapshot(ident)["status"], "failed")
        with self.assertRaises(ApiError):
            self.manager.download(ident)

    def test_ticket_is_valid_only_for_one_rejected_version_in_one_job(self):
        graph = template(rule="ask", limit=2).to_dict()
        ident = self.manager.submit({"scenario": "always_reject", "graph": graph})["id"]
        pending = self.wait(ident, version=1)["pending_decision"]
        self.assertIn("EMPTY_SUM", json.dumps(pending))
        self.assertGreater(pending["seconds_left"], 0)
        choose = dict(decide=ident, ticket=pending["ticket"], choice="repair")
        for override in (dict(choice="done"), dict(ticket="stale"), dict(decide="wrong"),
                         dict(model="x"), dict(choice="timeout")):
            with self.assertRaises(ApiError):
                self.manager.submit(choose | override)
        with self.assertRaises(ApiError):
            self.manager.download(ident)

        def compete(_):
            try:
                return self.manager.submit(choose)["id"]
            except ApiError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(compete, range(2)), [ident, None])
        again = self.wait(ident, version=2)["pending_decision"]
        self.assertNotEqual(again["ticket"], pending["ticket"])
        with self.assertRaises(ApiError):
            self.manager.submit(choose)
        self.manager.submit(dict(decide=ident, ticket=again["ticket"], choice="manual"))
        result = self.wait(ident)
        self.assertEqual((result["status"], result["repair_count"]), ("needs_attention", 1))
        self.assertEqual([row["reason"] for row in result["inspection"]["decisions"]], ["approved", "declined"])
        self.assertNotIn(pending["ticket"], json.dumps(result))
        with self.assertRaises(ApiError):
            self.manager.download(ident)

    def test_timeout_and_shutdown_leave_review_for_manual_handling(self):
        graph = template(rule="ask").to_dict()
        self.manager.decisions.timeout = .06
        ident = self.manager.submit({"mode": "http", "task": "实现 total", "graph": graph})["id"]
        result = self.wait(ident)
        self.assertEqual(result["status"], "needs_attention")
        self.assertEqual(result["inspection"]["decisions"][-1]["reason"], "timeout")
        self.assertEqual(self.provider.complete.call_count, 3)
        self.manager.decisions.timeout = 90
        active = self.manager.submit({"mode": "http", "task": "实现 total", "graph": graph})["id"]
        self.wait(active, version=1)
        self.manager.close()
        self.assertEqual(self.manager.snapshot(active)["status"], "needs_attention")
        self.assertEqual(self.provider.complete.call_count, 6)

    def test_approval_and_recovery_preserve_exact_completed_roles(self):
        graph = template(rule="ask").to_dict()
        ident = self.manager.submit({"scenario": "repair_failure", "graph": graph})["id"]
        waiting = self.wait(ident, version=1)
        self.manager.submit({"decide": ident, "ticket": waiting["pending_decision"]["ticket"], "choice": "repair"})
        failed = self.wait(ident)
        self.assertTrue(failed["can_resume"])
        new = self.manager.submit({"resume": ident})["id"]
        retried = self.wait(new)
        self.assertEqual(retried["status"], "succeeded")
        self.assertEqual(retried["graph"], graph)
        self.assertEqual(retried["inspection"]["reused_nodes"], ["analyst", "coder", "review_0"])
        self.assertEqual(self.manager.snapshot(ident)["status"], "failed")

    def test_upload_and_graph_must_match(self):
        graph = template(entry="upload", analyst="after").to_dict()
        job = self.manager.submit({"source": BAD_CODE, "filename": "total.py", "task": "实现 total", "graph": graph})
        result = self.wait(job["id"])
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["versions"][0]["source"], BAD_CODE)
        self.assertEqual([v.args[0].role for v in self.provider.complete.call_args_list],
                         ["analyst", "reviewer", "fixer", "reviewer"])


if __name__ == "__main__":
    unittest.main()
