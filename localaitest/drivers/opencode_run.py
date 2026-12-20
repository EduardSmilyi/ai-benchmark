"""acp mode fallback: `opencode run --format json` (one-shot, JSON event lines on stdout)."""

from __future__ import annotations

import threading
import time

from ..config import Connection
from ..testcase import TestCase, render
from . import DriverResult, RunContext
from .acp_driver import WORKSPACE_RULE
from .agentproc import LineReader, agent_args, build_env, kill_tree, popen


class OpencodeRunDriver:
    def __init__(self, conn: Connection):
        self.conn = conn

    def run(self, tc: TestCase, ctx: RunContext) -> DriverResult:
        res = DriverResult()
        env, mapping = build_env(self.conn, ctx)
        prompt = render(tc.prompt, tc, {"workspace": str(ctx.workspace)}) + WORKSPACE_RULE.format(workspace=ctx.workspace)
        prompt_file = ctx.run_dir / "agent_prompt.md"
        prompt_file.write_text(prompt, encoding="utf-8")
        extra = ["--format", "json", "--auto", "--archived", "--title", f"localaitest {tc.id}"]
        if self.conn.agent.get("model"):
            extra += ["--model", self.conn.agent["model"]]
        extra += ["--file", str(prompt_file), "Do the task described in the attached file."]
        args = agent_args(self.conn, ctx, mapping, extra)

        state: dict = {"texts": [], "tools": {}, "errors": 0, "usage": {}, "steps": 0}
        lock = threading.Lock()

        def on_obj(o: dict) -> None:
            with lock:
                t = str(o.get("type", ""))
                part = o.get("part") or o.get("properties", {}).get("part") or {}
                ptype = part.get("type") or t
                if ptype == "text" and part.get("text"):
                    state["texts"].append(part["text"])
                elif ptype in ("tool", "tool_use"):
                    tid = part.get("callID") or part.get("id") or str(len(state["tools"]))
                    st = part.get("state") or {}
                    entry = state["tools"].setdefault(tid, {"name": part.get("tool") or part.get("name"), "input": None,
                                                            "status": None})
                    entry["input"] = st.get("input") or entry["input"]
                    entry["status"] = st.get("status") or entry["status"]
                    if st.get("status") == "error":
                        state["errors"] += 1
                elif ptype in ("step-finish", "step_finish"):
                    state["steps"] += 1
                    tok = part.get("tokens") or {}
                    for k in ("input", "output", "reasoning"):
                        state["usage"][k] = state["usage"].get(k, 0) + (tok.get(k) or 0)
                    cache = tok.get("cache") or {}
                    state["usage"]["cache_read"] = state["usage"].get("cache_read", 0) + (cache.get("read") or 0)

        proc = popen(args, env, ctx.workspace, ctx.run_dir / "stderr.log", stdin=None)
        reader = LineReader(proc.stdout, ctx.run_dir / "agent_events.jsonl", on_obj)
        reader.start()
        deadline = time.monotonic() + ctx.timeout_s
        try:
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
        res.answer = state["texts"][-1] if state["texts"] else ""
        res.answers = [res.answer]
        res.agent_turns = state["steps"] or None
        res.tool_calls = [{"name": v["name"], "input": v["input"], "status": v["status"]} for v in state["tools"].values()]
        res.tool_errors = state["errors"]
        u = state["usage"]
        if u:
            res.agent_usage = {"input_tokens_total": u.get("input", 0) + u.get("cache_read", 0),
                               "output_tokens_total": u.get("output"), "cached_tokens_total": u.get("cache_read"),
                               "reasoning_tokens_total": u.get("reasoning"), "raw": u}
        if res.status == "ok" and proc.returncode not in (0, None):
            res.status, res.error = "error", f"opencode exited with code {proc.returncode} (see stderr.log)"
        return res
