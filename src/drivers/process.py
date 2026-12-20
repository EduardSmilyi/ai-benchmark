"""Agent processes: command resolution, environment, proxy redirect, output reading, killing."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from config.connection import Connection
from config.values import ConfigError, read_env_file, resolve_glob_path, substitute
from core.models import RunContext


def resolve_command(cmd: list[str]) -> list[str]:
    """Find the executable; on Windows unwrap npm .cmd shims (cmd.exe garbles quoted arguments)."""
    exe = shutil.which(cmd[0])
    if not exe:
        raise ConfigError(f"Agent command not found on PATH: {cmd[0]}")
    low = exe.lower()
    if low.endswith((".cmd", ".bat")):
        text = Path(exe).read_text(encoding="utf-8", errors="replace")
        m = re.search(r'"%dp0%\\([^"]+?\.exe)"', text, re.I)
        if m:
            real = Path(exe).parent / m.group(1)
            if real.is_file():
                return [str(real), *cmd[1:]]
    if low.endswith(".ps1"):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *cmd[1:]]
    return [exe, *cmd[1:]]


def build_env(conn: Connection, ctx: RunContext) -> tuple[dict, dict]:
    """(environment for the agent, placeholder mapping)."""
    agent = conn.agent
    mapping = {
        "workspace": str(ctx.workspace),
        "run_dir": str(ctx.run_dir),
        "proxy_url": ctx.proxy_url or agent.get("upstream_base_url", "").rstrip("/"),
        "upstream_url": agent.get("upstream_base_url", "").rstrip("/"),
        "model": agent.get("model") or "",
    }
    # named paths (globs allowed), usable as {name} in command, args and env
    for name, value in (agent.get("paths") or {}).items():
        mapping[name] = str(resolve_glob_path(value, conn.path.parent))
    env = dict(os.environ)
    for name in agent.get("unset_env", []):
        env.pop(name, None)
    if agent.get("env_file"):
        env.update(read_env_file(resolve_glob_path(agent["env_file"], conn.path.parent)))
    env.update({k: str(v) for k, v in substitute(agent.get("env", {}), mapping).items()})
    redirect = agent.get("redirect", {})
    if ctx.proxy_url:
        for k, v in substitute(redirect.get("env", {}), mapping).items():
            env[k] = v if isinstance(v, str) else json.dumps(v)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env, mapping


def agent_args(conn: Connection, ctx: RunContext, mapping: dict, extra: list[str] | None = None) -> list[str]:
    agent = conn.agent
    args = resolve_command(substitute(agent["command"], mapping))
    args += substitute(agent.get("args", []), mapping)
    if ctx.proxy_url:
        args += substitute(agent.get("redirect", {}).get("args", []), mapping)
    return args + (extra or [])


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def start_process(args: list[str], env: dict, cwd: Path, stderr_path: Path, stdin=subprocess.PIPE) -> subprocess.Popen:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    with stderr_path.open("wb") as stderr:  # the child keeps its own handle
        return subprocess.Popen(args, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE,
                                stderr=stderr, creationflags=flags, bufsize=0)


class LineReader(threading.Thread):
    """Reads JSON lines from a pipe, logs them raw, and hands parsed objects to a callback."""

    def __init__(self, pipe, events_path: Path, on_obj):
        super().__init__(daemon=True)
        self.pipe, self.events_path, self.on_obj = pipe, events_path, on_obj

    def run(self) -> None:
        with self.events_path.open("ab") as log:
            for raw in iter(self.pipe.readline, b""):
                log.write(raw if raw.endswith(b"\n") else raw + b"\n")
                log.flush()
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    self.on_obj({"_non_json": line})
                    continue
                try:
                    self.on_obj(obj)
                except Exception as e:  # noqa: BLE001
                    self.on_obj({"_handler_error": f"{type(e).__name__}: {e}"})
