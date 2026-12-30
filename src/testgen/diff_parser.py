"""Git diff parser — extract changed functions/classes from git diffs."""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ChangedUnit:
    """A function or class that was changed in a diff."""

    file_path: Path
    name: str
    line_start: int
    line_end: int


@dataclass
class DiffHunk:
    """A single hunk from a git diff."""

    file_path: Path
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    changed_lines: list[int] = field(default_factory=list)
    deleted_lines: list[int] = field(default_factory=list)


_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")
_FUNC_RE = re.compile(r"^\+\s*(?:async\s+)?def\s+(\w+)")
_CLASS_RE = re.compile(r"^\+\s*class\s+(\w+)")
_DEF_RE = re.compile(r"^\+\s*(?:async\s+)?def\s+(\w+)|^\+\s*class\s+(\w+)")


def _run_git_diff(target: Path, cached: bool = False) -> str:
    """Run git diff and return the output."""
    cmd = ["git", "diff"]
    if cached:
        cmd.append("--cached")
    try:
        # target may be a file; cwd must be a directory
        work_dir = str(target) if target.is_dir() else str(target.parent)
        result = subprocess.run(
            cmd,
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return ""


def _run_git_diff_head(target: Path) -> str:
    """Try git diff HEAD first, fall back to git diff --cached."""
    output = _run_git_diff(target)
    if not output.strip():
        output = _run_git_diff(target, cached=True)
    return output


def parse_diff(diff_text: str) -> list[DiffHunk]:
    """Parse unified diff output into DiffHunk objects."""
    hunks: list[DiffHunk] = []
    current_file: Path | None = None
    hunk: DiffHunk | None = None
    old_line = new_line = 0

    for line in diff_text.splitlines():
        # File path detection
        if line.startswith("diff --git"):
            hunk = None
            current_file = None
            # Extract path from "diff --git a/path b/path"
            parts = line.split(" b/", 1)
            if len(parts) == 2:
                current_file = Path(parts[1].split()[0])
            continue

        if hunk is None and line.startswith("--- a/"):
            continue

        if hunk is None and line.startswith("+++ b/"):
            path_str = line[6:].strip()
            if path_str != "/dev/null":
                current_file = Path(path_str)
            continue

        # Hunk header
        match = _HUNK_RE.match(line)
        if match and current_file:
            old_start = int(match.group(1))
            old_count = int(match.group(2) or "1")
            new_start = int(match.group(3))
            new_count = int(match.group(4) or "1")
            hunk = DiffHunk(
                file_path=current_file,
                old_start=old_start,
                old_count=old_count,
                new_start=new_start,
                new_count=new_count,
            )
            hunks.append(hunk)
            old_line, new_line = old_start, new_start
            continue

        if hunk is None:
            continue
        if line.startswith("+"):
            hunk.changed_lines.append(new_line)
            new_line += 1
        elif line.startswith("-"):
            hunk.deleted_lines.append(old_line)
            old_line += 1
        elif line.startswith(" "):
            old_line += 1
            new_line += 1
        # A backslash marker (no newline at EOF) consumes neither line.

    return hunks


_Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _contains_line(node: _Definition, line: int) -> bool:
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    return start <= line <= (node.end_lineno or node.lineno)


def _unit_names(tree: ast.Module, lines: set[int]) -> set[str]:
    """Match the top-level units and direct methods handled by ModuleAnalyzer."""
    names: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for line in lines:
            if not _contains_line(node, line):
                continue
            if isinstance(node, ast.ClassDef):
                methods = [
                    f"{node.name}.{child.name}"
                    for child in node.body
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and _contains_line(child, line)
                ]
                names.update(methods or [node.name])
            else:
                names.add(node.name)
    return names


def get_changed_functions(target: Path, *, qualified: bool = False) -> set[tuple[Path, str]]:
    """Get changed units as (file_path, name) pairs.

    By default, methods retain their historical bare names. Request
    qualified names to distinguish methods of different classes.
    """
    diff_text = _run_git_diff(target)
    cached = not diff_text.strip()
    if cached:
        diff_text = _run_git_diff(target, cached=True)
    if not diff_text.strip():
        return set()

    work_dir = target if target.is_dir() else target.parent
    try:
        root_result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=work_dir, capture_output=True, text=True, timeout=30,
        )
        if root_result.returncode:
            return set()
        root = Path(root_result.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return set()

    changed: set[tuple[Path, str]] = set()
    for hunk in parse_diff(diff_text):
        if hunk.file_path.suffix != ".py":
            continue
        source = root / hunk.file_path
        try:
            tree = ast.parse(source.read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue
        names = _unit_names(tree, set(hunk.changed_lines))
        if hunk.deleted_lines:
            # Match deletion lines against the actual old Git version, not an
            # adjacent new-line guess; only retain units that still exist.
            old_ref = f"HEAD:{hunk.file_path.as_posix()}" if cached else f":{hunk.file_path.as_posix()}"
            try:
                old = subprocess.run(
                    ["git", "show", old_ref], cwd=root, capture_output=True, timeout=30,
                )
                if old.returncode == 0:
                    old_names = _unit_names(ast.parse(old.stdout), set(hunk.deleted_lines))
                    existing: set[str] = set()
                    for node in tree.body:
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                            existing.add(node.name)
                        if isinstance(node, ast.ClassDef):
                            existing.update(
                                f"{node.name}.{child.name}" for child in node.body
                                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                            )
                    names.update(old_names & existing)
            except (OSError, subprocess.TimeoutExpired, SyntaxError, ValueError):
                pass
        changed.update(
            (hunk.file_path, name if qualified else name.rsplit(".", 1)[-1])
            for name in names
        )
    return changed


def has_tracked_diff(target: Path) -> bool:
    """Distinguish an actual tracked diff from the clean/non-Git fallback."""
    return bool(_run_git_diff_head(target).strip())


def get_changed_files(target: Path) -> set[Path]:
    """Get a set of file paths that have changes."""
    diff_text = _run_git_diff_head(target)
    if not diff_text.strip():
        return set()

    files: set[Path] = set()
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            path_str = line[6:].strip()
            if path_str != "/dev/null":
                files.add(Path(path_str))

    return files
