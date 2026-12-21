"""JSON files: reading JSON with comments, writing plain JSON."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .values import ConfigError

# A string literal, a // comment or a /* */ comment (an unclosed one runs to the end of the text).
_STRING_OR_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?(?:\*/|\Z)', re.S)
_STRING_OR_TRAILING_COMMA = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])', re.S)


def _keep_strings(m: re.Match) -> str:
    return m.group(0) if m.group(0).startswith('"') else ""


def strip_json_comments(text: str) -> str:
    """Remove // and /* */ comments and trailing commas, leaving strings intact."""
    return _STRING_OR_TRAILING_COMMA.sub(_keep_strings, _STRING_OR_COMMENT.sub(_keep_strings, text))


def find_jsonc(path: str | Path) -> Path:
    """The file to read for a JSONC config path.

    An existing path is used as given. Otherwise a missing ``x.json`` or ``x`` falls back to
    ``x.jsonc`` (and a bare ``x`` also to ``x.json``), so commands written before the files
    were renamed keep working.
    """
    p = Path(path)
    if p.is_file():
        return p
    if p.suffix == ".json":
        candidates = [p.with_suffix(".jsonc")]
    elif not p.suffix:
        candidates = [p.with_name(p.name + ".jsonc"), p.with_name(p.name + ".json")]
    else:
        candidates = []
    return next((c for c in candidates if c.is_file()), p)


def load_json(path: str | Path) -> Any:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"File not found: {p}")
    try:
        return json.loads(strip_json_comments(p.read_text(encoding="utf-8-sig")))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p}: invalid JSON ({e})") from e


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
