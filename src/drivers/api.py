"""mcp mode: talk to the bare model over its HTTP API (OpenAI or Anthropic format)."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from config.connection import Connection
from config.task import Task, render
from core.models import DriverResult, RunContext
from llm.parsing import ResponseAccumulator, sse_data
from .api_formats import FORMATS, parse_args

MAX_TOOL_ROUNDS = 8
EXT_BY_LANG = {"python": ".py", "py": ".py", "csharp": ".cs", "cs": ".cs", "c#": ".cs", "javascript": ".js",
               "js": ".js", "typescript": ".ts", "ts": ".ts", "json": ".json", "html": ".html", "css": ".css",
               "bash": ".sh", "sh": ".sh", "powershell": ".ps1", "sql": ".sql", "rust": ".rs", "go": ".go",
               "java": ".java", "cpp": ".cpp", "c": ".c", "yaml": ".yaml"}


def save_code_blocks(text: str, workspace: Path, prefix: str) -> list[str]:
    saved = []
    for i, m in enumerate(re.finditer(r"```([\w#+.-]*)[^\n]*\n(.*?)```", text, re.S), 1):
        name = f"{prefix}_block{i}{EXT_BY_LANG.get(m.group(1).lower(), '.txt')}"
        (workspace / name).write_text(m.group(2), encoding="utf-8")
        saved.append(name)
    return saved


def mock_tool_output(task: Task, name: str, arguments: str) -> str:
    """Result of a tool call, from the task's ## Tools section."""
    result = task.tool_results.get(name, {"error": f"unknown tool {name}"})
    if isinstance(result, dict) and "by_args" in result:
        # {"by_args": [{"match": {...}, "result": ...}], "default": ...}
        args = parse_args(arguments) or {}
        matches = (o["result"] for o in result["by_args"]
                   if all(str(args.get(k, "")).lower() == str(v).lower() for k, v in o.get("match", {}).items()))
        return json.dumps(next(matches, result.get("default", {"error": "no data"})), ensure_ascii=False)
    return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)


class ApiDriver:
    def __init__(self, conn: Connection):
        self.conn = conn
        self.format = FORMATS[conn.api["format"]]

    def run(self, task: Task, ctx: RunContext) -> DriverResult:
        res = DriverResult()
        chat = _Chat(self, task, ctx, res)
        turns = [render(t, task) for t in (task.prompt, *task.turns)]
        try:
            for turn_no, text in enumerate(turns, 1):
                chat.turn(turn_no, text)
            res.agent_turns = len(turns)
        except TimeoutError as e:
            res.status, res.error = "timeout", str(e)
        except Exception as e:  # noqa: BLE001 - a failed test must not stop the session
            res.status, res.error = "error", f"{type(e).__name__}: {e}"
        res.answer = res.answers[-1] if res.answers else ""
        (ctx.run_dir / "answer.md").write_text("\n".join(chat.transcript), encoding="utf-8")
        res.extra["code_blocks_saved"] = [name for i, answer in enumerate(res.answers, 1)
                                          for name in save_code_blocks(answer, ctx.workspace, f"turn{i}")]
        return res

    def endpoint(self, proxy_url: str | None) -> str:
        base = self.conn.api["base_url"].rstrip("/")
        if proxy_url:
            base = proxy_url.rstrip("/") + urlsplit(base).path
        return base + self.format.endpoint

    def post(self, url: str, body: dict, timeout: float) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json",
                   **self.format.auth_headers(self.conn.api_key), **(self.conn.api.get("headers") or {})}
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        acc = ResponseAccumulator(self.format.name)
        try:
            with urllib.request.urlopen(req, timeout=max(5.0, timeout)) as resp:
                if "text/event-stream" in resp.headers.get("Content-Type", ""):
                    for line in resp:
                        acc.feed_event(sse_data(line))
                else:
                    acc.feed_body(json.loads(resp.read() or b"{}"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read()[:4000].decode('utf-8', 'replace')}") from e
        return acc.result()


class _Chat:
    """The conversation of one task: message history, tool rounds and a readable transcript."""

    def __init__(self, driver: ApiDriver, task: Task, ctx: RunContext, res: DriverResult):
        self.driver, self.format, self.task, self.res = driver, driver.format, task, res
        self.url = driver.endpoint(ctx.proxy_url)
        self.params = {**driver.conn.api.get("params", {}), **task.params, **ctx.params}
        self.stream = self.params.pop("stream", True)
        self.deadline = time.monotonic() + ctx.timeout_s
        self.system = render(task.system, task) if task.system else None
        self.messages: list[dict] = []
        self.transcript: list[str] = []

    def turn(self, turn_no: int, text: str) -> None:
        """Send a user message and answer tool calls until the model replies without one."""
        self.messages.append(self.format.user_message(text, self.task.images if turn_no == 1 else []))
        self.transcript.append(f"## User (turn {turn_no})\n\n{text}\n")
        for _ in range(MAX_TOOL_ROUNDS + 1):
            reply = self._ask()
            calls = reply["tool_calls"] if self.task.tools else []
            calls = [{**c, "id": c.get("id") or f"call_{i}"} for i, c in enumerate(calls)]
            self.messages.append(self.format.assistant_message(reply["text"], calls))
            if reply["reasoning"]:
                self.transcript.append(f"<details><summary>reasoning</summary>\n\n{reply['reasoning']}\n\n</details>\n")
            if reply["text"]:
                self.transcript.append(f"## Assistant (turn {turn_no})\n\n{reply['text']}\n")
            if not calls:
                self.res.answers.append(reply["text"])
                return
            outputs = [self._call_tool(c, turn_no) for c in calls]
            self.messages += self.format.tool_messages(calls, outputs)
        self.res.answers.append("")
        self.res.error = "too many tool rounds"

    def _ask(self) -> dict:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("test timeout reached")
        body = self.format.body(self.driver.conn.api["model"], self.system, self.messages, self.task.tools or [],
                                self.stream, self.params)
        reply = self.driver.post(self.url, body, remaining)
        if reply.get("error"):
            raise RuntimeError(f"model error: {reply['error']}")
        return reply

    def _call_tool(self, call: dict, turn_no: int) -> str:
        output = mock_tool_output(self.task, call["name"], call["arguments"])
        args = parse_args(call["arguments"])
        if args is None:
            args = call["arguments"]
            self.res.tool_errors += 1
        self.res.tool_calls.append({"name": call["name"], "input": args, "turn": turn_no})
        self.transcript.append(f"**tool call `{call['name']}`** `{call['arguments']}` → `{output[:500]}`\n")
        return output
