"""Values inside config files: {placeholders}, secrets, env files and paths."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

MODES = ("mcp", "acp")
SECRET_KEYS = re.compile(r"(api[_-]?key|token|secret|password|authorization)", re.I)
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_:]*)\}")


class ConfigError(Exception):
    """A problem in the user's files or options; shown without a traceback."""


def substitute(value: Any, mapping: dict[str, str]) -> Any:
    """Replace {placeholders} recursively in strings; unknown ones stay as they are."""
    if isinstance(value, str):
        def rep(m: re.Match) -> str:
            key = m.group(1)
            if key in mapping:
                return str(mapping[key])
            if key.startswith("env:"):
                return os.environ.get(key[4:], "")
            return m.group(0)
        return _PLACEHOLDER.sub(rep, value)
    if isinstance(value, list):
        return [substitute(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, mapping) for k, v in value.items()}
    return value


def redact(value: Any) -> Any:
    """Copy of a config with anything that looks like a secret replaced by ***."""
    if isinstance(value, dict):
        return {k: "***" if isinstance(v, str) and v and SECRET_KEYS.search(str(k)) and not str(k).endswith("_env")
                else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and value.startswith(("sk-", "Bearer ")):
        return "***"
    return value


def _expand(value: str | Path) -> str:
    return os.path.expandvars(os.path.expanduser(str(value)))


def read_env_file(path: str | Path) -> dict[str, str]:
    """KEY=VALUE lines (as written by the local-agent plugin)."""
    p = Path(_expand(path))
    if not p.is_file():
        raise ConfigError(f"env_file not found: {p}")
    return dict(re.findall(r"^[^\S\n]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$", p.read_text(encoding="utf-8-sig"), re.M))


def expand_path(value: str, base: Path) -> Path:
    p = Path(_expand(value))
    return p if p.is_absolute() else (base / p).resolve()


def resolve_glob_path(value: str, base: Path) -> Path:
    """Path that may contain a glob (e.g. plugins/data/local-agent-*/env): first match wins."""
    p = Path(_expand(value))
    if not any(ch in str(p) for ch in "*?["):
        return expand_path(value, base)
    anchor, pattern = (Path(p.anchor), p.relative_to(p.anchor)) if p.is_absolute() else (base, p)
    matches = sorted(anchor.glob(pattern.as_posix()))
    if not matches:
        raise ConfigError(f"No file matches {value}")
    return matches[0]
