import subprocess
import tempfile
import unittest
from pathlib import Path

from testgen.diff_parser import parse_diff


class CLI(unittest.TestCase):
    def test_cli(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)

            def git(*a):
                subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)

            git("init", "-q")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.invalid")
            p = root / "mod.py"
            p.write_text("def untouched():\n    return 1\n\ndef changed():\n    return 2\n")
            git("add", ".")
            git("commit", "-qm", "baseline")
            p.write_text("def untouched():\n    return 1\n\ndef changed():\n    return 3\n")
            import sys

            res = subprocess.run(
                [sys.executable, "-B", "-m", "testgen", "generate", str(p), "--diff", "--dry-run"],
                cwd=root,
                text=True,
                capture_output=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("test_changed", res.stdout)
            self.assertNotIn("test_untouched", res.stdout)
            self.assertFalse((root / "test_mod.py").exists())

    def test_plus_marker(self):
        d = """diff --git a/mod.py b/mod.py
--- a/mod.py
+++ b/mod.py
@@ -1 +1,2 @@
 text
+++some text
"""
        self.assertEqual(parse_diff(d)[0].changed_lines, [2])


if __name__ == "__main__":
    unittest.main(verbosity=2)


def test_combined_same_stem_body_only(tmp_path):
    import sys

    first = tmp_path / "src" / "pkg_a" / "util.py"
    second = tmp_path / "src" / "pkg_b" / "util.py"
    for p in (first, second):
        p.parent.mkdir(parents=True)
    first.write_text("def unchanged():\n    return 1\n\ndef changed():\n    return 2\n")
    second.write_text("def other():\n    return 9\n")

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-qm", "baseline")
    first.write_text("def unchanged():\n    return 1\n\ndef changed():\n    return 3\n")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "testgen", "generate", str(first), "--diff", "--dry-run"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "test_changed" in result.stdout
    assert "test_unchanged" not in result.stdout
    assert "test_other" not in result.stdout
    unchanged_result = subprocess.run(
        [sys.executable, "-B", "-m", "testgen", "generate", str(second), "--diff", "--dry-run"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert unchanged_result.returncode == 0, unchanged_result.stderr
    assert "No changed Python files" in unchanged_result.stdout
    assert "def test_" not in unchanged_result.stdout
    assert not list(tmp_path.rglob("test_*.py"))


def test_diff_only_generates_functions_changed_in_each_file(tmp_path):
    import sys

    first = tmp_path / "src" / "pkg_a" / "calc_a.py"
    second = tmp_path / "src" / "pkg_b" / "calc_b.py"
    initial = "def shared() -> int:\n    return 1\n\ndef adjust() -> int:\n    return 2\n"
    for path in (first, second):
        path.parent.mkdir(parents=True)
        path.write_text(initial, encoding="utf-8")

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-qm", "baseline")
    first.write_text(initial.replace("return 1", "return 3"), encoding="utf-8")
    second.write_text(initial.replace("return 2", "return 4"), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "testgen", "generate", "src", "--diff", "--dry-run", "--max-tests", "2"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("def test_shared_") == 2
    assert result.stdout.count("def test_adjust_") == 2
    assert result.stdout.count("def test_") == 4
    before_second, second_output = result.stdout.split("Auto-generated tests for pkg_b.calc_b.")
    first_output = before_second.split("Auto-generated tests for pkg_a.calc_a.")[1]
    assert "def test_shared_" in first_output and "def test_adjust_" not in first_output
    assert "def test_adjust_" in second_output and "def test_shared_" not in second_output
    assert not list(tmp_path.rglob("test_*.py"))


def _changed_module_dry_run(tmp_path, original, revised):
    import sys

    source = tmp_path / "src" / "pkg" / "sample.py"
    source.parent.mkdir(parents=True)
    source.write_text(original, encoding="utf-8")

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-qm", "baseline")
    source.write_text(revised, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-B", "-m", "testgen", "generate", "src", "--diff", "--dry-run"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.rglob("test_*.py"))
    return result.stdout, source


def test_diff_qualified_method_only(tmp_path):
    original = (
        "def shared():\n    return 0\n\n"
        "class Alpha:\n    def shared(self):\n        return 1\n\n"
        "class Beta:\n    def shared(self):\n        return 2\n"
    )
    output, source = _changed_module_dry_run(tmp_path, original, original.replace("return 1", "return 3"))
    from testgen.diff_parser import get_changed_functions

    relative = Path("src/pkg/sample.py")
    assert get_changed_functions(source) == {(relative, "shared")}
    assert get_changed_functions(source, qualified=True) == {(relative, "Alpha.shared")}
    assert "def test_Alpha_" in output
    assert "def test_Alpha_shared_" in output
    assert "def test_Beta_" not in output
    assert "def test_shared_" not in output


def test_diff_module_only_change_no_unrelated_stubs(tmp_path):
    original = "STATUS = 1\n\ndef unchanged():\n    return 1\n"
    output, _ = _changed_module_dry_run(tmp_path, original, original.replace("STATUS = 1", "STATUS = 2"))
    assert "def test_" not in output


def test_diff_qualified_deletion_only_method(tmp_path):
    original = (
        "class Alpha:\n    def shared(self):\n        value = 1\n        return 2\n\n"
        "class Beta:\n    def shared(self):\n        return 3\n"
    )
    output, source = _changed_module_dry_run(tmp_path, original, original.replace("        value = 1\n", ""))
    from testgen.diff_parser import get_changed_functions

    assert get_changed_functions(source, qualified=True) == {(Path("src/pkg/sample.py"), "Alpha.shared")}
    assert "def test_Alpha_shared_" in output
    assert "def test_Beta_" not in output


def _git_fixture(root):
    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-qm", "baseline")
    return git


def _run_generate(root, *options):
    import sys

    return subprocess.run(
        [sys.executable, "-B", "-m", "testgen", "generate", "src", "--diff", *options],
        cwd=root,
        capture_output=True,
        text=True,
    )


def test_diff_whole_file_removed_no_unrelated_generation(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    removed = source / "removed.py"
    removed.write_text("def removed():\n    return 0\n", encoding="utf-8")
    (source / "kept.py").write_text("def kept():\n    return 1\n", encoding="utf-8")
    git = _git_fixture(tmp_path)
    removed.unlink()
    result = _run_generate(tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "def test_" not in result.stdout
    assert "No changed Python files" in result.stdout
    git("add", "src/removed.py")
    staged = _run_generate(tmp_path, "--dry-run")
    assert staged.returncode == 0, staged.stderr
    assert "def test_" not in staged.stdout
    assert "No changed Python files" in staged.stdout
    git("commit", "-qm", "delete removed")
    clean = _run_generate(tmp_path, "--dry-run")
    assert clean.returncode == 0, clean.stderr
    assert "def test_kept_" in clean.stdout
    assert not list(tmp_path.rglob("test_*.py"))


def test_diff_output_collision_refuses_writes_with_overwrite(tmp_path):
    first = tmp_path / "src" / "a" / "calc.py"
    second = tmp_path / "src" / "b" / "calc.py"
    independent = tmp_path / "src" / "b" / "independent.py"
    for source in (first, second, independent):
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("def initial():\n    return 1\n", encoding="utf-8")
    sentinel = tmp_path / "tests" / "test_calc.py"
    sentinel.parent.mkdir()
    sentinel.write_bytes(b"# Existing unrelated test sentinel\n")
    before = sentinel.read_bytes()
    git = _git_fixture(tmp_path)
    first.write_text("def initial():\n    return 2\n", encoding="utf-8")
    second.write_text("def initial():\n    return 3\n", encoding="utf-8")
    independent.write_text("def initial():\n    return 4\n", encoding="utf-8")
    for options in (("--overwrite",), ("--overwrite", "--dry-run"), ("--overwrite", "--output", "tests")):
        result = _run_generate(tmp_path, *options)
        assert result.returncode != 0
        combined = (result.stdout + result.stderr).replace("\\", "/")
        assert "src/a/calc.py" in combined and "src/b/calc.py" in combined
        assert "tests/test_calc.py" in combined and "--output" in combined
        assert sentinel.read_bytes() == before
        assert not (tmp_path / "tests" / "test_independent.py").exists()
        assert list(tmp_path.rglob("test_*.py")) == [sentinel]

    # The unchanged sibling still makes the selected source's destination ambiguous.
    git("restore", "--", "src/b/calc.py", "src/b/independent.py")
    result = _run_generate(tmp_path, "--overwrite")
    assert result.returncode != 0
    assert sentinel.read_bytes() == before
    assert list(tmp_path.rglob("test_*.py")) == [sentinel]

    # Explicitly separate destinations for individual sources, as the diagnostic suggests.
    import sys

    second.write_text("def initial():\n    return 3\n", encoding="utf-8")
    for package, source in (("a", first), ("b", second)):
        separate = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "testgen",
                "generate",
                str(source),
                "--diff",
                "--overwrite",
                "--output",
                str(tmp_path / "out" / package),
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert separate.returncode == 0, separate.stderr
        saved = tmp_path / "out" / package / "test_calc.py"
        assert f"Auto-generated tests for {package}.calc." in saved.read_text(encoding="utf-8")
    assert sentinel.read_bytes() == before


def test_diff_rename_only_no_unrelated_generation(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "old.py").write_text("def renamed():\n    return 1\n", encoding="utf-8")
    (source / "kept.py").write_text("def kept():\n    return 1\n", encoding="utf-8")
    git = _git_fixture(tmp_path)
    git("mv", "src/old.py", "src/new.py")
    result = _run_generate(tmp_path, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "No changed Python files" in result.stdout
    assert "def test_" not in result.stdout
    assert not list(tmp_path.rglob("test_*.py"))
