"""A portable drawing runs from the CLI without trusting credentials in its JSON."""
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
from se02.domain.graph import template
from se02.inspection import inspect_run
from se02.inspection.summary import summarize
from se02.providers import MockProvider, ProviderRequest


class DiagramCliTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.graph = self.root / "flow.json"
        self.task = self.root / "task.txt"
        self.change = self.root / "change.txt"
        self.task.write_text("实现 total(values)。", "utf8")
        self.change.write_text("空列表的结果为 0。", "utf8")

    def run_graph(self, *args, env=None):
        output = io.StringIO()
        settings = {k: v for k, v in os.environ.items() if not k.startswith("SE02_")}
        settings.update(env or {})
        with patch.dict(os.environ, settings, clear=True), redirect_stdout(output):
            code = main([*args, "--graph", str(self.graph), "--json", "--quiet",
                         "--output-dir", str(self.root / "runs")])
        return code, json.loads(output.getvalue())

    def test_graph_export_can_be_replayed_without_web_or_network(self):
        graph = template(limit=2, analyst="after", rule="progress")
        self.graph.write_text(json.dumps(graph.to_dict()), "utf8")
        code, result = self.run_graph("demo", "--scenario", "always_reject")
        self.assertEqual(code, 3)
        archive = inspect_run(result["run_dir"])
        self.assertEqual(archive.metadata.plan.graph, graph)
        self.assertEqual(archive.events[-1].decision.reason, "repeated")
        self.assertEqual(archive.state.repair_count, 1)

    def test_unattended_gate_never_authorizes_an_extra_request(self):
        self.graph.write_text(json.dumps(template(rule="ask").to_dict()), "utf8")
        code, result = self.run_graph("demo", "--scenario", "repair_pass")
        self.assertEqual(code, 3)
        self.assertEqual(result["state"]["repair_count"], 0)

    def test_bad_json_duplicate_keys_conflicting_budget_and_unknown_fields_are_rejected(self):
        graph = json.dumps(template().to_dict())
        for data in ("[1]", "{", graph.replace('"version":', '"version":1,"version":'),
                     graph[:-1] + ', "api_key":"do-not-echo"}', " " * 33000 + graph):
            self.graph.write_text(data, "utf8")
            code, result = self.run_graph("demo")
            self.assertEqual(code, 2)
            self.assertNotIn("do-not-echo", str(result))
        self.graph.write_text(graph, "utf8")
        self.assertEqual(self.run_graph("demo", "--max-repairs", "2")[0], 2)
        self.assertFalse((self.root / "runs").exists())

    def test_wire_contract_task_change_and_allowlisted_usage(self):
        self.graph.write_text(json.dumps(template(analyst="after", limit=1).to_dict()), "utf8")
        delegate = MockProvider("repair_pass")
        seen = []

        def respond(record):
            body = record["body"]
            request = ProviderRequest.from_dict(json.loads(body["messages"][1]["content"]))
            seen.append(request)
            reply = completion(delegate.complete(request))
            reply.update(model="test-model", usage={"prompt_tokens": 13, "completion_tokens": 7,
                                                    "total_tokens": 20, "private": "omit-this"})
            if request.role == "analyst":
                reply["usage"]["prompt_tokens"] = True
            return {"body": reply}

        with http_service(responder=respond) as (base, requests):
            code, result = self.run_graph("run", "--task", str(self.task), "--change", str(self.change),
                                          env={"SE02_API_KEY": "fixture-only", "SE02_MODEL": "test-model",
                                               "SE02_BASE_URL": base})
        self.assertEqual(code, 0, result)
        self.assertEqual(len(requests), 5)
        self.assertEqual([r.role for r in seen], ["coder", "analyst", "reviewer", "fixer", "reviewer"])
        self.assertNotIn("空列表", seen[0].task.description)
        self.assertIn("空列表", seen[1].task.description)
        self.assertEqual(seen[-1].criteria, seen[-2].criteria)
        record = inspect_run(result["run_dir"])
        usage = [e.usage for e in record.events if e.usage]
        self.assertEqual(len(usage), 4)
        self.assertTrue(all(u.model == "test-model" and u.prompt_tokens == 13 for u in usage))
        self.assertEqual(summarize(record)["usage"]["completion_tokens"], 28)
        self.assertEqual(summarize(record)["usage"]["recorded_calls"], 4)
        for file in Path(result["run_dir"]).rglob("*"):
            if file.is_file():
                self.assertNotIn(b"omit-this", file.read_bytes())
                self.assertNotIn(b"fixture-only", file.read_bytes())


if __name__ == "__main__":
    unittest.main()
