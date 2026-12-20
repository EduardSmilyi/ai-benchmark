"""Drivers run one task and return a DriverResult. LLM traffic is metered by the proxy."""

from __future__ import annotations

from config.connection import Connection
from .acp import AcpDriver
from .api import ApiDriver
from .base import AgentDriver
from .claude_cli import ClaudeCliDriver
from .opencode_run import OpencodeRunDriver

AGENT_DRIVERS = {"acp": AcpDriver, "claude-cli": ClaudeCliDriver, "opencode-run": OpencodeRunDriver}


def create_driver(conn: Connection) -> ApiDriver | AgentDriver:
    return ApiDriver(conn) if conn.mode == "mcp" else AGENT_DRIVERS[conn.agent["driver"]](conn)
