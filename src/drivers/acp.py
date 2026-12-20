"""acp mode: an Agent Client Protocol agent (e.g. `opencode acp`) over JSON-RPC on stdio.

The harness is the ACP client: it opens a session in the run's workspace, sends the prompt,
streams session/update notifications, approves permission requests and serves fs requests
inside the workspace.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from version import __version__
from config.task import Task
from core.models import DriverResult, RunContext
from .base import AgentDriver, agent_prompt, tool_detail
from .process import kill_tree

PROTOCOL_VERSION = 1


class AcpClient:
    def __init__(self, proc: subprocess.Popen, workspace: Path, log: Callable[[str], None]):
        self.proc = proc
        self.workspace = workspace.resolve()
        self.log = log
        self._id = 0
        self._lock = threading.Lock()
        self._pending: dict[int, dict] = {}
        self.update_count = 0
        self.text: list[str] = []
        self.thought_chars = 0
        self.tool_calls: dict[str, dict] = {}
        self.permission_requests = 0
        self.fs_ops = 0
        self.usage: dict = {}

    # ---- transport
    def _send(self, obj: dict) -> None:
        data = (json.dumps({"jsonrpc": "2.0", **obj}, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def request(self, method: str, params: dict, timeout: float) -> Any:
        with self._lock:
            self._id += 1
            rid = self._id
            slot = {"event": threading.Event(), "result": None, "error": None}
            self._pending[rid] = slot
        self._send({"id": rid, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while not slot["event"].wait(0.5):
            if self.proc.poll() is not None:
                raise RuntimeError(f"agent exited with code {self.proc.returncode} during {method}")
            if time.monotonic() > deadline:
                raise TimeoutError(f"{method} timed out")
        if slot["error"]:
            raise RuntimeError(f"{method} failed: {slot['error']}")
        return slot["result"]

    def notify(self, method: str, params: dict) -> None:
        self._send({"method": method, "params": params})

    # ---- incoming
    def on_message(self, msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method is None:
            slot = self._pending.pop(msg.get("id"), None)
            if slot:
                slot["result"], slot["error"] = msg.get("result"), msg.get("error")
                slot["event"].set()
        elif method == "session/update":
            self._on_update(params.get("update") or {})
        elif "id" in msg:
            try:
                reply = {"result": self._handle_request(method, params)}
            except Exception as e:  # noqa: BLE001 - reported to the agent
                reply = {"error": {"code": -32603, "message": str(e)}}
            self._send({"id": msg["id"], **reply})

    def _inside(self, path: str) -> Path:
        p = (self.workspace / path).resolve()  # an absolute path replaces the workspace part
        if not p.is_relative_to(self.workspace):
            raise PermissionError(f"path outside the workspace: {path}")
        return p

    def _handle_request(self, method: str, params: dict) -> Any:
        if method == "session/request_permission":
            self.permission_requests += 1
            return {"outcome": _allow(params.get("options") or [])}
        if method == "fs/read_text_file":
            self.fs_ops += 1
            lines = self._inside(params["path"]).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            start = max(0, int(params.get("line") or 1) - 1)
            end = start + int(params["limit"]) if params.get("limit") else None
            return {"content": "".join(lines[start:end])}
        if method == "fs/write_text_file":
            self.fs_ops += 1
            p = self._inside(params["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(params.get("content", ""), encoding="utf-8")
            return None
        raise NotImplementedError(f"method not supported by the test client: {method}")

    def _on_update(self, u: dict) -> None:
        self.update_count += 1
        kind = u.get("sessionUpdate")
        content = u.get("content") or {}
        if kind == "agent_message_chunk" and isinstance(content, dict) and content.get("type") == "text":
            self.text.append(content.get("text", ""))
        elif kind == "agent_thought_chunk" and isinstance(content, dict):
            self.thought_chars += len(content.get("text", ""))
        elif kind in ("tool_call", "tool_call_update"):
            self._on_tool_call(u)
        elif kind == "usage_update" or u.get("usage"):
            self.usage = u.get("usage") or u

    def _on_tool_call(self, u: dict) -> None:
        tid = u.get("toolCallId") or str(len(self.tool_calls))
        tc = self.tool_calls.setdefault(tid, {"title": None, "kind": None, "status": None, "input": None,
                                              "exit": None, "logged": False})
        for key, value in (("title", u.get("title")), ("kind", u.get("kind")), ("status", u.get("status")),
                           ("input", u.get("rawInput"))):
            tc[key] = value or tc[key]
        output = u.get("rawOutput")
        meta = output.get("metadata") if isinstance(output, dict) else None
        if isinstance(meta, dict) and meta.get("exit") is not None:
            tc["exit"] = meta["exit"]
        if not tc["logged"] and (tool_detail(tc["input"]) or tc["status"] in ("completed", "failed")):
            tc["logged"] = True
            self.log(f"      · {tc['kind'] or 'tool'} {_label(tc['title'], tc['input'])}")


def _allow(options: list[dict]) -> dict:
    """Pick the most permissive option offered."""
    for kind in ("allow_always", "allow_once"):
        for o in options:
            if o.get("kind") == kind:
                return {"outcome": "selected", "optionId": o["optionId"]}
    return {"outcome": "selected", "optionId": options[0]["optionId"]} if options else {"outcome": "cancelled"}


def _label(title: str | None, tool_input: Any) -> str:
    """Title plus detail, without repeating a title that already is the command or path."""
    detail, title = tool_detail(tool_input), str(title or "")
    if detail and (detail.startswith(title) or title.startswith(detail[:40])):
        return detail[:110]
    return f"{title} {detail}".strip()[:110]


class AcpDriver(AgentDriver):
    def run(self, task: Task, ctx: RunContext) -> DriverResult:
        res = DriverResult()
        proc = self.start(ctx)
        client = AcpClient(proc, ctx.workspace, ctx.log)
        reader = self.read_events(proc, ctx, client.on_message)
        try:
            self._converse(client, agent_prompt(task, ctx), ctx, res)
        except TimeoutError as e:
            res.status, res.error = "timeout", str(e)
            self._cancel(client, res.extra.get("session_id"))
        except KeyboardInterrupt:
            kill_tree(proc)
            raise
        except Exception as e:  # noqa: BLE001 - a failed run must not stop the session
            res.status, res.error = "error", f"{type(e).__name__}: {e}"
        finally:
            self._shut_down(proc)
        reader.join(timeout=5)

        calls = list(client.tool_calls.values())
        res.exit_code = proc.returncode
        res.answer = "".join(client.text)
        res.answers = [res.answer]
        # counted by kind (execute, edit …): an ACP title is often the whole command line
        res.tool_calls = [{"name": t["kind"] or t["title"], "title": t["title"], "input": t["input"],
                           "status": t["status"], "exit": t["exit"]} for t in calls]
        # failed tool calls, plus shell commands that exited non-zero
        res.tool_errors = sum(t["status"] == "failed" or t["exit"] not in (None, 0) for t in calls)
        res.agent_usage = _usage(client.usage)
        res.extra.update({"permission_requests": client.permission_requests, "fs_ops": client.fs_ops,
                          "thought_chars": client.thought_chars, "updates": client.update_count})
        return res  # agent_turns stays None: ACP does not report turns

    def _converse(self, client: AcpClient, prompt: str, ctx: RunContext, res: DriverResult) -> None:
        deadline = time.monotonic() + ctx.timeout_s
        init = client.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": False},
            "clientInfo": {"name": "ai-benchmark", "version": __version__},
        }, timeout=120)
        res.extra["agent_info"] = (init or {}).get("agentInfo")
        session = client.request("session/new", {"cwd": str(ctx.workspace), "mcpServers": []}, timeout=120)
        session_id = res.extra["session_id"] = session["sessionId"]
        if self.model:
            try:
                client.request("session/set_model", {"sessionId": session_id, "modelId": self.model}, timeout=30)
            except Exception as e:  # noqa: BLE001 - optional in the protocol
                ctx.log(f"      (session/set_model not accepted: {e})")
        mode = self.conn.agent.get("session_mode")
        if mode:
            client.request("session/set_mode", {"sessionId": session_id, "modeId": mode}, timeout=30)
        out = client.request("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
                             timeout=max(1, deadline - time.monotonic())) or {}
        client.usage = out.get("usage") or client.usage
        stop = res.extra["stop_reason"] = out.get("stopReason")
        if stop not in (None, "end_turn"):
            res.status = "ok" if stop == "max_turn_requests" else "error"
            res.error = f"stop reason: {stop}"

    @staticmethod
    def _cancel(client: AcpClient, session_id: str | None) -> None:
        if session_id:
            try:
                client.notify("session/cancel", {"sessionId": session_id})
                time.sleep(3)
            except OSError:
                pass

    @staticmethod
    def _shut_down(proc: subprocess.Popen) -> None:
        """Closing stdin asks the agent to exit; kill it if it does not."""
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            kill_tree(proc)


def _usage(u: dict) -> dict:
    if not u:
        return {}
    return {"input_tokens_total": u.get("inputTokens") or u.get("input_tokens"),
            "output_tokens_total": u.get("outputTokens") or u.get("output_tokens"),
            "cached_tokens_total": u.get("cachedReadTokens") or u.get("cache_read_input_tokens"),
            "reasoning_tokens_total": u.get("thoughtTokens") or u.get("reasoning_tokens"),
            "raw": u}
