"""Connection files: how to reach a bare model (mcp) or an agent that uses it (acp)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from urllib.parse import urlsplit

from .jsonc import find_jsonc, load_json
from .values import MODES, ConfigError, read_env_file, redact, resolve_glob_path

AGENT_DRIVERS = ("acp", "claude-cli", "opencode-run")
API_FORMATS = ("openai", "anthropic")


@dataclass
class Connection:
    path: Path
    raw: dict
    mode: str
    name: str
    health_url: str | None
    context_window: int | None
    proxy: bool
    api: dict = field(default_factory=dict)  # mcp
    agent: dict = field(default_factory=dict)  # acp

    @property
    def settings(self) -> dict:
        """The block of the active mode."""
        return self.api if self.mode == "mcp" else self.agent

    @cached_property
    def api_key(self) -> str | None:
        """Key for the model API (acp: only used to read /v1/models)."""
        cfg = self.settings
        if cfg.get("api_key"):
            return cfg["api_key"]
        env_name = cfg.get("api_key_env")
        if env_name and os.environ.get(env_name):
            return os.environ[env_name]
        src = cfg.get("api_key_from_env_file")  # {"file": ".../env", "key": "ANTHROPIC_AUTH_TOKEN"}
        if src:
            return read_env_file(resolve_glob_path(src["file"], self.path.parent)).get(src["key"])
        return None

    @property
    def upstream_url(self) -> str | None:
        """Address of the real LLM server, which the metering proxy forwards to."""
        if self.mode == "mcp":
            u = urlsplit(self.api["base_url"])
            return f"{u.scheme}://{u.netloc}"
        return self.agent.get("upstream_base_url")

    @property
    def models_url(self) -> str | None:
        if self.mode == "mcp":
            return self.api["base_url"].rstrip("/") + "/models"
        base = (self.upstream_url or "").rstrip("/")
        if not base:
            return None
        return base + ("/models" if base.endswith("/v1") else "/v1/models")

    def redacted(self) -> dict:
        return redact(self.raw)


def load_connection(path: str | Path) -> Connection:
    p = find_jsonc(path).resolve()
    raw = load_json(p)
    if not isinstance(raw, dict):
        raise ConfigError(f"{p}: connection must be a JSON(C) object")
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
        proxy=mode == "mcp" or bool(raw.get("proxy", True)),  # mcp always goes through the metering proxy
    )
    if mode == "mcp":
        conn.api = _validated_api(p, raw.get("api"))
    else:
        conn.agent = _validated_agent(p, raw.get("agent"), conn.proxy)
    return conn


def _validated_api(p: Path, api: dict | None) -> dict:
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
    return api


def _validated_agent(p: Path, agent: dict | None, proxied: bool) -> dict:
    if not isinstance(agent, dict):
        raise ConfigError(f"{p}: acp connection needs an 'agent' object")
    if agent.get("driver") not in AGENT_DRIVERS:
        raise ConfigError(f"{p}: agent.driver must be one of {AGENT_DRIVERS}")
    cmd = agent.get("command")
    if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
        raise ConfigError(f"{p}: agent.command must be a non-empty list of strings")
    if proxied and not agent.get("upstream_base_url"):
        raise ConfigError(f"{p}: agent.upstream_base_url is required when proxy is true")
    agent.setdefault("env", {})
    agent.setdefault("unset_env", [])
    agent.setdefault("redirect", {})
    return agent
