"""Concurrent work shares a frozen snapshot and publishes one validated, replayable decision."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
from threading import Barrier, get_ident
import unittest
from unittest.mock import patch

from se02.acceptance import Suite, evaluate
from se02.application import DEMO_TASK
from se02.domain import CodeArtifact, ReviewIssue, Task, ValidationError
from se02.domain.graph import template
from se02.domain.parallel import AgentSpec
from se02.inspection import inspect_run
from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.workflow import Workflow, WorkflowConfig

TASK = Task(task_id="task1", description=DEMO_TASK)
SUITE = Suite.parse('{"function":"total","cases":[{"id":"local_abc","args":[[]],"expected":0}]}')
CONFIG = WorkflowConfig(max_repairs=1, parallel_agents=("auditor",))


class Auditor:
    role = "auditor"
    spec = AgentSpec(role=role, label="只读核对", description="核对源码。")

    def __init__(self):
        self.seen = []

    def run(self, ctx):
        self.seen.append(ctx)
        return ctx.result(self.role, "已查看当前版本", lines=(1,))


class ParallelWorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.agent = Auditor()

    def flow(self, scenario="repair_pass", **kwargs):
        return Workflow(MockProvider(scenario), root=self.root, agents={"auditor": self.agent}, **kwargs)

    def test_primary_local_cases_and_extensions_are_actually_concurrent(self):
        gate = Barrier(4, timeout=5)
        threads = {}

        def meet(name):
            threads[name] = get_ident()
            gate.wait()

        def run_cases(*args, **kwargs):
            meet("cases")
            return evaluate(*args, **kwargs)

        class Provider:
            def complete(self, request):
                if request.role == "reviewer":
                    meet("reviewer")
                return MockProvider("direct_pass").complete(request)

        class Branch(Auditor):
            def run(self, ctx):
                meet(self.role)
                return super().run(ctx)

        class Auditor2(Branch):
            role = "extra"
            spec = None

        flow = Workflow(Provider(), root=self.root, agents={"auditor": Branch(), "extra": Auditor2()})
        config = WorkflowConfig(parallel_agents=("extra", "auditor"))
        with patch("se02.workflow.parallel.evaluate", side_effect=run_cases):
            result = flow.run(TASK, config, acceptance=SUITE)
        self.assertEqual(result.state.status, "succeeded", result.state.error)
        self.assertEqual(len(set(threads.values())), 4)
        record = inspect_run(result.run_dir)
        panel, = record.panels
        self.assertEqual([x.role for x in panel.findings], ["extra", "auditor"])
        self.assertEqual([x.role for x in panel.spans], ["reviewer", "acceptance", "extra", "auditor"])
        self.assertGreater(min(x.end_ns for x in panel.spans), max(x.start_ns for x in panel.spans))
        self.assertEqual(record.evidence[0].reviewer, panel.reviewer)

    def test_each_version_is_immutable_and_does_not_expose_private_cases(self):
        graph = template(entry="upload", analyst="before", limit=1, parallel_agents=("auditor", "signature"))
        from se02.providers.mock import BAD_CODE
        upload = CodeArtifact(version=1, artifact_id="start", source=BAD_CODE, explanation="user")
        result = self.flow().run(TASK, WorkflowConfig.from_graph(graph), initial_code=upload, acceptance=SUITE)
        record = inspect_run(result.run_dir)
        self.assertEqual(record.state.status, "succeeded", record.state.error)
        self.assertEqual([ctx.code.version for ctx in self.agent.seen], [1, 2])
        for i, ctx in enumerate(self.agent.seen):
            self.assertEqual(ctx.initial, upload)
            self.assertEqual(ctx.criteria, record.criteria)
            self.assertEqual(ctx.code, record.versions[i])
            self.assertNotIn("local_abc", repr(ctx))
            self.assertEqual(record.panels[i].findings[0].source_sha256, record.evidence[i].source_sha256)

    def test_secondary_finding_can_block_a_positive_primary_review_and_trigger_a_fix(self):
        class Blocking(Auditor):
            def run(self, ctx):
                issue = ReviewIssue(issue_id="boundary", severity="major", description="应处理空输入",
                                    suggestion="返回整数")
                return ctx.result(self.role, "检查边界", issues=(issue,) if ctx.code.version == 1 else ())
        self.agent = Blocking()
        result = self.flow("direct_pass").run(TASK, CONFIG)
        archive = inspect_run(result.run_dir)
        self.assertEqual(archive.panels[0].reviewer.verdict, "pass")
        self.assertEqual([r.verdict for r in archive.reviews], ["fail", "pass"])
        self.assertIn("auditor_boundary", archive.fixes[0].changes)

    def test_uncaught_error_invalid_result_or_stale_lines_fail_closed(self):
        def broken(ctx):
            raise RuntimeError("private implementation detail")
        for fn in (broken, lambda ctx: ctx.code, lambda ctx: ctx.result("other", "x"),
                   lambda ctx: ctx.result("auditor", "x", lines=(999,))):
            self.agent.run = fn
            with self.subTest(fn=fn):
                result = self.flow("direct_pass").run(TASK, CONFIG)
                self.assertEqual(result.state.status, "failed")
                self.assertNotIn("private implementation detail", result.state.error)
                self.assertIn("auditor", result.state.error)
                self.assertFalse(inspect_run(result.run_dir).reviews)

    def test_registration_is_opt_in_and_unknown_roles_are_rejected_before_creation(self):
        flow = self.flow("direct_pass")
        with self.assertRaises(ValidationError):
            flow.run(TASK, WorkflowConfig(parallel_agents=("absent",)))
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(inspect_run(flow.run(TASK).run_dir).panels)
        self.assertFalse(self.agent.seen)

    def test_restoring_a_review_never_reruns_a_completed_branch(self):
        first = self.flow("repair_failure").run(TASK, CONFIG, acceptance=SUITE)
        self.assertEqual(first.state.status, "failed")
        self.assertEqual(len(self.agent.seen), 1)
        self.agent.spec = replace(Auditor.spec, revision="2")
        with self.assertRaises(ValidationError):
            self.flow().resume(first.run_dir)
        self.agent.spec = Auditor.spec
        resumed = self.flow().resume(first.run_dir)
        self.assertEqual(resumed.state.status, "succeeded", resumed.state.error)
        self.assertEqual([x.code.version for x in self.agent.seen], [1, 2])
        self.assertEqual(inspect_run(first.run_dir).panels[0], inspect_run(resumed.run_dir).panels[0])

    def test_archive_rejects_replaced_partial_or_inconsistent_results(self):
        result = self.flow().run(TASK, CONFIG)
        path = Path(result.run_dir) / "parallel/v1.json"
        original = path.read_bytes()
        for change in (lambda row: row["spans"].pop(), lambda row: row["findings"][0].update(summary="altered"),
                       lambda row: row["findings"][0].update(version=2), lambda row: row["reviewer"].update(issues=[])):
            row = json.loads(original)
            change(row)
            path.write_text(json.dumps(row), "utf8")
            with self.assertRaises(ValidationError):
                inspect_run(result.run_dir)
        path.unlink()
        with self.assertRaises(ValidationError):
            inspect_run(result.run_dir)
