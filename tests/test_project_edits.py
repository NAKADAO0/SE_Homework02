"""Edits bind to one source snapshot. Local checks never import the user's project."""

import unittest

from se02.domain import ValidationError
from se02.projects.changes import apply_edits, file_delta
from se02.projects.checks import integration_checks


def change(path, old, new):
    return {"path": path, "reason": "同步接口", "edits": [{"before": old, "after": new}]}


class EditTests(unittest.TestCase):
    def test_apply_multiple_anchors_against_original_preserving_newlines(self):
        before = {"a.py": "one\r\ntwo\r\nthree\r\nfour\r\n", "notes.md": "end", "new.py": ""}
        edits = change("a.py", "one\ntwo", "three\n2")
        edits["edits"].append({"before": "three", "after": "next\nline"})
        updated = apply_edits(before, [edits, change("new.py", "", "ok = True\n")])
        self.assertEqual(updated["a.py"], "three\r\n2\r\nnext\r\nline\r\nfour\r\n")
        self.assertEqual(updated["notes.md"], before["notes.md"])
        self.assertEqual(updated["new.py"], "ok = True\n")
        self.assertEqual(before["new.py"], "")

    def test_bad_paths_noop_ambiguous_overlapping_and_excess_fields_fail_atomically(self):
        old = {"x.py": "aaaa\nline\nend"}
        good = change("x.py", "line", "ok")
        overlap = {"before": "ine\nend", "after": "oops"}
        for attempt in ([], [good, good], [good, change("oops.py", "", "no")], [change("x.py", "aa", "no")],
                        [change("x.py", "", "no")], [change("x.py", "line", "line")],
                        [good | {"edits": [*good["edits"], overlap]}], [good | {"role": "coder"}],
                        [change("x.py", "absent", "new")], [change("x.py", "line", "\x00")],
                        [change("x.py", "line", "private_key_9000")], ["bad"]):
            with self.subTest(attempt=attempt), self.assertRaises(ValidationError):
                apply_edits(old, attempt, secret="private_key_9000")
        self.assertEqual(old, {"x.py": "aaaa\nline\nend"})

    def test_diff_distinguishes_added_removed_and_unchanged_lines(self):
        left = "".join(f"{n}\n" for n in range(18))
        right = left.replace("12\n", "a\nb\n")
        diff = file_delta(left, right)
        self.assertEqual((diff["added"], diff["removed"]), (2, 1))
        self.assertTrue(any(r["kind"] == "skip" for r in diff["rows"]))
        change_lines = [(r["kind"], r["old"], r["new"], r["text"])
                        for r in diff["rows"] if r["kind"] in {"remove", "add"}]
        self.assertEqual(change_lines, [("remove", 13, None, "12"), ("add", None, 13, "a"), ("add", None, 14, "b")])
        self.assertEqual(file_delta("", "a\nb\n")["added"], 2)
        self.assertEqual(file_delta("x", "x\n")["removed"], 1)
        self.assertEqual(file_delta("a", "a")["rows"], [])


    def test_scattered_edits_in_a_long_file_have_compact_numbered_diffs(self):
        left = "".join(f"{n}\n" for n in range(9000))
        right = left.replace("3101\n", "a\nb\n").replace("5802\n", "c\n")
        diff = file_delta(left, right)
        self.assertEqual((diff["added"], diff["removed"]), (3, 2))
        self.assertLess(len(diff["rows"]), 24)
        self.assertEqual([(r["new"], r["text"]) for r in diff["rows"] if r["kind"] == "add"],
                         [(3102, "a"), (3103, "b"), (5804, "c")])
        self.assertTrue(file_delta("x\n" * 15000, "y\n" * 12000)["whole_file"])

    def test_final_newline_is_visible_in_the_diff(self):
        diff = file_delta("text", "text\n")
        self.assertTrue(diff["rows"][0]["no_newline"])
        self.assertFalse(diff["rows"][1].get("no_newline"))


class IntegrationTests(unittest.TestCase):
    def test_cross_file_api_update_requires_callers_to_be_updated(self):
        base = {"shop/pkg/rates.py": "def fee(count): return count\n",
                "shop/pkg/order.py": "from .rates import fee\nprice = fee(1)\n",
                "shop/main.py": "import pkg.rates as rates\nprint(rates.fee(count=2))\n"}
        new = base | {"shop/pkg/rates.py": "def fee(count, unit): return count * unit\n"}
        self.assertEqual({i["path"] for i in integration_checks(base, new)}, {"shop/pkg/order.py", "shop/main.py"})
        new["shop/pkg/order.py"] = "from .rates import fee\nprice = fee(1, 3)\n"
        new["shop/main.py"] = "import pkg.rates as rates\nprint(rates.fee(count=2, unit=3))\n"
        self.assertEqual(integration_checks(base, new), [])

    def test_deleted_exports_are_detected_but_unresolved_external_imports_are_ignored(self):
        base = {"src/app.py": "from extras import foo\nfrom tools import actual as name\nname()\n",
                "src/tools.py": "def actual(): pass\n"}
        self.assertEqual(integration_checks(base, base), [])
        changed = base | {"src/tools.py": "def renamed(): pass\n"}
        findings = integration_checks(base, changed)
        self.assertEqual([i["path"] for i in findings], ["src/app.py"])
        self.assertIn("actual", findings[0]["reason"])

    def test_static_check_skips_preexisting_issues_and_never_executes_an_entry_point(self):
        base = {"a.py": "if :\n", "app.py": "", "config.json": "{}", "pyproject.toml": ""}
        self.assertEqual(integration_checks(base, base | {"app.py": "raise AssertionError()"}), [])
        issues = integration_checks(base, base | {"app.py": "def f( : pass", "config.json": "{",
                                                   "pyproject.toml": "a = ['"})
        self.assertEqual({i["path"] for i in issues}, {"app.py", "config.json", "pyproject.toml"})

    def test_semantically_invalid_python_and_nonstandard_json_do_not_pass(self):
        for text in ("return 9", "break", "def f(x, x): pass", "f(x=1, x=2)"):
            with self.subTest(text=text):
                self.assertEqual(len(integration_checks({}, {"main.py": text})), 1)
        self.assertTrue(integration_checks({}, {"config.json": '{"discount": NaN}'}))

    def test_parameter_defaults_varargs_and_decorators(self):
        for decl in ("def f(a, b=1): pass", "def f(*args, **kwargs): pass", "@wrap\ndef f(): pass"):
            files = {"m.py": decl, "a.py": "from m import f\nf(2)"}
            self.assertEqual(integration_checks({}, files), [])
