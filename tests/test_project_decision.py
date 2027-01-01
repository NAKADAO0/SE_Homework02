"""Approval is version-bound, single-use and never persists with a project."""

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from se02.projects.example import sample_acceptance
from se02.web.manager import JobManager
from se02.web.server import make_server


class ProjectDecisionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = JobManager(root=self.root)
        self.addCleanup(self.manager.close)
        server = make_server("127.0.0.1", 0, self.manager)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.origin = f"http://127.0.0.1:{server.server_port}"

    def request(self, path="", body=None, *, origin=None, error=None):
        request = Request(self.origin + "/api/projects" + path,
                          data=json.dumps(body).encode() if body is not None else None,
                          headers={"Origin": origin or self.origin, "X-SE02-Request": "1",
                                   "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=4) as response:
                self.assertIsNone(error)
                return json.load(response)
        except HTTPError as caught:
            caught.close()
            self.assertEqual(caught.code, error)

    def wait(self, path, pending=False):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            item = self.request(path)
            if bool(item.get("pending_decision")) == pending and (
                    pending or item["status"] not in {"pending", "running"}):
                return item
            time.sleep(.02)
        self.fail("No decision or final state")

    def test_approval_preview_replay_and_final_release(self):
        path = "/" + self.request(body=dict(example=True, rule="ask"))["id"]
        waiting = self.wait(path, True)
        approval = waiting["pending_decision"]
        self.assertEqual(approval["version"], 1)
        self.assertTrue(0 < approval["seconds_left"] <= 300)
        self.assertEqual(waiting["steps"][-1]["route"]["target"], "ask")
        self.assertEqual(approval["report"]["targets"], ["shop/order.py"])
        self.assertEqual(len(approval["report"]["changes"]), 3)
        self.assertEqual(self.request(path)["pending_decision"]["ticket"], approval["ticket"])
        self.assertNotIn(approval["ticket"], str(self.request()))
        self.assertNotIn(approval["ticket"], next(self.root.rglob("state.json")).read_text("utf-8"))
        self.request(path + "/download", error=409)
        decision = path + "/decision"
        body = dict(ticket=approval["ticket"], choice="repair")
        self.request(decision, body, origin="https://invalid.example", error=403)
        self.request(decision, body | {"ticket": "expired"}, error=400)
        self.request(decision, body | {"choice": "approve"}, error=400)
        self.request(decision, body | {"targets": ["README.md"]}, error=400)
        self.request(decision, body)
        self.request(decision, body, error=400)
        final = self.wait(path)
        self.assertEqual(final["steps"][2]["route"]["reason"], "approved")
        self.assertEqual(final["status"], "succeeded")
        self.assertNotIn("pending_decision", final)
        self.assertNotIn(approval["ticket"], next(self.root.rglob("state.json")).read_text("utf-8"))

    def test_decline_timeout_and_close_keep_the_draft_unreleased(self):
        for reason in ("declined", "timeout", "shutdown"):
            if reason == "timeout":
                self.manager.projects.decisions.timeout = .01
            else:
                self.manager.projects.decisions.timeout = 300
            path = "/" + self.request(body=dict(example=True, rule="ask"))["id"]
            if reason != "timeout":
                waiting = self.wait(path, True)
                if reason == "declined":
                    self.request(path + "/decision",
                                 dict(ticket=waiting["pending_decision"]["ticket"], choice="manual"))
                else:
                    self.manager.close()
            row = self.wait(path)
            self.assertEqual(row["steps"][-1]["route"]["reason"], "declined" if reason == "declined" else "timeout")
            self.assertEqual((row["status"], row["repairs"], len(row["files"])), ("needs_attention", 0, 3))
            self.request(path + "/download", error=409)
            self.assertTrue(self.request(path + "/files/0")["rows"])

    def test_configuration_checked_before_creating_a_job(self):
        self.assertEqual(self.request()["sample_acceptance"], json.loads(sample_acceptance()))
        for bad in (dict(rule="bogus"), dict(rule=1), dict(change_request="覆盖样例")):
            self.request(body=dict(example=True, **bad), error=400)
        self.assertFalse(self.request()["projects"])
