"""Direct selections use the same project agents, scope checks and deliverables as ZIPs."""

from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zipfile import ZipFile

from se02.config import Settings
from se02.projects.archive import digest
from se02.web.manager import ApiError, JobManager
from se02.web.server import make_server


def part(path, content):
    return {"path": path, "data": b64encode(content).decode("ascii")}


FIRST = part("计费.py", b"\xef\xbb\xbfdef fee(n):\r\n    return n\r\n")
SECOND = part("ui.js", b"export const cost = n => n;\n")


class DoubleValues:
    def __init__(self):
        self.seen = []

    def complete(self, request):
        self.seen.append(request)
        paths = list(request.context["files"])
        if request.role == "analyst":
            reply = {"summary": "两倍计费", "steps": [{"path": p, "action": "加倍"} for p in paths]}
        elif request.role == "coder":
            entries = []
            for p, text in request.context["files"].items():
                after = text.replace("return n", "return 2 * n").replace("=> n;", "=> 2 * n;")
                entries.append({"path": p, "reason": "计费翻倍", "edits": [{"before": text,
                                "after": after or "# Double values\n"}]})
            reply = {"summary": "计费翻倍", "changes": entries}
        else:
            reply = {"verdict": "pass", "summary": "一致", "issues": []}
        return json.dumps(reply)


class DirectSelectionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.agent = DoubleValues()
        self.manager = JobManager(root=self.root, provider_factory=lambda: self.agent,
                                  settings=Settings(api_key="local-unit-credential"))
        self.addCleanup(self.manager.close)
        self.jobs = self.manager.projects

    def request(self, parts, selected, new=None):
        preview = self.jobs.preview({"uploads": parts})
        return dict(uploads=parts, sha256=preview["sha256"], files=selected, task="计费翻倍",
                    additions=new or [], max_repairs=1)

    def test_single_file_preview_reuses_the_existing_workflow_and_preserves_bytes(self):
        body = self.request([FIRST], ["计费.py"])
        self.assertEqual(self.jobs.history()["projects"], [])
        self.assertFalse(self.agent.seen)
        job = self.manager.submit_project(body)["id"]
        self.manager.close()
        row = self.jobs.snapshot(job)
        self.assertEqual((row["source_kind"], row["filename"], row["status"]), ("single", "计费.py", "succeeded"))
        self.assertEqual([r.role for r in self.agent.seen], ["analyst", "coder", "reviewer"])
        with ZipFile(BytesIO(self.jobs.download(job))) as z:
            self.assertEqual(z.namelist(), ["计费.py"])
            self.assertEqual(z.read("计费.py"), b"\xef\xbb\xbfdef fee(n):\r\n    return 2 * n\r\n")
        self.assertEqual(self.jobs.diff(job, 0)["before"], "def fee(n):\r\n    return n\r\n")

    def test_multiple_files_share_one_plan_and_private_extras_never_reach_model(self):
        parts = [FIRST, SECOND, part("assets/logo.bin", b"\xff\x01"), part(".env", b"PRIVATE_NOTE=stay-local")]
        job = self.manager.submit_project(self.request(parts, ["计费.py", "ui.js"]))["id"]
        self.manager.close()
        row = self.jobs.snapshot(job)
        self.assertEqual((row["source_kind"], row["selected"], row["untouched"]), ("multiple", 2, 2))
        self.assertEqual(row["count"], 4)
        self.assertEqual(len(self.agent.seen), 3)
        for request in self.agent.seen:
            self.assertEqual(set(request.context["files"]), {"计费.py", "ui.js"})
            self.assertNotIn("stay-local", str(request.context))
            self.assertNotIn("logo.bin", str(request.context))
        with ZipFile(BytesIO(self.jobs.download(job))) as z:
            self.assertEqual(z.namelist(), [f["path"] for f in parts])
            self.assertEqual(z.read("assets/logo.bin"), b"\xff\x01")
            self.assertEqual(z.read(".env"), b"PRIVATE_NOTE=stay-local")
            self.assertEqual(z.read("ui.js"), b"export const cost = n => 2 * n;\n")

    def test_single_upload_can_request_an_additional_file(self):
        job = self.manager.submit_project(self.request([SECOND], ["ui.js"], ["docs/README.md"]))["id"]
        self.manager.close()
        self.assertEqual([f["kind"] for f in self.jobs.snapshot(job)["files"]], ["modified", "added"])
        with ZipFile(BytesIO(self.jobs.download(job))) as z:
            self.assertEqual(z.read("docs/README.md"), b"# Double values\n")

    def test_rejects_mixed_inputs_paths_dupes_and_invalid_content_before_any_call(self):
        for parts in (None, {}, [], [1], [FIRST, FIRST], [SECOND, part("UI.js", b"")],
                      [part("a", b"a"), part("a/x.py", b"")], [part("../x.py", b"")],
                      [part("x\\z.py", b"")], [part("a.zip", b"")], [FIRST, part("b.ZIP", b"x")],
                      [part("x.py", b"local-unit-credential")], [part("local-unit-credential.py", b"")],
                      [part("C:/tmp.py", b"")], [part("a/\ud800.py", b"")], [part("bad\x00.py", b"")],
                      [dict(path="x.py", data=[])], [dict(path=1, data="")],
                      [FIRST | {"extra": True}], [FIRST | {"data": "!!badbase64!!"}]):
            with self.subTest(case=repr(parts)[:60]), self.assertRaises(ApiError) as caught:
                self.jobs.preview({"uploads": parts})
            self.assertEqual(caught.exception.status, 400)
        for body in ({"archive": "", "uploads": [FIRST]}, {"uploads": [FIRST], "filename": "other"}):
            with self.assertRaises(ApiError):
                self.jobs.preview(body)
        self.assertFalse(self.agent.seen)

    def test_digest_binds_names_bytes_and_order_and_the_server_rechecks_scope(self):
        good = self.request([FIRST, SECOND], ["计费.py"])
        for bad in (good | {"archive": "", "filename": "other.zip"},
                    good | {"files": ["hidden.py"]},
                    good | {"uploads": [SECOND, FIRST]},
                    good | {"uploads": [FIRST, SECOND | {"path": "renamed.js"}]},
                    good | {"uploads": [FIRST, part("ui.js", b"changed")]}):
            with self.assertRaises(ApiError):
                self.manager.submit_project(bad)
        with patch("se02.projects.archive.MAX_ARCHIVE", 4), self.assertRaises(ApiError):
            self.jobs.preview({"uploads": [part("a.py", b"123"), part("b.py", b"456")]})
        with self.assertRaises(ApiError):
            self.manager.submit_project(self.request([part(".env", b"xyz")], [".env"]))
        self.assertEqual(self.jobs.history()["projects"], [])
        self.assertFalse(self.agent.seen)

    def test_only_approved_files_can_be_downloaded_and_the_browser_gets_exact_bytes(self):
        server = make_server("127.0.0.1", 0, self.manager)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        origin = "http://127.0.0.1:" + str(server.server_port)

        def fetch(path, body=None):
            data = None if body is None else json.dumps(body).encode()
            request = Request(origin + "/api/projects" + path, data=data,
                              headers={"Origin": origin, "X-SE02-Request": "1", "Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=5) as reply:
                    payload = reply.read()
                    if reply.headers.get_content_type() == "application/json":
                        return json.loads(payload)
                    return payload, reply.headers
            except HTTPError as exc:
                exc.close()
                raise

        parts = [FIRST, SECOND, part("assets/logo.bin", b"\x00\x01")]
        preview = fetch("/preview", {"uploads": parts})
        self.assertEqual(preview["source_kind"], "multiple")
        result = fetch("", dict(uploads=parts, files=["计费.py", "ui.js"], task="翻倍", additions=[],
                                max_repairs=1, sha256=preview["sha256"]))
        self.manager.close()
        prefix = "/" + result["id"]
        self.assertEqual(fetch(prefix)["status"], "succeeded")
        bundle, _ = fetch(prefix + "/download")
        with ZipFile(BytesIO(bundle)) as archive:
            for index, name in enumerate(("计费.py", "ui.js")):
                data, headers = fetch(prefix + f"/files/{index}/download")
                self.assertEqual(data, archive.read(name))
                self.assertEqual(digest(data), headers["X-Content-SHA256"])
                self.assertEqual(headers.get_content_type(), "application/octet-stream")
                self.assertIn("filename*=UTF-8''" + quote(name), headers["Content-Disposition"])
        for index in ("2", "-1", "ui.js", "../0"):
            with self.assertRaises(HTTPError) as err:
                fetch(prefix + f"/files/{index}/download")
            self.assertEqual(err.exception.code, 404)
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        name, data = restored.projects.download_file(result["id"], 0)
        self.assertEqual((name, data[:3]), ("计费.py", b"\xef\xbb\xbf"))
        (self.root / "projects" / result["id"] / "project.zip").write_bytes(b"other")
        with self.assertRaises(HTTPError) as err:
            fetch(prefix + "/files/0/download")
        self.assertEqual(err.exception.code, 409)

    def test_unapproved_or_unchanged_files_are_never_available_for_download(self):
        from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample
        manager = JobManager(root=self.root, provider_factory=ExampleProvider)
        self.addCleanup(manager.close)
        body = {"archive": b64encode(sample()).decode(), "filename": "old.zip", "sha256": digest(sample()),
                "task": DEMO_TASK, "files": list(DEMO_FILES), "additions": [], "max_repairs": 0}
        job = manager.submit_project(body)["id"]
        manager.close()
        self.assertEqual(manager.projects.snapshot(job)["status"], "needs_attention")
        self.assertTrue(manager.projects.diff(job, 0)["rows"])
        with self.assertRaises(ApiError) as err:
            manager.projects.download_file(job, 0)
        self.assertEqual(err.exception.status, 409)
