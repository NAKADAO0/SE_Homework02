"""A project is data. ZIP names never become filesystem paths."""

from io import BytesIO
import stat
import unittest
from unittest.mock import patch
import zipfile

from se02.domain import ValidationError
from se02.projects.archive import ProjectZip, selection


def zipped(*entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for path, data in entries:
            out.writestr(path, data)
    return buf.getvalue()


class ProjectArchiveTests(unittest.TestCase):
    def setUp(self):
        main = zipfile.ZipInfo("商店/src/main.py")
        main.external_attr = (stat.S_IFREG | 0o755) << 16
        self.original = zipped((main, b"\xef\xbb\xbfprint(1)\r\n"), ("商店/empty/", b""),
                               ("商店/.env", b"PASSWORD=private"),
                               ("商店/logo.png", bytes(range(256))),
                               ("商店/readme.md", "说明"), ("商店/src/util.py", "x = 1\n"))

    def test_round_trip_binary_empty_subdirectory_bom_and_permissions(self):
        archive = ProjectZip.read(self.original)
        items = {e["path"]: e for e in archive.catalog()}
        self.assertTrue(items["商店/src/main.py"]["editable"])
        self.assertFalse(items["商店/logo.png"]["editable"])
        self.assertFalse(items["商店/.env"]["editable"])
        scope = selection(archive, ["商店/src/main.py"], ["商店/src/extra.py"])
        self.assertEqual(scope, {"商店/src/main.py": "print(1)\r\n", "商店/src/extra.py": ""})
        updated = archive.export({"商店/src/main.py": "print(2)\r\n", "商店/src/extra.py": "a = 1\n"}, scope)
        with zipfile.ZipFile(BytesIO(self.original)) as a, zipfile.ZipFile(BytesIO(updated)) as b:
            self.assertEqual(set(a.namelist()) | {"商店/src/extra.py"}, set(b.namelist()))
            for path in a.namelist():
                if path != "商店/src/main.py":
                    self.assertEqual(a.read(path), b.read(path))
            self.assertEqual(b.read("商店/src/main.py"), b"\xef\xbb\xbfprint(2)\r\n")
            self.assertEqual((b.getinfo("商店/src/main.py").external_attr >> 16) & 0o777, 0o755)
            self.assertTrue(b.getinfo("商店/empty/").is_dir())
            self.assertEqual(b.read("商店/src/extra.py"), b"a = 1\n")
            self.assertIsNone(b.testzip())

    def test_traversal_duplicates_file_directory_conflicts_and_links(self):
        link = zipfile.ZipInfo("shortcut")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("../oops.py", "/root.py", "C:/bad.py", "CON.txt", "a//b",
                     "a/\u202eexe.py", "file. ", "foo:bar", "a/../a", "pkg/./foo.py", link):
            with self.subTest(path=name), self.assertRaises(ValidationError):
                ProjectZip.read(zipped((name, "1")))
        # Windows normalizes separators when writing. Check the original wire name.
        for unsafe in (b"x\\y.py", b"x\x00y.py"):
            with self.assertRaises(ValidationError):
                ProjectZip.read(zipped(("x/y.py", "1")).replace(b"x/y.py", unsafe))
        for names in [("X/a.py", "x/A.py"), ("a", "a/b.py"), ("a/b.py", "a"),
                      ("a/", "a"), ("a\u0301.py", "á.py"), ("foo", "foo/bar/")]:
            with self.subTest(names=names), self.assertRaises(ValidationError):
                ProjectZip.read(zipped(*[(k, "") for k in names]))

    def test_bad_zip_encryption_crc_and_expansion_limits(self):
        archive = zipped(("a.py", "payload" * 1000))
        damaged = bytearray(archive)
        damaged[damaged.index(b"PK\x01\x02") + 16] ^= 0x20
        locked = bytearray(archive)
        locked[locked.index(b"PK\x01\x02") + 8] |= 1
        for raw in [b"", b"bad", archive[:-16], damaged, locked, zipped(("empty/", ""))]:
            with self.subTest(size=len(raw)), self.assertRaises(ValidationError):
                ProjectZip.read(bytes(raw))
        for field in ("MAX_ARCHIVE", "MAX_TOTAL", "MAX_ENTRIES"):
            with patch("se02.projects.archive." + field, 2), self.assertRaises(ValidationError):
                ProjectZip.read(self.original)

    def test_private_generated_binary_and_unreadable_files_stay_local(self):
        paths = {".git/refs/main.py": "hidden", "app/.venv/init.py": "generated",
                 "node_modules/x.js": "third party", "credentials.json": "{}",
                 "debug.py": "api_key = 'private-name-0123456789'", "raw.py": b"x\0y",
                 "legacy.py": b"\xff", "long.py": "a" * 65537, "logo.png": b"data"}
        pkg = ProjectZip.read(zipped(*paths.items(), ("ok.py", "n=0")))
        self.assertEqual([x["path"] for x in pkg.catalog() if x["editable"]], ["ok.py"])
        for path in paths:
            with self.assertRaises(ValidationError):
                selection(pkg, [path], [])
        with self.assertRaises(ValidationError):
            ProjectZip.read(zipped(("asset.dat", b"abc12345")), secret="abc12345")

    def test_plain_config_password_and_embedded_login_are_not_sent(self):
        local = {"settings.yaml": "password: local-only-example\n",
                 "settings.ini": "client_secret=example-placeholder\n",
                 "db.py": 'dsn="postgresql://demo:example@localhost/inventory"\n',
                 "config.json": '{"token": "test-token-for-unit-test"}'}
        pkg = ProjectZip.read(zipped(*local.items(), ("safe.py", "password = get_input()\n")))
        self.assertEqual([x["path"] for x in pkg.catalog() if x["editable"]], ["safe.py"])
        for path in local:
            with self.assertRaises(ValidationError):
                selection(pkg, [path], [])

    def test_additions_and_final_size_include_utf8_bom(self):
        pkg = ProjectZip.read(self.original)
        target = "商店/src/main.py"
        with self.assertRaises(ValidationError):
            selection(pkg, [target], ["商店/src/\ud800.py"])
        with self.assertRaises(ValidationError):
            pkg.export({target: "x" * 65534}, selection(pkg, [target], []))

    def test_scope_and_output_cannot_overwrite_unselected_or_protected_entries(self):
        pkg = ProjectZip.read(self.original)
        target = "商店/src/main.py"
        for chosen, created in [([], []), ([target] * 2, []), (["missing.py"], []), ([target], ["../outside.py"]),
                                ([target], ["商店/.env"]), ([target], [target]), ([target], ["商店/logo.png/f.py"]),
                                ([target], ["商店/src/MAIN.PY"]), ([target], ["a.py", "A.py"])]:
            with self.subTest(created=created), self.assertRaises(ValidationError):
                selection(pkg, chosen, created)
        scope = selection(pkg, [target], [])
        for output in ({"商店/src/util.py": "x=2"}, {"商店/logo.png": "oops"}, {"a.py": "xx"},
                       {target: "x\x00y"}, {target: "a" * 70000}, {target: "print(1)\r\n"}):
            with self.assertRaises(ValidationError):
                pkg.export(output, scope)
        with patch("se02.projects.archive.MAX_CONTEXT", 4), self.assertRaises(ValidationError):
            selection(pkg, [target], [])
