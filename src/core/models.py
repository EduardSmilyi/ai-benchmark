"""Data passed between the session and the drivers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RunContext:
    run_dir: Path
    workspace: Path
    proxy_url: str | None
    timeout_s: float
    max_turns: int | None
    params: dict
    log: Callable[[str], None]


@dataclass
class DriverResult:
    status: str = "ok"  # ok | error | timeout | interrupted
    answer: str = ""  # final assistant text (last turn)
    answers: list[str] = field(default_factory=list)  # one per user turn (mcp)
    error: str | None = None
    exit_code: int | None = None
    agent_turns: int | None = None
    tool_calls: list[dict] = field(default_factory=list)  # [{name, input, status?}]
    tool_errors: int = 0
    agent_usage: dict = field(default_factory=dict)  # usage reported by the agent itself
    extra: dict = field(default_factory=dict)
