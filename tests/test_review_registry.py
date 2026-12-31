"""Registration is local, named, typed and independent of a provider."""

from dataclasses import replace
import unittest

from se02.agents import ReviewRegistry
from se02.domain import CodeArtifact, ReviewIssue, Task, ValidationError
from se02.domain.graph import FlowGraph, template
from se02.domain.parallel import AgentSpec, ReviewInput
from se02.workflow import WorkflowConfig


def context(source, old=None):
    original = CodeArtifact(artifact_id="a", source=old or source, version=1, explanation="initial")
    current = (replace(original, version=2, source=source, parent_version=1) if old else original)
    return ReviewInput(code=current, initial=original, task=Task(task_id="a", description="inspect"))


class Auditor:
    role = "auditor"
    spec = AgentSpec(role=role, label="只读核对", description="检查源码是否包含分支。")

    def run(self, ctx):
        return ctx.result(self.role, "已检查分支。", lines=(1,))


class RegistryTests(unittest.TestCase):
    def test_select_registered_agents_without_replacing_existing_roles(self):
        registry = ReviewRegistry({"auditor": Auditor()})
        self.assertEqual(registry.select(("auditor",)), (Auditor.spec,))
        self.assertEqual([x.role for x in registry.specs], ["signature", "complexity", "auditor"])
        self.assertEqual((Auditor.spec.input_port, Auditor.spec.output_port), ("code", "findings"))
        self.assertEqual(ReviewRegistry().select(()), ())
        with self.assertRaises(ValidationError):
            ReviewRegistry().select(("auditor",))

    def test_wiring_and_names_are_checked_before_execution(self):
        for name in ("", "user", "start", "done", "reviewer", "code", "acceptance", "fixer", "A.X", "../a",
                     "__dict__", "a" * 33, "a b"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                AgentSpec(role=name, label="合法", description="合法")
        for patch in ({"input_port": "credentials"}, {"output_port": "code"}, {"label": ""},
                      {"label": "a\nb"}, {"revision": ""}):
            with self.assertRaises(ValidationError):
                replace(Auditor.spec, **patch)
        for mapping in ({"signature": Auditor()}, {"wrong": Auditor()}, {"bad": object()}):
            with self.assertRaises(ValidationError):
                ReviewRegistry(mapping)
        for selection in (("auditor",) * 2, ("coder",), ("a", "b", "c", "d", "e")):
            with self.assertRaises(ValidationError):
                WorkflowConfig(parallel_agents=selection)

    def test_graph_round_trip_freezes_the_selection(self):
        graph = replace(template(limit=2), parallel_agents=("complexity", "auditor"))
        config = WorkflowConfig.from_graph(FlowGraph.from_dict(graph.to_dict()))
        self.assertEqual(config.parallel_agents, graph.parallel_agents)
        self.assertNotIn("parallel_agents", template().to_dict())
        with self.assertRaises(ValidationError):
            replace(config, parallel_agents=("signature",))
        with self.assertRaises(ValidationError):
            replace(graph, parallel_agents=("unknown/role",))

    def test_results_are_bound_to_source_version_and_nonblank_lines(self):
        item = context("def f(x):\n\n    return x")
        result = Auditor().run(item)
        result.validate_for(item, "auditor")
        for other in (context("def g(x): return x"), context(item.code.source, old=item.code.source)):
            with self.assertRaises(ValidationError):
                result.validate_for(other, "auditor")
        for lines in ((2,), (4,), (0,), (1, 1)):
            with self.assertRaises(ValidationError):
                replace(result, lines=lines).validate_for(item, "auditor")
        issue = ReviewIssue(issue_id="a", description="x", suggestion="y", severity="major")
        with self.assertRaises(ValidationError):
            replace(result, issues=(issue, issue))

    def test_signature_agent_checks_public_shape_but_allows_body_edits(self):
        agent = ReviewRegistry().get("signature")
        original = "def score(x, /, y=1, *, scale=2): return x + y"
        fixed = original.replace("x + y", "(x + y) * scale")
        self.assertFalse(agent.run(context(fixed, original)).issues)
        for src in ("def score(y): return y", "def other(): return 1", original.replace("y=1", "y=2"),
                    original.replace(", /", ""), "not valid Python", original + "\n" + original):
            with self.subTest(src=src):
                result = agent.run(context(src, original))
                self.assertEqual(result.issues[0].severity, "blocker")

    def test_complexity_agent_reports_loop_locations_without_executing_code(self):
        source = "raise RuntimeError('unused')\ndef f(xs):\n    for i in xs:\n        if i:\n            return [x for x in xs]"
        audit = ReviewRegistry().get("complexity").run(context(source))
        self.assertIn("2 层", audit.summary)
        self.assertIn(3, audit.lines)
        self.assertIn(5, audit.lines)
        self.assertFalse(audit.issues)
