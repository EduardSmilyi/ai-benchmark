"""Drivers run one test case and return a DriverResult. LLM traffic is metered by the proxy."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RunContext:
    run_dir: Path
    workspace: Path
    proxy_url: str | None
    timeout_s: float
    max_turns: int | None
    params: dict
    log: Any  # callable(str)


@dataclass
class DriverResult:
    status: str = "ok"  # ok | error | timeout | interrupted
    answer: str = ""  # final assistant text (last turn)
    answers: list[str] = field(default_factory=list)  # one per user turn (mcp)
    error: str | None = None
    exit_code: int | None = None
    agent_turns: int | None = None
    tool_calls: list[dict] = field(default_factory=list)  # [{name, input, error?}]
    tool_errors: int = 0
    agent_usage: dict = field(default_factory=dict)  # usage reported by the agent itself
    extra: dict = field(default_factory=dict)


def get_driver(mode: str, driver: str | None):
    if mode == "mcp":
        from .api_driver import ApiDriver
        return ApiDriver
    if driver == "acp":
        from .acp_driver import AcpDriver
        return AcpDriver
    if driver == "claude-cli":
        from .claude_cli import ClaudeCliDriver
        return ClaudeCliDriver
    if driver == "opencode-run":
        from .opencode_run import OpencodeRunDriver
        return OpencodeRunDriver
    raise ValueError(f"Unknown driver {driver!r}")
