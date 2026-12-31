"""Replay a non-demo task over localhost. Only the HTTP replies are scripted."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from http_fixture import completion, http_service
from se02.cli import main
from se02.inspection import inspect_run
from se02.providers import ProviderRequest


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FLOW = EXAMPLES / "flows" / "change.json"
BRIEF = EXAMPLES / "tasks" / "distinct.txt"
CHANGE = EXAMPLES / "tasks" / "distinct_change.txt"
INITIAL = "def distinct(values):\n    return sorted(set(values))\n"
FIXED = "def distinct(values):\n    return list(dict.fromkeys(values))\n"


def response_for(request):
    """The service sees only the JSON transmitted to this role."""
    if request.role == "coder":
        return dict(artifact_id="draft", version=1, source=INITIAL, explanation="去重后排序。")
    if request.role == "analyst":
        amended = "首次出现" in request.task.description
        return dict(task_id=request.task.task_id, function_name="distinct", cases=[
            dict(case_id="ORDER", kind="normal", example="distinct([3,1,3,2,1])",
                 expected="[3,1,2]" if amended else "[1,2,3]"),
            dict(case_id="EMPTY", kind="boundary", example="distinct([])", expected="[]"),
        ])
    if request.role == "fixer":
        return dict(code_artifact=dict(artifact_id="fixed", version=2, parent_version=1,
                                       source=FIXED, explanation="保留首次出现的顺序。"),
                    changes={"ORDER_CHANGED": "使用有序字典移除重复项。"})
    conflict = request.criteria.cases[0].expected == "[3,1,2]" and "sorted(" in request.code.source
    issue = dict(issue_id="ORDER_CHANGED", severity="major",
                 description="排序会改变首次出现的顺序。", suggestion="去掉排序。")
    return dict(artifact_version=request.code.version, verdict="fail" if conflict else "pass",
                issues=[issue] if conflict else [], summary="顺序不符。" if conflict else "符合要求。",
                assessments=[
                    dict(case_id="ORDER", status="missed" if conflict else "met", line=2,
                         reason="排序改变了顺序。" if conflict else "与预期顺序一致。",
                         issue_id="ORDER_CHANGED" if conflict else None),
                    dict(case_id="EMPTY", status="met", line=2, reason="空输入得到空列表。"),
                ])


class ChangedRequirementsTests(unittest.TestCase):
    def run_example(self, *, change, rule=None, expected_exit=0):
        with tempfile.TemporaryDirectory() as work:
            graph = FLOW
            if rule:
                graph = Path(work) / "flow.json"
                graph.write_text(json.dumps(dict(json.loads(FLOW.read_text("utf8")), rule=rule)), "utf8")
            args = ["run", "--provider", "http", "--task", str(BRIEF), "--graph", str(graph),
                    "--check-syntax", "--quiet", "--json", "--output-dir", work]
            if change:
                args.extend(["--change", str(CHANGE)])
            seen = []

            def respond(record):
                request = ProviderRequest.from_dict(json.loads(record["body"]["messages"][1]["content"]))
                seen.append(request)
                return {"body": completion(json.dumps(response_for(request), ensure_ascii=False))}

            with http_service(responder=respond) as (base, requests):
                settings = {key: value for key, value in os.environ.items() if not key.startswith("SE02_")}
                settings.update(SE02_BASE_URL=base, SE02_MODEL="fixture", SE02_API_KEY="fixture-only")
                with patch.dict(os.environ, settings, clear=True), redirect_stdout(io.StringIO()) as output:
                    status = main(args)
            self.assertEqual(status, expected_exit, output.getvalue())
            self.assertEqual(len(seen), len(requests))
            return inspect_run(json.loads(output.getvalue())["run_dir"]), seen

    def test_only_changing_the_acceptance_request_causes_a_repair(self):
        same, before = self.run_example(change=False)
        revised, after = self.run_example(change=True)
        self.assertEqual([r.role for r in before], ["coder", "analyst", "reviewer"])
        self.assertEqual([r.role for r in after], ["coder", "analyst", "reviewer", "fixer", "reviewer"])
        self.assertEqual(before[0].task.description, after[0].task.description)
        self.assertNotIn("首次出现", after[0].task.description)
        self.assertIsNone(after[1].code)
        self.assertEqual(same.versions[0].source, revised.versions[0].source)
        self.assertEqual(revised.versions[1].source, FIXED)
        self.assertEqual([r.criteria for r in after[2:]], [revised.criteria] * 3)
        self.assertEqual(after[3].review, revised.reviews[0])
        self.assertIsNone(after[4].review)
        self.assertEqual([r.assessments[0].status for r in revised.reviews], ["missed", "met"])
        self.assertEqual([m.payload_ref for m in revised.messages if m.kind == "task"],
                         ["task.json"] + ["task_update.json"] * 4)

    def test_same_major_issue_with_blocker_only_policy_never_calls_fixer(self):
        saved, roles = self.run_example(change=True, rule="blocker", expected_exit=3)
        self.assertEqual([request.role for request in roles], ["coder", "analyst", "reviewer"])
        self.assertEqual(saved.reviews[0].issues[0].issue_id, "ORDER_CHANGED")
        self.assertEqual(saved.state.status, "needs_attention")
        self.assertEqual(saved.state.repair_count, 0)
        self.assertEqual(saved.events[-1].decision.reason, "unmatched")


if __name__ == "__main__":
    unittest.main()
