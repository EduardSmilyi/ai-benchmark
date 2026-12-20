"""Loading and validating connection files and test plans."""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MODES = ("mcp", "acp")
AGENT_DRIVERS = ("acp", "claude-cli", "opencode-run")
API_FORMATS = ("openai", "anthropic")
SECRET_KEYS = re.compile(r"(api[_-]?key|token|secret|password|authorization)", re.I)


class ConfigError(Exception):
    pass


# --------------------------------------------------------------------------- JSON(C)

def strip_json_comments(text: str) -> str:
    """Remove // and /* */ comments and trailing commas, leaving strings intact."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(c)
            i += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def load_json(path: str | Path) -> Any:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"File not found: {p}")
    try:
        return json.loads(strip_json_comments(p.read_text(encoding="utf-8-sig")))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p}: invalid JSON ({e})") from e


# --------------------------------------------------------------------------- helpers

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
        return re.sub(r"\{([A-Za-z_][A-Za-z0-9_:]*)\}", rep, value)
    if isinstance(value, list):
        return [substitute(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, mapping) for k, v in value.items()}
    return value


def redact(value: Any) -> Any:
    """Copy of a config with anything that looks like a secret replaced by ***."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if SECRET_KEYS.search(str(k)) and not str(k).endswith("_env") and isinstance(v, str) and v:
                out[k] = "***"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and re.match(r"^(sk-|Bearer )", value):
        return "***"
    return value


def read_env_file(path: str | Path) -> dict[str, str]:
    """KEY=VALUE lines (as written by the local-agent plugin)."""
    env = {}
    p = Path(os.path.expandvars(os.path.expanduser(str(path))))
    if not p.is_file():
        raise ConfigError(f"env_file not found: {p}")
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if m:
            env[m.group(1)] = m.group(2)
    return env


def expand_path(value: str, base: Path) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(value)))
    return p if p.is_absolute() else (base / p).resolve()


def resolve_glob_path(value: str, base: Path) -> Path:
    """Path that may contain a glob (e.g. plugins/data/local-agent-*/env): first match wins."""
    expanded = os.path.expandvars(os.path.expanduser(value))
    if any(ch in expanded for ch in "*?["):
        p = Path(expanded)
        anchor = Path(p.anchor) if p.is_absolute() else base
        rel = str(p.relative_to(p.anchor)) if p.is_absolute() else expanded
        matches = sorted(anchor.glob(rel.replace("\\", "/")))
        if not matches:
            raise ConfigError(f"No file matches {value}")
        return matches[0]
    return expand_path(expanded, base)


# --------------------------------------------------------------------------- connection

@dataclass
class Connection:
    path: Path
    raw: dict
    mode: str
    name: str
    health_url: str | None
    context_window: int | None
    proxy: bool
    # mcp
    api: dict = field(default_factory=dict)
    # acp
    agent: dict = field(default_factory=dict)

    @property
    def api_key(self) -> str | None:
        """Key for the model API (mcp: api.*; acp: agent.* — only used to read /v1/models)."""
        cfg = self.api if self.mode == "mcp" else self.agent
        if cfg.get("api_key"):
            return cfg["api_key"]
        env_name = cfg.get("api_key_env")
        if env_name and os.environ.get(env_name):
            return os.environ[env_name]
        src = cfg.get("api_key_from_env_file")  # {"file": ".../env", "key": "ANTHROPIC_AUTH_TOKEN"}
        if src:
            return read_env_file(resolve_glob_path(src["file"], self.path.parent)).get(src["key"])
        return None

    def redacted(self) -> dict:
        return redact(copy.deepcopy(self.raw))


def load_connection(path: str | Path) -> Connection:
    p = Path(path).resolve()
    raw = load_json(p)
    if not isinstance(raw, dict):
        raise ConfigError(f"{p}: connection must be a JSON object")
    mode = raw.get("mode")
    if mode not in MODES:
        raise ConfigError(f"{p}: 'mode' must be one of {MODES}")
    conn = Connection(
        path=p,
        raw=raw,
        mode=mode,
        name=str(raw.get("name") or p.stem),
        health_url=raw.get("health_url"),
        context_window=raw.get("context_window"),
        proxy=bool(raw.get("proxy", True)),
    )
    if mode == "mcp":
        api = raw.get("api")
        if not isinstance(api, dict):
            raise ConfigError(f"{p}: mcp connection needs an 'api' object")
        if api.get("format", "openai") not in API_FORMATS:
            raise ConfigError(f"{p}: api.format must be one of {API_FORMATS}")
        for key in ("base_url", "model"):
            if not api.get(key):
                raise ConfigError(f"{p}: api.{key} is required")
        api.setdefault("format", "openai")
        api.setdefault("params", {})
        api.setdefault("headers", {})
        conn.api = api
        conn.proxy = True  # mcp always goes through the metering proxy
    else:
        agent = raw.get("agent")
        if not isinstance(agent, dict):
            raise ConfigError(f"{p}: acp connection needs an 'agent' object")
        if agent.get("driver") not in AGENT_DRIVERS:
            raise ConfigError(f"{p}: agent.driver must be one of {AGENT_DRIVERS}")
        cmd = agent.get("command")
        if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
            raise ConfigError(f"{p}: agent.command must be a non-empty list of strings")
        if conn.proxy and not agent.get("upstream_base_url"):
            raise ConfigError(f"{p}: agent.upstream_base_url is required when proxy is true")
        agent.setdefault("env", {})
        agent.setdefault("unset_env", [])
        agent.setdefault("redirect", {})
        conn.agent = agent
    return conn


# --------------------------------------------------------------------------- test plan

@dataclass
class PlanEntry:
    file: Path
    overrides: dict


@dataclass
class TestPlan:
    path: Path
    name: str
    mode: str
    description: str
    defaults: dict
    entries: list[PlanEntry]


def load_plan(path: str | Path) -> TestPlan:
    p = Path(path).resolve()
    raw = load_json(p)
    if not isinstance(raw, dict):
        raise ConfigError(f"{p}: test plan must be a JSON object")
    mode = raw.get("mode")
    if mode not in MODES:
        raise ConfigError(f"{p}: 'mode' must be one of {MODES}")
    tests = raw.get("tests")
    if not isinstance(tests, list) or not tests:
        raise ConfigError(f"{p}: 'tests' must be a non-empty list")
    entries = []
    for i, t in enumerate(tests):
        if isinstance(t, str):
            t = {"file": t}
        if not isinstance(t, dict) or not t.get("file"):
            raise ConfigError(f"{p}: tests[{i}] needs a 'file'")
        f = expand_path(t["file"], p.parent)
        if not f.is_file():
            raise ConfigError(f"{p}: tests[{i}] file not found: {f}")
        entries.append(PlanEntry(file=f, overrides={k: v for k, v in t.items() if k != "file"}))
    return TestPlan(
        path=p,
        name=str(raw.get("name") or p.stem),
        mode=mode,
        description=str(raw.get("description", "")),
        defaults=dict(raw.get("defaults", {})),
        entries=entries,
    )
