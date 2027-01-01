"""Independent checks are private and are required to release a project."""

from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from se02.config import Settings
from se02.projects.archive import ProjectZip, digest, selection
from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample
from se02.projects.workflow import ProjectWorkflow
from se02.web.errors import ApiError
from se02.web.projects import ProjectJobs

from test_project_web import upload


def cases(expected=100):
    return json.dumps({"targets": [{"path": "shop/order.py", "function": "order_total", "cases": [
        {"id": "PRIVATE_HOLDOUT", "args": [100], "expected": expected},
        {"id": "unpublished", "args": [76321], "kwargs": {"member": True}, "expected": 76321},
    ]}]})


class BoundaryError(ExampleProvider):
    """Valid signatures, but a strict comparison silently overcharges at 100."""
    def complete(self, request):
        answer = super().complete(request)
        if request.role == "coder":
            return answer.replace("amount >= 100", "amount > 100")
        return answer


class ProjectGateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.jobs = ProjectJobs(self.root, Settings())

    def run_job(self, data, provider=ExampleProvider):
        ident, execute = self.jobs.prepare(data, provider)
        execute()
        return self.jobs.snapshot(ident)

    def test_boundary_error_prevents_export_despite_model_pass(self):
        row = self.run_job(upload() | {"acceptance": cases()}, BoundaryError)
        self.assertEqual(row["status"], "needs_attention", row["summary"])
        final = row["steps"][-1]
        self.assertEqual(final["model_verdict"], "pass")
        self.assertEqual(final["acceptance"]["passed"], 1)
        self.assertEqual(final["acceptance"]["cases"][0]["actual"], 108)
        self.assertEqual(final["status"], "revise")
        self.assertEqual(self.jobs.diff(row["id"], 0)["path"], "shop/shipping.py")
        self.assertFalse((self.root / row["id"] / "project.zip").exists())
        for download in (lambda: self.jobs.download(row["id"]), lambda: self.jobs.download_file(row["id"], 0)):
            with self.assertRaises(ApiError):
                download()

    def test_only_redacted_hints_reach_the_fixer(self):
        calls = []

        class Spy(ExampleProvider):
            def complete(self, request):
                calls.append(request)
                return super().complete(request)

        scope = selection(ProjectZip.read(sample()), list(DEMO_FILES), [])
        result = ProjectWorkflow(Spy()).run(DEMO_TASK, scope, acceptance=cases())
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.steps[-1]["acceptance"]["passed"], 2)
        self.assertIn("验收", str(calls[3].context["issues"]))
        for req in calls:
            body = json.dumps(req.context, ensure_ascii=False)
            for marker in ("PRIVATE_HOLDOUT", "unpublished", "76321", "actual_json", "suite_sha256"):
                self.assertNotIn(marker, body)
        self.assertTrue(any("member=member" in r.context["files"]["shop/order.py"] for r in calls))

    def test_download_rechecks_the_exact_bytes_against_the_private_suite(self):
        row = self.run_job(upload() | {"acceptance": cases()})
        ident = row["id"]
        self.assertEqual(row["status"], "succeeded", row["summary"])
        self.assertEqual(self.jobs.download(ident), ProjectJobs(self.root, Settings()).download(ident))
        folder = self.root / ident
        bundle = folder / "project.zip"
        with ZipFile(bundle) as original:
            files = {name: original.read(name) for name in original.namelist()}
        fees = "shop/shipping.py"
        files[fees] = files[fees].replace(b">= 100", b"> 100")
        bad = BytesIO()
        with ZipFile(bad, "w") as output:
            for name, data in files.items():
                output.writestr(name, data)
        bundle.write_bytes(bad.getvalue())
        row.update(download_sha256=digest(bad.getvalue()), download_size=len(bad.getvalue()))
        self.jobs.save(row)
        with self.assertRaises(ApiError):
            self.jobs.download(ident)
        with self.assertRaises(ApiError):
            self.jobs.download_file(ident, 1)

    def test_optional_legacy_mode_and_explicit_validation(self):
        plain = self.run_job(upload())
        self.assertEqual(plain["steps"][-1]["acceptance"]["status"], "not_configured")
        self.assertTrue(self.jobs.download(plain["id"]))
        for invalid in (False, None, "", "{}", cases().replace("shop/order", "unknown")):
            with self.assertRaises(ApiError):
                self.jobs.prepare(upload() | {"acceptance": invalid}, ExampleProvider)
        self.assertEqual(len(self.jobs.history()["projects"]), 1)

    def test_demo_suite_and_reloaded_evidence_are_verifiable(self):
        row = self.run_job({"example": True})
        ident = row["id"]
        self.assertEqual(row["status"], "succeeded", row["summary"])
        self.assertEqual(row["steps"][-1]["acceptance"]["total"], 6)
        self.assertEqual(row["steps"][-1]["acceptance"]["passed"], 6)
        self.assertEqual(row["steps"][2]["acceptance"]["passed"], 0)
        self.assertEqual(row, ProjectJobs(self.root, Settings()).snapshot(ident))
        for field in ("actual", "expected"):
            changed = deepcopy(row)
            changed["steps"][-1]["acceptance"]["cases"][0][field] = 101010
            self.jobs.save(changed)
            with self.assertRaises(ApiError):
                self.jobs.download(ident)
        self.jobs.save(row)
        self.assertTrue(self.jobs.download(ident))

    def test_distributed_cases_match_the_offline_demo(self):
        fixture = Path(__file__).resolve().parents[1] / "examples" / "acceptance" / "shop.json"
        row = self.run_job({"example": True})
        supplied = self.run_job(upload() | {"acceptance": fixture.read_text("utf-8")})
        self.assertEqual(supplied["acceptance_sha256"], row["acceptance_sha256"])
        self.assertEqual(supplied["steps"][-1]["acceptance"], row["steps"][-1]["acceptance"])
        supplied["acceptance"] = cases()
        self.jobs.save(supplied)
        with self.assertRaises(ApiError):
            self.jobs.download(supplied["id"])

    def test_partially_removed_evidence_cannot_turn_a_checked_run_into_an_unchecked_run(self):
        row = self.run_job({"example": True})
        for corruption in ("removed", "unresolved", "manual", "source"):
            with self.subTest(corruption=corruption):
                changed = deepcopy(row)
                final = changed["steps"][-1]
                if corruption == "removed":
                    del changed["acceptance"], changed["acceptance_sha256"]
                elif corruption == "unresolved":
                    final["items"] = changed["steps"][2]["items"]
                elif corruption == "manual":
                    final["route"]["target"] = "manual"
                else:
                    final["trace"]["source_sha256"] = "0" * 64
                self.jobs.save(changed)
                with self.assertRaises(ApiError):
                    self.jobs.download(row["id"])
                with self.assertRaises(ApiError):
                    self.jobs.download_file(row["id"], 0)
        self.jobs.save(row)
        self.assertTrue(self.jobs.download(row["id"]))

    def test_old_approved_records_still_open(self):
        row = self.run_job(upload())
        self.assertEqual(row["status"], "succeeded", row["summary"])
        for key in ("acceptance", "acceptance_sha256", "scope", "routing", "collaboration"):
            row.pop(key, None)
        for step in row["steps"]:
            step.pop("acceptance", None)
        self.jobs.save(row)
        restored = ProjectJobs(self.root, Settings())
        self.assertTrue(restored.download(row["id"]))
