"""acp mode: Claude Code in print mode (`claude -p --output-format stream-json`) on the local model.

Runs `claude` directly with the local-agent env file (what `claude-local` does) so the
harness can point ANTHROPIC_BASE_URL at its metering proxy.
"""

from __future__ import annotations

import json
import threading
import time

from ..config import Connection
from ..testcase import TestCase, render
from . import DriverResult, RunContext
from .acp_driver import WORKSPACE_RULE
from .agentproc import LineReader, agent_args, build_env, kill_tree, popen


class ClaudeCliDriver:
    def __init__(self, conn: Connection):
        self.conn = conn

    def run(self, tc: TestCase, ctx: RunContext) -> DriverResult:
        res = DriverResult()
        env, mapping = build_env(self.conn, ctx)
        extra = ["-p", "--output-format", "stream-json", "--verbose"]
        if ctx.max_turns:
            extra += ["--max-turns", str(ctx.max_turns)]
        if self.conn.agent.get("model"):
            extra += ["--model", self.conn.agent["model"]]
        args = agent_args(self.conn, ctx, mapping, extra)
        prompt = render(tc.prompt, tc, {"workspace": str(ctx.workspace)}) + WORKSPACE_RULE.format(workspace=ctx.workspace)

        state = {"result": None, "texts": [], "tools": {}, "errors": 0, "init": None}
        lock = threading.Lock()

        def on_obj(o: dict) -> None:
            t = o.get("type")
            with lock:
                if t == "system" and o.get("subtype") == "init":
                    state["init"] = {k: o.get(k) for k in ("model", "cwd", "tools", "claude_code_version", "permissionMode")}
                elif t == "assistant":
                    for blk in (o.get("message") or {}).get("content") or []:
                        if blk.get("type") == "text" and blk.get("text"):
                            state["texts"].append(blk["text"])
                        elif blk.get("type") == "tool_use":
                            state["tools"][blk.get("id")] = {"name": blk.get("name"), "input": blk.get("input"), "status": None}
                            ctx.log(f"      · tool {blk.get('name')} {_brief(blk.get('input'))}")
                elif t == "user":
                    content = (o.get("message") or {}).get("content")
                    for blk in content if isinstance(content, list) else []:
                        if blk.get("type") == "tool_result":
                            tool = state["tools"].get(blk.get("tool_use_id"))
                            failed = bool(blk.get("is_error"))
                            if tool:
                                tool["status"] = "failed" if failed else "completed"
                            if failed:
                                state["errors"] += 1
                elif t == "result":
                    state["result"] = o

        proc = popen(args, env, ctx.workspace, ctx.run_dir / "stderr.log")
        reader = LineReader(proc.stdout, ctx.run_dir / "agent_events.jsonl", on_obj)
        reader.start()
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
            deadline = time.monotonic() + ctx.timeout_s
            while proc.poll() is None:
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
        r = state["result"] or {}
        res.answer = r.get("result") or (state["texts"][-1] if state["texts"] else "")
        res.answers = [res.answer]
        res.agent_turns = r.get("num_turns")
        res.tool_calls = [{"name": v["name"], "input": v["input"], "status": v["status"]} for v in state["tools"].values()]
        res.tool_errors = state["errors"]
        u = r.get("usage") or {}
        if u:
            res.agent_usage = {"input_tokens_total": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                               + (u.get("cache_creation_input_tokens") or 0),
                               "output_tokens_total": u.get("output_tokens"),
                               "cached_tokens_total": u.get("cache_read_input_tokens"), "raw": u}
        res.extra.update({"agent_init": state["init"], "result_subtype": r.get("subtype"),
                          "agent_duration_ms": r.get("duration_ms"), "agent_duration_api_ms": r.get("duration_api_ms")})
        if res.status == "ok":
            if not r:
                res.status, res.error = "error", f"agent exited with code {proc.returncode} without a result (see stderr.log)"
            elif r.get("is_error") or r.get("subtype") not in ("success", None):
                res.status = "error"
                res.error = f"{r.get('subtype')}: {str(r.get('result') or r.get('errors') or '')[:300]}"
        return res


def _brief(inp) -> str:
    if not isinstance(inp, dict):
        return ""
    for k in ("file_path", "path", "command", "pattern", "url", "query", "description"):
        if inp.get(k):
            return str(inp[k]).replace("\n", " ")[:90]
    return json.dumps(inp, ensure_ascii=False)[:90]
