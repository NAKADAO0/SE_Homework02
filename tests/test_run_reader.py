"""Read existing artifacts without creating directories or following aliases."""

from pathlib import Path
import tempfile
import unittest

from se02.domain import ValidationError
from se02.storage.reader import MAX_BYTES, RunReader


class RunReaderTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.run = self.root / "example"
        self.run.mkdir()
        self.reader = RunReader(self.run)

    def test_missing_run_is_not_created(self):
        missing = self.root / "typo"
        with self.assertRaises(ValidationError):
            RunReader(missing)
        self.assertFalse(missing.exists())

    def test_valid_reader_preserves_bytes_and_decodes_each_line(self):
        (self.run / "code").mkdir()
        raw = b"# test\r\nprint(1)\r\n"
        (self.run / "code/v1.py").write_bytes(raw)
        self.assertEqual(self.reader.read("code/v1.py"), raw)
        (self.run / "messages.jsonl").write_bytes(b'{"n":1}\n{"n":2}\n')
        self.assertEqual(self.reader.records("messages.jsonl"), [{"n": 1}, {"n": 2}])

    def test_unrecognized_paths_cannot_be_read(self):
        (self.run / "config.json").write_text("{}", encoding="utf-8")
        for path in ["config.json", "../state.json", r"code\v1.py", "/run.json",
                     "code/v0.json", "code/v4.py", "messages/foo.json", "code/v1.py:other"]:
            with self.subTest(path=path), self.assertRaises(ValidationError):
                self.reader.read(path)

    def test_incomplete_json_duplicate_keys_and_invalid_values_are_rejected(self):
        for raw in [b"{}", b"null\n", b'{"a":1,"a":2}\n', b'{"v":NaN}\n', b'\xff\n', b'\n']:
            (self.run / "events.jsonl").write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                self.reader.records("events.jsonl")

    def test_document_size_and_event_count_are_bounded(self):
        (self.run / "task.json").write_bytes(b" " * (MAX_BYTES + 1))
        with self.assertRaises(ValidationError):
            self.reader.read("task.json")
        (self.run / "messages.jsonl").write_bytes(b'{}\n' * 33)
        with self.assertRaises(ValidationError):
            self.reader.records("messages.jsonl")

    def test_external_links_are_never_valid_artifacts(self):
        private = self.root / "unused.json"
        private.write_text("{}", encoding="utf-8")
        alias = self.run / "task.json"
        try:
            alias.symlink_to(private)
        except OSError:
            self.skipTest("Symbolic links unavailable")
        with self.assertRaises(ValidationError):
            self.reader.read("task.json")

    def test_hard_linked_records_are_not_read(self):
        target = self.root / "private.txt"
        target.write_bytes(b"{}")
        try:
            (self.run / "run.json").hardlink_to(target)
        except OSError:
            self.skipTest("Hard links unavailable")
        with self.assertRaises(ValidationError):
            self.reader.document("run.json")
        self.assertEqual(target.read_bytes(), b"{}")

    def test_missing_and_invalid_records_are_distinct(self):
        self.assertFalse(self.reader.exists("run.json"))
        (self.run / "run.json").mkdir()
        with self.assertRaises(ValidationError):
            self.reader.exists("run.json")
        with self.assertRaises(ValidationError):
            self.reader.records("run.json")
