"""acp mode fallback: `opencode run --format json` (one-shot, JSON event lines on stdout)."""

from __future__ import annotations

from collections import Counter

from config.task import Task
from core.models import DriverResult, RunContext
from .base import OneShotDriver, agent_prompt


class _Events:
    """State built from the event lines."""

    def __init__(self):
        self.texts: list[str] = []
        self.tools: dict[str, dict] = {}
        self.errors = 0
        self.steps = 0
        self.tokens: Counter[str] = Counter()

    def __call__(self, event: dict) -> None:
        part = event.get("part") or event.get("properties", {}).get("part") or {}
        kind = part.get("type") or str(event.get("type", ""))
        if kind == "text" and part.get("text"):
            self.texts.append(part["text"])
        elif kind in ("tool", "tool_use"):
            self._on_tool(part)
        elif kind in ("step-finish", "step_finish"):
            self.steps += 1
            tokens = part.get("tokens") or {}
            for k in ("input", "output", "reasoning"):
                self.tokens[k] += tokens.get(k) or 0
            self.tokens["cache_read"] += (tokens.get("cache") or {}).get("read") or 0

    def _on_tool(self, part: dict) -> None:
        call_id = part.get("callID") or part.get("id") or str(len(self.tools))
        state = part.get("state") or {}
        tool = self.tools.setdefault(call_id, {"name": part.get("tool") or part.get("name"), "input": None, "status": None})
        tool["input"] = state.get("input") or tool["input"]
        tool["status"] = state.get("status") or tool["status"]
        self.errors += state.get("status") == "error"


class OpencodeRunDriver(OneShotDriver):
    def run(self, task: Task, ctx: RunContext) -> DriverResult:
        prompt_file = ctx.run_dir / "agent_prompt.md"
        prompt_file.write_text(agent_prompt(task, ctx), encoding="utf-8")
        args = ["--format", "json", "--auto", "--archived", "--title", f"ai-benchmark {task.id}"]
        if self.model:
            args += ["--model", self.model]
        args += ["--file", str(prompt_file), "Do the task described in the attached file."]
        res, events = DriverResult(), _Events()
        self.run_process(ctx, res, args, events)

        res.answer = events.texts[-1] if events.texts else ""
        res.answers = [res.answer]
        res.agent_turns = events.steps or None
        res.tool_calls = list(events.tools.values())
        res.tool_errors = events.errors
        if events.steps:
            t = events.tokens
            res.agent_usage = {"input_tokens_total": t["input"] + t["cache_read"], "output_tokens_total": t["output"],
                               "cached_tokens_total": t["cache_read"], "reasoning_tokens_total": t["reasoning"],
                               "raw": dict(t)}
        if res.status == "ok" and res.exit_code:
            res.status, res.error = "error", f"opencode exited with code {res.exit_code} (see stderr.log)"
        return res
