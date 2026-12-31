"""Project endpoints share the local server, model settings and one job slot."""

from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from se02.config import Settings
from se02.domain import ProviderError
from se02.projects.archive import digest
from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample
from se02.web.manager import ApiError, JobManager
from se02.web.server import make_server


def encode(raw):
    return b64encode(raw).decode("ascii")


def upload():
    return dict(archive=encode(sample()), sha256=digest(sample()), filename="订单.zip", files=list(DEMO_FILES),
                additions=[], task=DEMO_TASK, max_repairs=1)


class ProjectJobsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def manager(self, provider=ExampleProvider, **kwargs):
        server = JobManager(root=self.root, provider_factory=provider, **kwargs)
        self.addCleanup(server.close)
        return server

    def test_preview_does_not_store_or_invoke_and_jobs_restore_with_diff(self):
        seen = []

        class Spy(ExampleProvider):
            def complete(self, request):
                seen.append(request.role)
                self_check = json.dumps(request.context)
                if "README.md" in self_check or "swatch.bin" in self_check:
                    raise AssertionError("unselected file reached provider")
                return super().complete(request)

        worker = self.manager(Spy)
        before = worker.projects.preview({"archive": upload()["archive"]})
        self.assertEqual((before["count"], before["sha256"]), (7, digest(sample())))
        self.assertEqual(seen, [])
        self.assertEqual(worker.projects.history()["projects"], [])
        job = worker.submit_project(upload())["id"]
        worker.close()
        manager = self.manager()
        run = manager.projects.snapshot(job)
        self.assertEqual((run["status"], run["repairs"]), ("succeeded", 1))
        self.assertEqual(seen, ["analyst", "coder", "reviewer", "fixer", "reviewer"])
        self.assertEqual([x["path"] for x in run["files"]], list(DEMO_FILES))
        self.assertEqual(run["untouched"], 4)
        self.assertNotIn("def shipping_fee", json.dumps(run))
        for index, file in enumerate(run["files"]):
            item = manager.projects.diff(job, index)
            self.assertEqual(file["path"], item["path"])
            self.assertNotEqual(item["before"], item["after"])
            self.assertEqual(file["added"], item["added"])
            self.assertGreater(len(item["rows"]), 0)
        self.assertEqual(manager.projects.history()["projects"][0]["id"], job)
        with ZipFile(BytesIO(manager.projects.download(job))) as z:
            self.assertIn(b"member=member", z.read("shop/order.py"))
        self.assertEqual(manager.runs()["runs"], [])
        with self.assertRaises(ApiError):
            manager.projects.diff(job, -1)

    def test_bad_requests_do_not_create_jobs_or_invoke_providers(self):
        manager = self.manager()
        data = upload()
        for bad in (None, {}, {"example": True, **data}, data | {"model": "client_override"},
                    data | {"task": ""}, data | {"archive": ".."}, data | {"sha256": "0"*64},
                    data | {"files": ["../x.py"]}, data | {"additions": [".git/config"]},
                    data | {"filename": "../file.zip"}, data | {"max_repairs": True}, data | {"max_repairs": 3}):
            with self.subTest(case=str(bad)[:40]), self.assertRaises(ApiError):
                manager.submit_project(bad)
        self.assertEqual(manager.projects.history()["projects"], [])

    def test_no_live_provider_and_configured_secret_are_rejected(self):
        worker = self.manager(None)
        with self.assertRaises(ApiError):
            worker.submit_project(upload())
        locked = self.manager(settings=Settings(api_key="private-unit-input"))
        with self.assertRaises(ApiError):
            locked.submit_project(upload() | {"task": "private-unit-input"})
        with self.assertRaises(ApiError):
            locked.submit_project(upload() | {"additions": ["private-unit-input.py"]})

    def test_blocked_partial_candidate_can_be_inspected_but_not_downloaded(self):
        manager = self.manager()
        job = manager.submit_project(upload() | {"max_repairs": 0})["id"]
        manager.close()
        snapshot = manager.projects.snapshot(job)
        self.assertEqual(snapshot["status"], "needs_attention")
        self.assertTrue(manager.projects.diff(job, 0)["rows"])
        with self.assertRaises(ApiError) as caught:
            manager.projects.download(job)
        self.assertEqual(caught.exception.status, 409)

    def test_invalid_archive_or_delta_prevents_download(self):
        for name in ("project.zip", "delta.json"):
            manager = self.manager()
            job = manager.submit_project({"example": True})["id"]
            manager.close()
            folder = self.root / "projects" / job
            self.assertEqual(manager.projects.snapshot(job)["status"], "succeeded")
            (folder / name).write_bytes(b"modified")
            with self.assertRaises(ApiError):
                manager.projects.download(job)
            self.assertEqual(self.manager().projects.snapshot(job)["status"], "failed")

    def test_discard_checks_unexpected_files_before_removing_anything(self):
        manager = self.manager()
        job = manager.submit_project({"example": True})["id"]
        manager.close()
        folder = self.root / "projects" / job
        extra = folder / "notes.txt"
        extra.write_text("locally added", encoding="utf-8")
        with self.assertRaises(ApiError) as caught:
            manager.projects.discard(job)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(extra.read_text(encoding="utf-8"), "locally added")
        self.assertTrue(manager.projects.download(job))
        extra.unlink()
        self.assertEqual(manager.projects.discard(job), {"discarded": True})

    def test_preview_and_diff_verify_the_download_without_loading_it_into_memory(self):
        from unittest.mock import patch
        from se02.web import project_store

        manager = self.manager()
        job = manager.submit_project({"example": True})["id"]
        manager.close()
        with patch.object(project_store, "_read", wraps=project_store._read) as read:
            self.assertEqual(manager.projects.snapshot(job)["status"], "succeeded")
            self.assertEqual(manager.projects.diff(job, 0)["path"], DEMO_FILES[0])
            self.assertNotIn("project.zip", [call.args[0].name for call in read.call_args_list])
        package = self.root / "projects" / job / "project.zip"
        data = bytearray(package.read_bytes())
        data[-1] ^= 1
        package.write_bytes(data)
        self.assertEqual(manager.projects.snapshot(job)["status"], "failed")
        with self.assertRaises(ApiError):
            manager.projects.diff(job, 0)

    def test_model_failure_does_not_echo_details_or_allow_download(self):
        class Broken:
            def complete(self, request):
                raise ProviderError("private-provider-details")
        worker = self.manager(Broken)
        job = worker.submit_project(upload())["id"]
        worker.close()
        state = worker.projects.snapshot(job)
        self.assertEqual(state["status"], "failed")
        self.assertNotIn("private-provider-details", json.dumps(state))
        with self.assertRaises(ApiError):
            worker.projects.download(job)

    def test_project_and_single_file_runs_cannot_overlap(self):
        gate, entered = threading.Event(), threading.Event()

        class Slow(ExampleProvider):
            def complete(self, request):
                entered.set()
                gate.wait(5)
                return super().complete(request)
        worker = self.manager(Slow)
        ident = worker.submit_project(upload())["id"]
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(worker.projects.snapshot(ident)["steps"][0]["status"], "running")
            for attempt in (lambda: worker.submit({"mode": "mock"}),
                            lambda: worker.submit_project({"example": True}),
                            lambda: worker.projects.discard(ident)):
                with self.assertRaises(ApiError) as caught:
                    attempt()
                self.assertEqual(caught.exception.status, 409)
        finally:
            gate.set()
            worker.close()
        worker.projects.discard(ident)
        self.assertEqual(worker.projects.history()["projects"], [])
        self.assertFalse((self.root / "projects" / ident).exists())

    def test_unsafe_history_folder_does_not_follow_links(self):
        manager = self.manager()
        with self.assertRaises(ApiError):
            manager.projects.snapshot("../not-an-id")
        with self.assertRaises(ApiError):
            manager.projects.download("f" * 32)
        with self.assertRaises(ApiError):
            manager.projects.discard("..")

    def test_http_project_demo_preview_download_and_write_boundary(self):
        manager = self.manager(None)
        server = make_server("127.0.0.1", 0, manager)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        origin = "http://127.0.0.1:" + str(server.server_port)

        def fetch(path, body=None, host=origin):
            payload = None if body is None else json.dumps(body).encode()
            request = Request(origin + path, data=payload, headers={"Origin": host, "X-SE02-Request": "1",
                                                                    "Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=4) as reply:
                    return reply.read(), reply.headers
            except HTTPError as error:
                error.close()
                raise

        self.assertEqual(fetch("/api/projects/sample.zip")[0], sample())
        self.assertEqual(json.loads(fetch("/api/projects/preview", {"archive": encode(sample())})[0])["count"], 7)
        with self.assertRaises(HTTPError) as err:
            fetch("/api/projects", {"example": True}, host="https://invalid.example")
        self.assertEqual(err.exception.code, 403)
        job = json.loads(fetch("/api/projects", {"example": True})[0])["id"]
        url = "/api/projects/" + job
        for _ in range(100):
            view = json.loads(fetch(url)[0])
            if view["status"] not in ("pending", "running"):
                break
            time.sleep(.02)
        self.assertEqual(view["status"], "succeeded")
        self.assertTrue(json.loads(fetch(url + "/files/0")[0])["rows"])
        data, headers = fetch(url + "/download")
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertIn(".zip", headers["Content-Disposition"])
        self.assertEqual(view["download_sha256"], digest(data))
        self.assertEqual(len(json.loads(fetch("/api/projects")[0])["projects"]), 1)
        for endpoint in ("/files/9", "/files/-1", "/files/../", "/files/store.py", "/files/1?raw=1"):
            with self.assertRaises(HTTPError):
                fetch(url + endpoint)
        fetch(url + "/discard", {})
        with self.assertRaises(HTTPError):
            fetch(url)
