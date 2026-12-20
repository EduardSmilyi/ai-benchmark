"""Looking at the files a run produced, without dependency and build folders."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

SKIP_DIRS = {"node_modules", ".git", "bin", "obj", "dist", ".astro", ".venv", "venv", "__pycache__",
             ".next", ".cache", "build", "target", ".idea", ".vs", "staticfiles"}
CODE_EXT = {".py", ".cs", ".csproj", ".sln", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".astro", ".html",
            ".css", ".scss", ".json", ".md", ".toml", ".yml", ".yaml", ".sh", ".ps1", ".sql", ".vue", ".svelte",
            ".java", ".go", ".rs", ".c", ".cpp", ".h", ".hpp", ".txt", ".cfg", ".ini", ".xml"}


def walk_files(ws: Path) -> Iterator[Path]:
    """All files of the workspace; SKIP_DIRS are not even entered."""
    for root, dirs, names in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            yield Path(root) / name


def find_files(ws: Path, pattern: str) -> list[Path]:
    """Glob that skips SKIP_DIRS unless the pattern names them explicitly (e.g. dist/*.html)."""
    skip = SKIP_DIRS - set(re.split(r"[\\/]", pattern))
    return [p for p in sorted(ws.glob(pattern)) if skip.isdisjoint(p.relative_to(ws).parts[:-1])]


def list_files(ws: Path, limit: int = 250) -> str:
    """File list of the workspace for the judge prompt."""
    if not ws.is_dir():
        return "workspace/ is empty."
    files = [f"  workspace/{p.relative_to(ws).as_posix()} ({p.stat().st_size} B)"
             for p in sorted(walk_files(ws)) if p.name != "db.sqlite3"]
    if not files:
        return "workspace/ contains no files."
    more = f"\n  … and {len(files) - limit} more" if len(files) > limit else ""
    return "Files in workspace/ (dependency and build folders omitted):\n" + "\n".join(files[:limit]) + more


def scan_workspace(ws: Path) -> dict:
    """Number of code files and lines, in total and by extension."""
    files = 0
    by_ext: dict[str, int] = {}
    for p in walk_files(ws):
        ext = p.suffix.lower()
        if ext not in CODE_EXT:
            continue
        files += 1
        try:
            with p.open("rb") as f:
                lines = sum(1 for _ in f)
        except OSError:
            lines = 0
        by_ext[ext] = by_ext.get(ext, 0) + lines
    return {"files": files, "lines": sum(by_ext.values()),
            "lines_by_ext": dict(sorted(by_ext.items(), key=lambda kv: -kv[1]))}
