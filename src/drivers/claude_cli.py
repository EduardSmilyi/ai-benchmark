"""acp mode: Claude Code in print mode (`claude -p --output-format stream-json`) on the local model.

Runs `claude` directly with the local-agent env file (what `claude-local` does) so the
harness can point ANTHROPIC_BASE_URL at its metering proxy.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from config.task import Task
from core.models import DriverResult, RunContext
from .base import OneShotDriver, agent_prompt, tool_detail

INIT_KEYS = ("model", "cwd", "tools", "claude_code_version", "permissionMode")


class _Events:
    """State built from the stream-json events."""

    def __init__(self, log: Callable[[str], None]):
        self.log = log
        self.init: dict | None = None
        self.result: dict = {}
        self.texts: list[str] = []
        self.tools: dict[str, dict] = {}
        self.errors = 0

    def __call__(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            self.init = {k: event.get(k) for k in INIT_KEYS}
        elif kind == "result":
            self.result = event
        elif kind in ("assistant", "user"):
            content = (event.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                self._on_block(kind, block)

    def _on_block(self, role: str, block: dict) -> None:
        kind = block.get("type")
        if role == "user":
            if kind == "tool_result":
                failed = bool(block.get("is_error"))
                self.errors += failed
                tool = self.tools.get(block.get("tool_use_id"))
                if tool:
                    tool["status"] = "failed" if failed else "completed"
        elif kind == "text" and block.get("text"):
            self.texts.append(block["text"])
        elif kind == "tool_use":
            name, tool_input = block.get("name"), block.get("input")
            self.tools[block.get("id")] = {"name": name, "input": tool_input, "status": None}
            detail = tool_detail(tool_input) or json.dumps(tool_input, ensure_ascii=False)
            self.log(f"      · tool {name} {detail[:90]}")


class ClaudeCliDriver(OneShotDriver):
    def run(self, task: Task, ctx: RunContext) -> DriverResult:
        args = ["-p", "--output-format", "stream-json", "--verbose"]
        if ctx.max_turns:
            args += ["--max-turns", str(ctx.max_turns)]
        if self.model:
            args += ["--model", self.model]
        res, events = DriverResult(), _Events(ctx.log)
        self.run_process(ctx, res, args, events, stdin_text=agent_prompt(task, ctx))

        final = events.result
        res.answer = final.get("result") or (events.texts[-1] if events.texts else "")
        res.answers = [res.answer]
        res.agent_turns = final.get("num_turns")
        res.tool_calls = list(events.tools.values())
        res.tool_errors = events.errors
        res.agent_usage = _usage(final.get("usage") or {})
        res.extra.update({"agent_init": events.init, "result_subtype": final.get("subtype"),
                          "agent_duration_ms": final.get("duration_ms"),
                          "agent_duration_api_ms": final.get("duration_api_ms")})
        if res.status == "ok":
            if not final:
                res.status, res.error = "error", f"agent exited with code {res.exit_code} without a result (see stderr.log)"
            elif final.get("is_error") or final.get("subtype") not in ("success", None):
                res.status = "error"
                res.error = f"{final.get('subtype')}: {str(final.get('result') or final.get('errors') or '')[:300]}"
        return res


def _usage(u: dict) -> dict:
    if not u:
        return {}
    cached = u.get("cache_read_input_tokens")
    return {"input_tokens_total": (u.get("input_tokens") or 0) + (cached or 0) + (u.get("cache_creation_input_tokens") or 0),
            "output_tokens_total": u.get("output_tokens"), "cached_tokens_total": cached, "raw": u}
