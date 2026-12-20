"""acp mode: an Agent Client Protocol agent (e.g. `opencode acp`) over JSON-RPC on stdio.

The harness is the ACP client: it opens a session in the run's workspace, sends the prompt,
streams session/update notifications, approves permission requests and serves fs requests
inside the workspace.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from ..config import Connection
from ..testcase import TestCase, render
from . import DriverResult, RunContext
from .agentproc import LineReader, agent_args, build_env, kill_tree, popen

PROTOCOL_VERSION = 1
WORKSPACE_RULE = ("\n\n---\nWork only inside the current working directory ({workspace}). "
                  "Do not ask questions; make reasonable assumptions and finish the whole task.")


class AcpClient:
    def __init__(self, proc, events_path: Path, workspace: Path, log):
        self.proc = proc
        self.workspace = workspace.resolve()
        self.log = log
        self._id = 0
        self._lock = threading.Lock()
        self._pending: dict[int, dict] = {}
        self.updates: list[dict] = []
        self.text: list[str] = []
        self.thought_chars = 0
        self.tool_calls: dict[str, dict] = {}
        self.permission_requests = 0
        self.fs_ops = 0
        self.usage: dict = {}
        self.reader = LineReader(proc.stdout, events_path, self._on_message)
        self.reader.start()

    # ---- transport
    def _send(self, obj: dict) -> None:
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def request(self, method: str, params: dict, timeout: float) -> Any:
        with self._lock:
            self._id += 1
            rid = self._id
            slot = {"event": threading.Event(), "result": None, "error": None}
            self._pending[rid] = slot
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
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
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _respond(self, rid: Any, result: Any = None, error: dict | None = None) -> None:
        msg: dict = {"jsonrpc": "2.0", "id": rid}
        if error:
            msg["error"] = error
        else:
            msg["result"] = result
        self._send(msg)

    # ---- incoming
    def _on_message(self, msg: dict) -> None:
        if "method" not in msg and "id" in msg:  # response
            slot = self._pending.pop(msg["id"], None)
            if slot:
                slot["result"], slot["error"] = msg.get("result"), msg.get("error")
                slot["event"].set()
            return
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "session/update":
            self._on_update(params.get("update") or {})
        elif "id" in msg:
            try:
                self._respond(msg["id"], self._handle_request(method, params))
            except Exception as e:  # noqa: BLE001
                self._respond(msg["id"], error={"code": -32603, "message": str(e)})

    def _inside(self, path: str) -> Path:
        p = Path(path)
        p = (self.workspace / p).resolve() if not p.is_absolute() else p.resolve()
        if p != self.workspace and self.workspace not in p.parents:
            raise PermissionError(f"path outside the workspace: {path}")
        return p

    def _handle_request(self, method: str, params: dict) -> Any:
        if method == "session/request_permission":
            self.permission_requests += 1
            opts = params.get("options") or []
            pick = next((o for o in opts if o.get("kind") == "allow_always"), None) or \
                next((o for o in opts if o.get("kind") == "allow_once"), None) or (opts[0] if opts else None)
            if not pick:
                return {"outcome": {"outcome": "cancelled"}}
            return {"outcome": {"outcome": "selected", "optionId": pick["optionId"]}}
        if method == "fs/read_text_file":
            self.fs_ops += 1
            lines = self._inside(params["path"]).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            start = max(0, int(params.get("line") or 1) - 1)
            limit = params.get("limit")
            return {"content": "".join(lines[start:start + int(limit)] if limit else lines[start:])}
        if method == "fs/write_text_file":
            self.fs_ops += 1
            p = self._inside(params["path"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(params.get("content", ""), encoding="utf-8")
            return None
        raise NotImplementedError(f"method not supported by the test client: {method}")

    def _on_update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        self.updates.append(u)
        content = u.get("content") or {}
        if kind == "agent_message_chunk" and isinstance(content, dict) and content.get("type") == "text":
            self.text.append(content.get("text", ""))
        elif kind == "agent_thought_chunk" and isinstance(content, dict):
            self.thought_chars += len(content.get("text", ""))
        elif kind in ("tool_call", "tool_call_update"):
            tid = u.get("toolCallId") or str(len(self.tool_calls))
            tc = self.tool_calls.setdefault(tid, {"id": tid, "name": None, "kind": None, "status": None, "input": None,
                                                  "exit": None, "logged": False})
            tc["name"] = u.get("title") or tc["name"]
            tc["kind"] = u.get("kind") or tc["kind"]
            tc["status"] = u.get("status") or tc["status"]
            if u.get("rawInput"):
                tc["input"] = u["rawInput"]
            meta = (u.get("rawOutput") or {}).get("metadata") if isinstance(u.get("rawOutput"), dict) else None
            if isinstance(meta, dict) and meta.get("exit") is not None:
                tc["exit"] = meta["exit"]
            if not tc["logged"] and (_detail(tc["input"]) or tc["status"] in ("completed", "failed")):
                tc["logged"] = True
                self.log(f"      · {tc['kind'] or 'tool'} {_brief(tc['name'], tc['input'])}")
        elif kind == "usage_update" or u.get("usage"):
            self.usage = u.get("usage") or u


def _detail(inp) -> str:
    if isinstance(inp, dict):
        for k in ("command", "filePath", "file_path", "path", "url", "query", "pattern", "description"):
            if inp.get(k):
                return str(inp[k]).replace("\n", " ")
    return ""


def _brief(title, inp) -> str:
    detail, title = _detail(inp), str(title or "")
    if detail and (detail.startswith(title) or title.startswith(detail[:40])):
        return detail[:110]
    return f"{title} {detail}".strip()[:110]


class AcpDriver:
    def __init__(self, conn: Connection):
        self.conn = conn

    def run(self, tc: TestCase, ctx: RunContext) -> DriverResult:
        res = DriverResult()
        env, mapping = build_env(self.conn, ctx)
        args = agent_args(self.conn, ctx, mapping)
        proc = popen(args, env, ctx.workspace, ctx.run_dir / "stderr.log")
        client = AcpClient(proc, ctx.run_dir / "agent_events.jsonl", ctx.workspace, ctx.log)
        prompt = render(tc.prompt, tc, {"workspace": str(ctx.workspace)}) + WORKSPACE_RULE.format(workspace=ctx.workspace)
        deadline = time.monotonic() + ctx.timeout_s
        session_id = None
        try:
            init = client.request("initialize", {
                "protocolVersion": PROTOCOL_VERSION,
                "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": False},
                "clientInfo": {"name": "localaitest", "version": "0.1.0"},
            }, timeout=120)
            res.extra["agent_info"] = (init or {}).get("agentInfo")
            new = client.request("session/new", {"cwd": str(ctx.workspace), "mcpServers": []}, timeout=120)
            session_id = new["sessionId"]
            res.extra["session_id"] = session_id
            model = self.conn.agent.get("model")
            if model:
                try:
                    client.request("session/set_model", {"sessionId": session_id, "modelId": model}, timeout=30)
                except Exception as e:  # noqa: BLE001
                    ctx.log(f"      (session/set_model not accepted: {e})")
            mode = self.conn.agent.get("session_mode")
            if mode:
                client.request("session/set_mode", {"sessionId": session_id, "modeId": mode}, timeout=30)
            out = client.request("session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
                                 timeout=max(1, deadline - time.monotonic()))
            res.extra["stop_reason"] = (out or {}).get("stopReason")
            if (out or {}).get("usage"):
                client.usage = out["usage"]
            if res.extra["stop_reason"] not in (None, "end_turn"):
                res.status = "error" if res.extra["stop_reason"] != "max_turn_requests" else "ok"
                res.error = f"stop reason: {res.extra['stop_reason']}"
        except TimeoutError as e:
            res.status, res.error = "timeout", str(e)
            if session_id:
                try:
                    client.notify("session/cancel", {"sessionId": session_id})
                    time.sleep(3)
                except OSError:
                    pass
        except KeyboardInterrupt:
            kill_tree(proc)
            raise
        except Exception as e:  # noqa: BLE001
            res.status, res.error = "error", f"{type(e).__name__}: {e}"
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                kill_tree(proc)
        res.exit_code = proc.returncode
        res.answer = "".join(client.text)
        res.answers = [res.answer]
        res.tool_calls = [{"name": t["name"] or t["kind"], "kind": t["kind"], "input": t["input"], "status": t["status"],
                           "exit": t["exit"]} for t in client.tool_calls.values()]
        # failed tool calls, plus shell commands that exited non-zero
        res.tool_errors = sum(1 for t in client.tool_calls.values()
                              if t["status"] == "failed" or (t["exit"] not in (None, 0)))
        res.agent_turns = None  # ACP does not report turns; see llm_requests and tool calls
        res.agent_usage = _usage(client.usage)
        res.extra.update({"permission_requests": client.permission_requests, "fs_ops": client.fs_ops,
                          "thought_chars": client.thought_chars, "updates": len(client.updates)})
        return res


def _usage(u: dict) -> dict:
    if not u:
        return {}
    return {"input_tokens_total": u.get("inputTokens") or u.get("input_tokens"),
            "output_tokens_total": u.get("outputTokens") or u.get("output_tokens"),
            "cached_tokens_total": u.get("cachedReadTokens") or u.get("cache_read_input_tokens"),
            "reasoning_tokens_total": u.get("thoughtTokens") or u.get("reasoning_tokens"),
            "raw": u}
