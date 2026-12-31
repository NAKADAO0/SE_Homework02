from io import BytesIO
import unittest
from zipfile import ZipFile

from se02.projects.archive import ProjectZip, selection
from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample
from se02.projects.workflow import ProjectWorkflow


class ProjectExampleTests(unittest.TestCase):
    def test_complete_reproducible_sample_includes_tests_and_untouched_assets(self):
        raw = sample()
        self.assertEqual(raw, sample())
        zip_project = ProjectZip.read(raw)
        scope = selection(zip_project, list(DEMO_FILES), [])
        result = ProjectWorkflow(ExampleProvider()).run(DEMO_TASK, scope)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual([s["role"] for s in result.steps], ["analyst", "coder", "reviewer", "fixer", "reviewer"])
        self.assertTrue(result.steps[2]["local"])
        self.assertEqual(set(result.changes), set(DEMO_FILES))
        self.assertIn("member=member", result.changes["shop/order.py"])
        packed = zip_project.export(result.changes, scope)
        with ZipFile(BytesIO(packed)) as z, ZipFile(BytesIO(raw)) as original:
            self.assertEqual(set(z.namelist()), set(original.namelist()))
            for path in z.namelist():
                if path not in DEMO_FILES:
                    self.assertEqual(z.read(path), original.read(path))
