import subprocess
import tempfile
import unittest
from pathlib import Path

from testgen.diff_parser import get_changed_functions, parse_diff


class DiffTests(unittest.TestCase):
    def git(self, root, *args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True)

    def test_lines(self):
        d = """diff --git a/mod.py b/mod.py
--- a/mod.py
+++ b/mod.py
@@ -10,4 +10,5 @@
 context
-old
+new
 context
+added
 context
"""
        self.assertEqual(parse_diff(d)[0].changed_lines, [11, 13])

    def fixture(self, original, revised, staged=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Fixture")
            self.git(root, "config", "user.email", "fixture@example.invalid")
            path = root / "src" / "mod.py"
            path.parent.mkdir()
            path.write_text(original, encoding="utf-8")
            self.git(root, "add", ".")
            self.git(root, "commit", "-qm", "baseline")
            path.write_text(revised, encoding="utf-8")
            if staged:
                self.git(root, "add", ".")
            return get_changed_functions(path)

    def test_body(self):
        old = "def same():\n    return 1\n\ndef updated():\n    return 2\n"
        self.assertEqual(self.fixture(old, old.replace("return 2", "return 3")), {(Path("src/mod.py"), "updated")})

    def test_method(self):
        old = "class Thing:\n    def same(self):\n        return 1\n    async def updated(self):\n        return 2\n"
        self.assertEqual(
            self.fixture(old, old.replace("return 2", "return 3"), True), {(Path("src/mod.py"), "updated")}
        )

    def test_class_field(self):
        old = "class Thing:\n    count = 1\n    def same(self):\n        return 1\n"
        self.assertEqual(self.fixture(old, old.replace("count = 1", "count = 2")), {(Path("src/mod.py"), "Thing")})

    def test_deleted_body_line(self):
        old = "def changed():\n    x = 1\n    return 2\n\ndef same():\n    return 1\n"
        self.assertEqual(self.fixture(old, old.replace("    x = 1\n", "")), {(Path("src/mod.py"), "changed")})

    def test_nested_body(self):
        old = "def outer():\n    def inner():\n        return 1\n    return inner()\n\ndef same():\n    return 0\n"
        self.assertEqual(self.fixture(old, old.replace("return 1", "return 2")), {(Path("src/mod.py"), "outer")})

    def test_decorator(self):
        old = "\ndef decorate(fn): return fn\n\n@decorate\ndef target():\n    return 1\n"
        self.assertEqual(self.fixture(old, old.replace("@decorate", "@decorate()")), {(Path("src/mod.py"), "target")})

    def test_no_added_defs_in_string(self):
        old = 'data = """\ntext\n"""\n'
        self.assertEqual(self.fixture(old, old.replace("text", "def imaginary(): pass")), set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
