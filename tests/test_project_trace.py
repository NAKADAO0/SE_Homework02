"""Trace the decisions of the project agents back to concrete evidence."""

import json
import threading
import unittest
from unittest.mock import patch

from se02.domain import ValidationError
from se02.projects.archive import ProjectZip, selection
from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample, sample_acceptance
from se02.projects.workflow import ProjectWorkflow
from test_project_agents import CLIENT, PASS, PLAN, RATE, SCOPE, TASK, Script, changes


def demo(provider=None):
    files = selection(ProjectZip.read(sample()), list(DEMO_FILES), [])
    return ProjectWorkflow(provider or ExampleProvider()).run(DEMO_TASK, files, acceptance=sample_acceptance())


class CollaborationTraceTests(unittest.TestCase):
    def test_definitions_calls_and_test_references_use_the_actual_source(self):
        result = demo()
        plan, code, rejected, fix, passed = result.steps
        self.assertEqual([r["id"] for r in plan["requirements"]], ["R01", "R02", "R03"])
        self.assertEqual({c["path"] for c in code["items"]}, set(DEMO_FILES))
        self.assertTrue(all(c["requirements"] for c in code["items"]))
        trace = rejected["trace"]
        call = next(link for link in trace["links"] if link["target"] == "shop/shipping.py")
        self.assertEqual((call["caller"], call["line"], call["definition"]), ("shop/order.py", 5, 1))
        self.assertEqual((call["name"], call["signature"]), ("shipping_fee", "mismatch"))
        self.assertEqual(call["parameters"], ["amount", "member"])
        self.assertEqual(call["keywords"], [])
        self.assertEqual(passed["trace"]["links"][0]["signature"], "matched")
        self.assertEqual(passed["trace"]["links"][0]["keywords"], ["member"])
        self.assertEqual(passed["trace"]["coverage"]["tests"][0]["assertions"], 4)
        self.assertTrue(any(c["caller"] == "tests/test_order.py" and c["target"] == "shop/order.py"
                            for c in passed["trace"]["links"]))
        self.assertEqual(fix["items"][0]["new_lines"], [[5, 5]])
        self.assertEqual(fix["items"][0]["symbols"], ["order_total"])
        self.assertEqual(rejected["trace"]["source_sha256"], rejected["acceptance"]["source_sha256"])
        self.assertNotEqual(rejected["trace"]["source_sha256"], passed["trace"]["source_sha256"])

    def test_issue_ids_survive_the_handoff_and_old_findings_have_a_resolution(self):
        calls = []

        class Recorder(ExampleProvider):
            def complete(self, request):
                calls.append(request)
                return super().complete(request)

        plan, _, first, fix, final = demo(Recorder()).steps
        issues = first["items"]
        self.assertEqual({i["source"] for i in issues}, {"integration", "reviewer", "acceptance"})
        ids = {i["id"] for i in issues}
        self.assertEqual(len(ids), len(issues))
        self.assertTrue(all(issue["requirements"] for issue in issues))
        self.assertEqual({i["id"] for i in calls[3].context["issues"]}, ids)
        self.assertEqual(set(fix["addresses"]), ids)
        self.assertEqual(set(final["resolved"]), ids)
        self.assertTrue(calls[0].context["dependencies"])
        self.assertEqual(calls[1].context["requirements"], plan["requirements"])
        self.assertNotIn("issues", calls[4].context)
        self.assertNotIn("threshold", json.dumps(calls[3].context))
        self.assertEqual(final["items"], [])
        self.assertEqual([r["state"] for r in final["trace"]["requirements"]],
                         ["verified", "verified", "reviewed"])

    def test_role_contract_maps_one_rule_to_more_than_one_file(self):
        rules = [dict(rule="按单价结算", paths=["fees.py", "store.py"])]
        provider = Script(PLAN | {"requirements": rules}, changes(RATE, CLIENT), PASS)
        result = ProjectWorkflow(provider).run(TASK, SCOPE)
        self.assertEqual([c["requirements"] for c in result.steps[1]["items"]], [["R01"], ["R01"]])
        row = result.steps[-1]["trace"]["requirements"][0]
        self.assertEqual((row["rule"], row["state"]), ("按单价结算", "reviewed"))
        self.assertEqual(row["changed"], ["fees.py", "store.py"])
        self.assertEqual(result.steps[-1]["trace"]["coverage"]["tests"], [])
        for paths in ([], ["other.py"], ["fees.py"], ["fees.py", "fees.py"], [2]):
            with self.subTest(paths=paths), self.assertRaises(ValidationError):
                ProjectWorkflow(Script(PLAN | {"requirements": [dict(rule="单价", paths=paths)]})).run(TASK, SCOPE)

    def test_prior_issue_is_stable_across_line_shifts_and_recheck(self):
        finding = dict(path="store.py", line=2, reason="金额仍需核对", severity="major")
        revision = dict(verdict="revise", summary="退回", issues=[finding])
        updated = revision | {"issues": [finding | {"line": 3}]}
        fix = dict(path="store.py", reason="增加注释", edits=[dict(before="price =", after="\nprice =")])
        script = Script(PLAN, changes(RATE, CLIENT), revision, changes(fix), updated)
        result = ProjectWorkflow(script).run(TASK, SCOPE)
        a, b = result.steps[2], result.steps[4]
        self.assertEqual(a["items"][0]["id"], b["items"][0]["id"])
        self.assertEqual(b["items"][0]["line"], 3)
        self.assertEqual(b["resolved"], [])
        for line in (None, True, 0, 90):
            invalid = revision | {"issues": [finding | {"line": line}]}
            with self.assertRaises(ValidationError):
                ProjectWorkflow(Script(PLAN, changes(RATE, CLIENT), invalid)).run(TASK, SCOPE)

    def test_expected_type_error_is_not_an_accidental_call_site(self):
        from se02.projects.checks import inspect_sources
        definition = "def fee(n, *, unit): return n * unit"
        test = ("import unittest\nfrom fees import fee\n"
                "class FeeTest(unittest.TestCase):\n"
                "    def test_keyword(self):\n"
                "        with self.assertRaises(TypeError):\n"
                "            fee(1, 2)\n"
                "        fee(1, 2)\n")
        report = inspect_sources({"fees.py": definition, "tests/test_fees.py": test})
        self.assertEqual([issue["line"] for issue in report.findings], [7])
        self.assertEqual([link["signature"] for link in report.links], ["expected_error", "mismatch"])
        for ordinary in (test.replace("TypeError", "ValueError"), test.replace("test_keyword", "helper"),
                         test.replace("unittest.TestCase", "object")):
            self.assertEqual(len(inspect_sources({"fees.py": definition, "test_fees.py": ordinary}).findings), 2)

    def test_review_checks_overlap_and_merge_in_a_fixed_order(self):
        from se02.projects import review
        barrier = threading.Barrier(4, timeout=6)

        def wrapped(fn):
            def action(*args, **kwargs):
                barrier.wait()
                return fn(*args, **kwargs)
            return action

        class Reviewer(ExampleProvider):
            def complete(self, request):
                if request.role == "reviewer":
                    barrier.wait()
                return super().complete(request)

        with (patch.object(review, "inspect_candidate", wrapped(review.inspect_candidate)),
              patch.object(review, "coverage", wrapped(review.coverage)),
              patch.object(review, "evaluate_project", wrapped(review.evaluate_project))):
            result = demo(Reviewer())
        for step in (result.steps[2], result.steps[4]):
            self.assertEqual([b["name"] for b in step["branches"]],
                             ["reviewer", "integration", "coverage", "acceptance"])
            self.assertTrue(all(0 <= b["start_ms"] <= b["end_ms"] for b in step["branches"]))
        self.assertEqual(result.status, "succeeded")
