"""A saved diagram describes execution order and bounded review decisions."""
from copy import deepcopy
from dataclasses import replace
import unittest

from se02.domain import CaseAssessment, ReviewIssue, ReviewReport, ValidationError
from se02.domain.graph import FlowGraph, template
from se02.domain.plan import RunPlan


def rejection(severity="major", *, version=1, missed=False):
    item = ReviewIssue(issue_id="EMPTY", severity=severity, description="Wrong empty result",
                       suggestion="Return 0")
    checks = (CaseAssessment(case_id="EMPTY", status="missed", line=2, reason="Returns None",
                             issue_id="EMPTY"),) if missed else ()
    return ReviewReport(artifact_version=version, verdict="fail", issues=(item,),
                        assessments=checks, summary="Fix the empty input")


class DiagramTests(unittest.TestCase):
    def test_connections_not_coordinates_or_array_order_determine_schedule(self):
        drawing = template(analyst="after", limit=1).to_dict()
        drawing["nodes"].reverse()
        drawing["edges"].reverse()
        for i, node in enumerate(drawing["nodes"]):
            node.update(x=10 + i, y=40)
        graph = FlowGraph.from_dict(drawing)
        self.assertEqual(graph.intro, ("coder", "analyst"))
        self.assertEqual(graph.max_calls, 5)
        self.assertTrue(graph.can_amend)
        self.assertEqual(graph.target("fixer", "next"), "reviewer")
        self.assertEqual(graph.to_dict(), drawing)
        self.assertEqual(template(entry="upload", analyst="before").intro, ("analyst", "upload"))
        self.assertEqual(template(entry="upload", analyst="off", limit=0).max_calls, 1)
        self.assertFalse(template(entry="upload", analyst="after").can_amend)

    def test_graph_is_closed_and_rejects_bad_edges_before_execution(self):
        original = template().to_dict()
        for op in (
            lambda g: g["nodes"].append(g["nodes"][0]),
            lambda g: g["nodes"].pop(),
            lambda g: g["nodes"][0].update(id="python"),
            lambda g: g["nodes"][0].update(x=True),
            lambda g: g["nodes"][1].update(y=10000),
            lambda g: g["edges"].pop(),
            lambda g: g["edges"].append(g["edges"][0]),
            lambda g: g["edges"][0].update(target="start"),
            lambda g: g["edges"][0].update(port="pass"),
            lambda g: g.update(api_key="not-a-graph-field"),
            lambda g: g.update(max_repairs=True),
            lambda g: g.update(max_repairs=0),
            lambda g: g.update(rule="execute"),
            lambda g: g.update(version=2),
        ):
            drawing = deepcopy(original)
            op(drawing)
            with self.subTest(drawing=drawing), self.assertRaises(ValidationError):
                FlowGraph.from_dict(drawing)
        for source, port, bad in [
            ("reviewer", "pass", "manual"), ("reviewer", "fail", "done"),
            ("router", "repair", "done"), ("fixer", "next", "done"),
            ("analyst", "next", "analyst"), ("start", "next", "reviewer"),
            ("coder", "next", "analyst"),
        ]:
            drawing = deepcopy(original)
            next(e for e in drawing["edges"] if (e["source"], e["port"]) == (source, port))["target"] = bad
            with self.subTest(source=source, port=port), self.assertRaises(ValidationError):
                FlowGraph.from_dict(drawing)

    def test_plan_and_graph_must_agree_and_never_grant_a_larger_budget(self):
        graph = template(limit=1)
        plan = RunPlan(entry="task", max_repairs=1, with_analyst=True, graph=graph)
        self.assertEqual(RunPlan.from_dict(plan.to_dict()), plan)
        for args in [dict(max_repairs=2), dict(with_analyst=False), dict(entry="upload"), dict(amended=True)]:
            with self.subTest(args=args), self.assertRaises(ValidationError):
                replace(plan, **args)
        with self.assertRaises(ValidationError):
            template(analyst="off", rule="unmet")
        with self.assertRaises(ValidationError):
            template(limit=0, rule="ask")

    def test_review_data_and_human_choice_can_stop_before_the_limit(self):
        report = rejection()
        for rule, target in [("always", "fixer"), ("major", "fixer"), ("blocker", "manual"),
                             ("unmet", "manual"), ("progress", "fixer")]:
            with self.subTest(rule=rule):
                self.assertEqual(template(rule=rule).route(report).target, target)
        self.assertEqual(template(rule="unmet").route(rejection(missed=True)).target, "fixer")
        self.assertEqual(template(rule="major").route(rejection("minor")).target, "manual")
        self.assertEqual(template(rule="blocker").route(rejection("blocker")).target, "fixer")
        again = rejection(version=2)
        self.assertEqual(template(limit=2, rule="progress").route(again, report).reason, "repeated")
        gate = template(limit=1, rule="ask")
        self.assertIsNone(gate.route(report))
        self.assertEqual(gate.route(report, choice="repair").target, "fixer")
        self.assertEqual(gate.route(report, choice="manual").target, "manual")
        self.assertEqual(gate.route(again, report).reason, "budget")
        self.assertEqual(gate.route(ReviewReport(artifact_version=1, verdict="pass", issues=(),
                                                 summary="Accepted")).target, "done")
        with self.assertRaises(ValidationError):
            gate.route(report, choice="done")
        with self.assertRaises(ValidationError):
            gate.route(again, report, choice="repair")


if __name__ == "__main__":
    unittest.main()
