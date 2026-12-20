"""What all agent drivers share: prompt, process start, waiting with a timeout, tool-call labels."""

from __future__ import annotations

import subprocess
import time
from abc import ABC, abstractmethod
from collections.abc import Callable

from config.connection import Connection
from config.jsonc import write_json
from config.task import Task, render
from core.models import DriverResult, RunContext
from .process import LineReader, agent_args, build_env, kill_tree, start_process

WORKSPACE_RULE = ("\n\n---\nWork only inside the current working directory ({workspace}). "
                  "Do not ask questions; make reasonable assumptions and finish the whole task.")
_DETAIL_KEYS = ("command", "filePath", "file_path", "path", "url", "query", "pattern", "description")


def tool_detail(tool_input) -> str:
    """The most telling argument of a tool call: its command, path, URL …"""
    if not isinstance(tool_input, dict):
        return ""
    return next((str(tool_input[k]).replace("\n", " ") for k in _DETAIL_KEYS if tool_input.get(k)), "")


def agent_prompt(task: Task, ctx: RunContext) -> str:
    workspace = str(ctx.workspace)
    return render(task.prompt, task, {"workspace": workspace}) + WORKSPACE_RULE.format(workspace=workspace)


class AgentDriver(ABC):
    def __init__(self, conn: Connection):
        self.conn = conn

    @property
    def model(self) -> str | None:
        return self.conn.agent.get("model")

    @abstractmethod
    def run(self, task: Task, ctx: RunContext) -> DriverResult:
        """Run the task in ctx.workspace."""

    def start(self, ctx: RunContext, extra_args: list[str] | None = None, stdin=subprocess.PIPE) -> subprocess.Popen:
        env, mapping = build_env(self.conn, ctx)
        args = agent_args(self.conn, ctx, mapping, extra_args)
        write_json(ctx.run_dir / "agent_command.json", {"args": args, "cwd": str(ctx.workspace)})
        return start_process(args, env, ctx.workspace, ctx.run_dir / "stderr.log", stdin)

    @staticmethod
    def read_events(proc: subprocess.Popen, ctx: RunContext, on_event: Callable[[dict], None]) -> LineReader:
        reader = LineReader(proc.stdout, ctx.run_dir / "agent_events.jsonl", on_event)
        reader.start()
        return reader


class OneShotDriver(AgentDriver):
    """An agent command that gets one prompt, prints JSON event lines and exits."""

    def run_process(self, ctx: RunContext, res: DriverResult, extra_args: list[str], on_event: Callable[[dict], None],
                    stdin_text: str | None = None) -> None:
        """Run to the end or the timeout; sets status, error and exit code on `res`."""
        proc = self.start(ctx, extra_args, None if stdin_text is None else subprocess.PIPE)
        reader = self.read_events(proc, ctx, on_event)
        deadline = time.monotonic() + ctx.timeout_s
        try:
            if stdin_text is not None:
                self._send_prompt(proc, stdin_text)
            while proc.poll() is None:  # polling, because a blocking wait cannot be interrupted on Windows
                if time.monotonic() > deadline:
                    res.status, res.error = "timeout", f"timeout after {ctx.timeout_s / 60:g} min"
                    kill_tree(proc)
                    break
                time.sleep(0.5)
        except KeyboardInterrupt:
            kill_tree(proc)
            raise
        reader.join(timeout=10)
        res.exit_code = proc.returncode

    @staticmethod
    def _send_prompt(proc: subprocess.Popen, text: str) -> None:
        try:
            proc.stdin.write(text.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass  # the agent exited early: its exit code and stderr.log tell why
