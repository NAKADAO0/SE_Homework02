"""A comparison changes only the repair limit. Each trial owns its full evidence."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
from threading import Barrier, get_ident
import unittest
from unittest.mock import patch

from se02.cli import main
from se02.comparison import comparison_report, run_parallel
from se02.inspection import inspect_run
from se02.inspection.summary import summarize


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def compare(self, scenario, analyst=True):
        raw = StringIO()
        command = ["compare", "--scenario", scenario, "--json", "--output-dir", str(self.root)]
        if analyst:
            command.append("--with-analyst")
        with patch("se02.cli.build_http_provider", side_effect=AssertionError), redirect_stdout(raw):
            self.assertEqual(main(command), 0)
        return json.loads(raw.getvalue())

    def test_trials_really_overlap_and_join_in_limit_order(self):
        sync = Barrier(3, timeout=10)

        def trial(limit):
            sync.wait()
            return limit, get_ident()

        result = run_parallel(trial)
        self.assertEqual([x[0] for x in result], [0, 1, 2])
        self.assertEqual(len({x[1] for x in result}), 3)

    def test_four_roles_use_the_same_first_version_and_isolated_archives(self):
        data = self.compare("repair_pass")
        self.assertTrue(data["comparable"])
        self.assertEqual(data["minimum_passing_budget"], 1)
        self.assertEqual([b["max_repairs"] for b in data["branches"]], [0, 1, 2])
        self.assertEqual([b["repair_count"] for b in data["branches"]], [0, 1, 1])
        self.assertEqual([b["messages"] for b in data["branches"]], [7, 16, 16])
        self.assertEqual([b["status"] for b in data["branches"]], ["needs_attention", "succeeded", "succeeded"])
        self.assertEqual(len({b["id"] for b in data["branches"]}), 3)
        folders = [Path(row["run_dir"]) for row in data["branches"]]
        self.assertEqual(set(folders), set(self.root.iterdir()))
        self.assertEqual(len({(d / "code/v1.py").read_bytes() for d in folders}), 1)
        self.assertEqual(len({(d / "criteria.json").read_bytes() for d in folders}), 1)
        for folder, row in zip(folders, data["branches"]):
            checked = summarize(inspect_run(folder))
            self.assertEqual(checked["run_id"], row["id"])
            self.assertEqual(checked["plan"]["max_repairs"], row["max_repairs"])

    def test_never_infer_that_more_repairs_will_fix_an_outage(self):
        for scenario in ("call_failure", "repair_failure"):
            with self.subTest(scenario=scenario):
                data = self.compare(scenario)
                self.assertFalse(data["comparable"])
                self.assertIsNone(data["minimum_passing_budget"])
                self.assertEqual(len(data["branches"]), 3)

    def test_zero_can_be_optimal_and_exhaustion_need_not_produce_a_winner(self):
        direct = self.compare("direct_pass", analyst=False)
        self.assertEqual(direct["minimum_passing_budget"], 0)
        self.assertTrue(direct["comparable"])
        blocked = self.compare("always_reject", analyst=False)
        self.assertTrue(blocked["comparable"])
        self.assertIsNone(blocked["minimum_passing_budget"])
        self.assertEqual([b["repair_count"] for b in blocked["branches"]], [0, 1, 2])

    def test_a_mismatch_in_inputs_disables_the_recommendation(self):
        rows = []
        for item in self.compare("repair_pass")["branches"]:
            record = inspect_run(item["run_dir"])
            rows.append({"id": item["id"], "max_repairs": item["max_repairs"], "status": item["status"],
                         "inspection": summarize(record), "criteria": record.criteria.to_dict()})
        self.assertTrue(comparison_report(rows)["comparable"])
        rows[0]["criteria"]["cases"][0]["expected"] = "changed"
        self.assertFalse(comparison_report(rows)["comparable"])
        rows[0]["criteria"] = rows[1]["criteria"]
        rows[0]["inspection"]["versions"][0]["sha256"] = "0" * 64
        self.assertFalse(comparison_report(rows)["comparable"])
        self.assertIsNone(comparison_report(rows)["minimum_passing_budget"])
